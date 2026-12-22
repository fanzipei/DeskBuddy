# Copyright 2026 fanzipei
# SPDX-License-Identifier: Apache-2.0
"""A lightweight tray companion with on-demand native controls and popups."""
# Redirect before importing any UI libraries. DeskBuddy initializes Qt first
# and imports this module as pc.app when it creates the shared tray.
if __name__ == "__main__":
    from deskbuddy.__main__ import main
    raise SystemExit(main())

import logging
from pathlib import Path
import queue
import threading
import time
import webbrowser

from deskbuddy.backend import native
from .selection import capture_selection
from PIL import Image
from deskbuddy.api_profiles import api_key_store, migrate_api_profiles, route_model

from .bridge import Bridge
from .core import Repository, MAX_NOTES, MAX_NEWS
from .secrets import ApiKeyStore
from .display import display_packet
from .ai import AiClient
from .capture import NativeCapture, RegionCapture
from .news_network import PROXY_MODES,validate_proxy
from .news_recommender import news_status_text
from .news_model_config import validate_routes as validate_news_model
from .wechat import WechatNotes
from .windows import Hotkeys, parse_hotkey, voice_typing, place_by_tray, ime_composing

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
LOG = logging.getLogger(__name__)


def icon_image():
    with Image.open(ROOT / "assets/deskbuddy.png") as mascot:
        return mascot.resize((64, 64), Image.Resampling.LANCZOS)


class App:
    shell = None
    legacy_root = None
    region_capture = None

    def __init__(self, *, calendar, directory=DATA, offline=False):
        self.calendar = calendar
        self.repository = Repository(directory)
        migrate_api_profiles(self.repository, calendar.settings)
        self.api_keys = ApiKeyStore(directory)
        self.ai=AiClient(self.api_keys,directory)
        self.events = calendar.events
        self.bridge = Bridge(self.repository, self.events)
        relay_store = ApiKeyStore(directory, "deskbuddy-wechat-relay.dpapi")
        self.wechat = WechatNotes(self.repository, self.events, self.bridge.wake,
                                  store=relay_store, calendar_db=calendar.store_path)
        self.wechat.set_calendar_enabled(calendar.settings.wechat_enabled and calendar.wechat_connected)
        self.connected = False
        self.touch_battery = None
        self.closed = False
        self.pending_settings = None
        self.pending_vision_check = False
        self.input_window = None
        self.settings_window = None
        self.note_window = None
        self.error = ""
        self.voice_guard = 0
        if hasattr(native, "DesktopLoop"):
            self.root = native.DesktopLoop()
            self.scale = self.root.scale
            LOG.info("Settings event loop: Rust/Win32")
        else:
            self.root = self.tk_root()
        self.sync_calendar_model()
        self.offline = offline
        self.setup_desktop()
        if not offline:
            self.bridge.start()
            self.wechat.start()
        self.update_tray()
        self.poll_timer = self.root.after(80, self.poll)

    def tk_root(self):
        if self.legacy_root is not None:
            return self.legacy_root
        import tkinter as tk
        from . import ui

        root = self.legacy_root = tk.Tk()
        root.withdraw()
        root.report_callback_exception = lambda kind, value, trace: LOG.error(
            "UI callback failed", exc_info=(kind, value, trace))
        root.title("DeskBuddy")
        root.iconbitmap(default=str(ROOT / "assets/deskbuddy.ico"))
        self.scale = max(1.0, root.winfo_fpixels("1i") / 96)
        ui.install_theme(root, self.px)
        return root

    def setup_desktop(self):
        config = self.repository.snapshot()["config"]
        if native and hasattr(native, "DesktopShell"):
            try:
                self.shell = native.DesktopShell(str(ROOT / "assets/deskbuddy.ico"), self.scale)
                if not self.offline:
                    self.shell.run_detached()
            except OSError:
                LOG.exception("Native desktop unavailable, using Python tray")
                if self.shell:
                    self.shell.stop()
                    self.shell = None
            else:
                self.tray = self.shell
                if not self.offline:
                    self.reload_hotkeys(config, startup=True)
                LOG.info("Tray, shortcuts and note windows: Rust/Win32")
                return

        self.root = self.tk_root()
        import pystray
        self.hotkeys = Hotkeys(self.repository.snapshot()["config"], self.events)
        menu = [
            pystray.MenuItem("记日程…", lambda: self.events.put(("calendar_input", None))),
            pystray.MenuItem("查看日历", lambda: self.events.put(("calendar", None))),
            pystray.MenuItem("新建便签…", lambda: self.events.put(("compose", None))),
            pystray.MenuItem("设置…", lambda: self.events.put(("settings", None)), default=True),
            pystray.MenuItem("手机微信…", lambda: self.events.put(("wechat_login", None))),
            pystray.MenuItem("退出", lambda: self.events.put(("quit", None))),
        ]
        self.tray = pystray.Icon("DeskBuddy", icon_image(), self.root.title(), pystray.Menu(*menu))
        if not self.offline:
            self.tray.run_detached()
            self.hotkeys.start()

    def reload_hotkeys(self, config, *, startup=False):
        if self.offline:
            self.events.put(("hotkeys_ready", None))
        elif not self.shell:
            self.hotkeys.reload(config)
        else:
            keys = [config["capture_hotkey"], config["compose_hotkey"]]
            if config["screenshot_enabled"]:
                keys.append(config["screenshot_hotkey"])
            try:
                self.shell.register_keys(keys)
            except (ValueError, OSError) as exc:
                self.events.put(("error" if startup else "hotkeys_error", str(exc)))
            else:
                if not startup:
                    self.events.put(("hotkeys_ready", None))

    def capture_for_note(self):
        try:
            self.events.put(("capture", capture_selection()))
        except Exception as exc:
            self.events.put(("capture_error", str(exc)))

    def handle_shell_events(self):
        for action, value in self.shell.events():
            if action == "native_note":
                try:
                    self.enqueue(value)
                except Exception as exc:
                    self.shell.finish_input(str(exc))
                    self.record_error(exc)
                else:
                    self.shell.finish_input("")
            elif action == "native_capture":
                threading.Thread(target=self.capture_for_note, daemon=True).start()
            elif action == "native_voice":
                self.root.after(160, self.start_voice)
            else:
                self.events.put((action, None))

    def px(self, value):
        return max(1, int(value*self.scale))

    def update_tray(self):
        snapshot = self.repository.snapshot()
        state = "已连接" if self.connected else "等待设备"
        pending = len(snapshot["outbox"])
        detail = f"待发送 {pending} 条" if pending else f"便签 {len(snapshot['notes'])}/{snapshot['config']['note_limit']}"
        title = f"DeskBuddy · 触屏{state} · {detail}"
        if self.error:
            title += " · " + self.error.replace("\n", " ")
        self.tray.title = title[:120]

    def record_error(self, value, *, input_feedback=False):
        self.error = str(value)
        LOG.warning("%s", value)
        self.update_tray()
        if input_feedback and self.input_window and self.input_window.winfo_viewable():
            self.input_hint.configure(text=self.error[:48], fg="#e3a4a1")

    def build_input(self):
        import tkinter as tk
        window = tk.Toplevel(self.root)
        window.withdraw()
        window.title("DeskBuddy · 输入便签")
        window.overrideredirect(True)
        window.attributes("-toolwindow", True)
        window.attributes("-topmost", True)
        window.configure(bg="#383838")
        outer = tk.Frame(window, bg="#1e1e1e")
        outer.pack(fill="both", expand=True, padx=1, pady=1)
        self.input_window = window
        self.text = tk.Text(outer, height=2, wrap="word", undo=True, borderwidth=0,
                            highlightthickness=0, relief="flat", font=("Microsoft YaHei UI", 12),
                            bg="#1e1e1e", fg="#e4e4e7", insertbackground="#d4d4d8",
                            selectbackground="#3c4b63", padx=self.px(15), pady=self.px(12))
        self.text.pack(fill="both", expand=True)
        self.placeholder = tk.Label(self.text, text="记点什么…", bg="#1e1e1e", fg="#9b9ba2",
                                    font=("Microsoft YaHei UI", 12), cursor="xterm")
        self.placeholder.place(x=self.px(15), y=self.px(12))
        self.placeholder.bind("<Button-1>", lambda event: self.text.focus_set())
        self.text.bind("<<Modified>>", self.input_modified)
        footer = tk.Frame(outer, bg="#1e1e1e")
        footer.pack(fill="x", padx=self.px(15), pady=(0, self.px(10)))
        voice = tk.Label(footer, text="语音", font=("Microsoft YaHei UI", 9), cursor="hand2",
                         bg="#1e1e1e", fg="#b8c9e8")
        voice.pack(side="left")
        voice.bind("<Button-1>", lambda event: self.voice())
        self.input_hint = tk.Label(footer, text="Enter 发送 · Esc 收起", font=("Microsoft YaHei UI", 8),
                                   bg="#1e1e1e", fg="#9b9ba2", anchor="e")
        self.input_hint.pack(side="right")
        self.text.bind("<Return>", self.send_input)
        self.text.bind("<Shift-Return>", lambda event: self.insert_newline())
        self.text.bind("<Escape>", lambda event: self.hide_input())
        window.bind("<Escape>", lambda event: self.hide_input())
        window.bind("<FocusOut>", lambda event: self.root.after(200, self.dismiss_unfocused))
        window.protocol("WM_DELETE_WINDOW", self.hide_input)

    def input_modified(self, event=None):
        if self.text.edit_modified():
            if self.text.get("1.0", "end-1c"):
                self.placeholder.place_forget()
            else:
                self.placeholder.place(x=self.px(15), y=self.px(12))
            self.text.edit_modified(False)
            self.input_hint.configure(text="Enter 发送 · Esc 收起", fg="#9b9ba2")

    def show_input(self):
        if self.shell:
            return self.shell.show_input()
        if self.input_window is None or not self.input_window.winfo_exists():
            self.build_input()
        self.input_hint.configure(text="Enter 发送 · Esc 收起", fg="#9b9ba2")
        place_by_tray(self.input_window, self.tray, self.px(360), self.px(112), self.px(10))
        self.text.focus_force()

    def hide_input(self):
        if self.shell:
            self.shell.hide_input()
            return "break"
        if self.input_window:
            self.input_window.withdraw()
        return "break"

    def dismiss_unfocused(self):
        import tkinter as tk
        if not self.input_window or not self.input_window.winfo_viewable():
            return
        if time.monotonic() < self.voice_guard:
            self.root.after(500, self.dismiss_unfocused)
            return
        try:
            focus = self.root.focus_displayof()
            if focus is None or focus.winfo_toplevel() != self.input_window:
                self.hide_input()
        except tk.TclError:
            self.hide_input()

    def insert_newline(self):
        self.text.insert("insert", "\n")
        return "break"

    def voice(self):
        self.voice_guard = time.monotonic()+5
        self.text.focus_force()
        self.root.after(160, self.start_voice)

    def start_voice(self):
        try:
            voice_typing()
        except Exception as exc:
            self.record_error(exc, input_feedback=True)

    def enqueue(self, value, *, edit_id=None):
        if edit_id is None:
            self.repository.enqueue_note(value)
        else:
            self.repository.enqueue_edit(edit_id, value)
        self.error = ""
        self.bridge.wake()
        self.update_tray()

    def publish_touch_panel(self):
        snapshot = self.repository.snapshot()
        read_ids = set(snapshot["news_read_ids"])
        unread = sum(item["id"] not in read_ids for item in snapshot["news"])
        notes = [(note["id"], note["text"]) for note in self.repository.panel_notes(snapshot)]
        self.calendar.request("panel_snapshot", (self.connected, len(snapshot["outbox"]), unread,
                                                notes, self.touch_battery))

    def show_wechat_rejected(self):
        items=self.wechat.rejected()
        if not items:
            self.record_error('没有未导入的微信文本。');return
        text='\n\n'.join(item['reason']+'\n'+item['text'] for item in items)
        self.show_note({'id':'wechat-rejected','text':text})

    def send_input(self, event=None):
        # Enter while a Chinese IME is composing commits characters, never a note.
        if ime_composing():
            return None
        value = self.text.get("1.0", "end-1c")
        if not value.strip():
            return self.hide_input()
        try:
            self.enqueue(value)
        except Exception as exc:
            self.record_error(exc, input_feedback=True)
            return "break"
        self.text.delete("1.0", "end")
        self.hide_input()
        return "break"

    def show_settings(self, page=None):
        self.hide_input()
        if self.settings_window and self.settings_window.winfo_exists():
            if page:
                self.settings_ui.show_page(page)
            self.settings_ui.present()
            return
        if hasattr(native, "SettingsWindow"):
            from .native_settings import NativeSettings
            try:
                self.settings_ui = NativeSettings(self)
            except OSError:
                LOG.exception("Native settings unavailable, using Tk")
                from .settings_ui import SettingsWindow
                self.settings_ui = SettingsWindow(self)
        else:
            from .settings_ui import SettingsWindow
            self.settings_ui = SettingsWindow(self)
        if page:
            self.settings_ui.show_page(page)

    def save_settings(self):
        if self.pending_settings is not None:
            return
        settings = {key: variable.get().strip() if isinstance(variable.get(), str) else variable.get()
                    for key, variable in self.settings.items() if not key.startswith(("calendar_", "model_"))}
        try:
            model_settings, api_keys = self.settings_ui.models.settings_values()
            settings.update(model_settings)
            self.pending_calendar = self.settings_ui.calendar_preferences.values(settings)
            settings["note_limit"] = int(settings["note_limit"])
            settings["news_limit"] = int(settings["news_limit"])
            settings["news_learning_threshold"] = int(settings["news_learning_threshold"])
            settings["news_exploration_percent"] = int(settings["news_exploration_percent"])
            settings["screen_theme"] = {"白底黑字": "light", "黑底白字": "dark"}[settings["screen_theme"]]
            settings["screen_font_size"] = int(settings["screen_font_size"])
            settings["screen_line_spacing"] = int(settings["screen_line_spacing"])
            settings["news_proxy_mode"]={label:mode for mode,label in PROXY_MODES.items()}[settings["news_proxy_mode"]]
            validate_proxy(settings)
            display_packet(settings)
            validate_news_model(settings,require_model=bool(settings["llm_enabled"] or settings.get("news_personalized")))
            if not 1 <= settings["news_limit"] <= MAX_NEWS:
                raise ValueError(f"新闻队列容量应为 1–{MAX_NEWS}。")
            shortcuts=[settings[key] for key in ("capture_hotkey","compose_hotkey")]
            self.pending_vision_check = False
            if settings["screenshot_enabled"]:
                shortcuts.append(settings["screenshot_hotkey"])
                client,candidate=self.settings_ui.models.purpose_client_config(settings, "screenshot")
                if not client.verified(candidate,"vision"):
                    # The capture action also verifies the exact URL/model/key signature.
                    # Saving a URL change must not require sending an image.
                    if not self.repository.snapshot()["config"]["screenshot_enabled"]:
                        raise ValueError("请先在「模型」页验证截图识别所用接口的图片能力。")
                    self.pending_vision_check = True
            from calendar_pet.native import CALENDAR_SHORTCUT, CALENDAR_SHORTCUT_FALLBACK

            shortcuts.extend((CALENDAR_SHORTCUT, CALENDAR_SHORTCUT_FALLBACK))
            if len({parse_hotkey(key) for key in shortcuts})!=len(shortcuts):
                raise ValueError("快捷键必须互不相同。")
            if not 1 <= settings["note_limit"] <= MAX_NOTES:
                raise ValueError("便签上限应为 1–20。")
            snapshot = self.repository.snapshot()
            minimum = max(len(snapshot["notes"]), sum(op["op"] == "add" for op in snapshot["outbox"]))
            if settings["note_limit"] < minimum:
                raise ValueError(f"已有 {minimum} 条便签或待发送内容，请先删除后再降低上限。")
            if settings["news_limit"] < len(snapshot["news_pins"]):
                raise ValueError("请先取消部分新闻的置顶，再降低新闻上限。")
            if not settings["gdelt_query"] or len(settings["gdelt_query"]) > 512:
                raise ValueError("GDELT 查询应为 1–512 个字符。")
            if settings["device_address"]:
                import re
                if not re.fullmatch(r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}", settings["device_address"]):
                    raise ValueError("蓝牙地址格式应为 AA:BB:CC:DD:EE:FF；留空可自动发现设备。")
            self.pending_settings = settings
            self.pending_api_keys = api_keys
            self.settings_save.configure(state="disabled")
            self.settings_status.set("正在保存…")
            hotkey_fields = ("capture_hotkey", "compose_hotkey", "screenshot_hotkey", "screenshot_enabled")
            if all(settings[k] == snapshot["config"][k] for k in hotkey_fields):
                self.events.put(("hotkeys_ready", None))
            else:
                self.reload_hotkeys(settings)
        except Exception as exc:
            self.settings_status.set(str(exc))

    def settings_done(self, error=None):
        if self.settings_window and self.settings_window.winfo_exists():
            self.settings_save.configure(state="normal")
            self.settings_status.set(str(error or ""))
            if error is None:
                self.settings_ui.models.committed()
                self.settings_status.set("设置已保存。截图识别需重新验证图片后才能使用。"
                                         if self.pending_vision_check else "设置已保存")

    def background_ai(self,kind,work,*,request_id=None):
        events = self.events
        def run():
            try:
                result = work()
            except Exception as exc:
                kind_out, result = kind + "_error", str(exc)
            else:
                kind_out = kind
            events.put((kind_out, result if request_id is None else (request_id, result)))
        threading.Thread(target=run,daemon=True).start()

    def start_screenshot(self):
        config = route_model(self.repository.snapshot()["config"], "screenshot")
        if not config["screenshot_enabled"] or not self.ai.verified(config,"vision"):
            self.show_settings("api")
            self.settings_status.set("请先在模型服务页验证图片能力，并启用截图识别。")
            return
        if self.region_capture:
            return
        self.hide_input()
        def finished(image):
            self.region_capture = None
            if image is not None:
                self.background_ai("screenshot_note", lambda: self.ai.screenshot_note(config, image))

        try:
            if hasattr(native, "RegionSelector"):
                self.region_capture = NativeCapture(self.root.after, finished)
                return
            self.region_capture=RegionCapture(self.root,
                lambda image:self.background_ai("screenshot_note",lambda:self.ai.screenshot_note(config,image)),
                lambda:setattr(self,"region_capture",None))
        except Exception as exc:
            self.record_error(exc)


    def show_note(self, note):
        if self.shell:
            return self.shell.show_note(note["text"], bool(note.get("pinned")))
        self.hide_input()
        if self.note_window and self.note_window.winfo_exists():
            self.note_window.destroy()
        import tkinter as tk
        window = tk.Toplevel(self.root)
        window.withdraw()
        window.title("DeskBuddy · 便签")
        window.overrideredirect(True)
        window.attributes("-toolwindow", True)
        window.configure(bg="#1e1e1e")
        self.note_window = window
        header = tk.Frame(window, bg="#1e1e1e")
        header.pack(fill="x", padx=self.px(16), pady=(self.px(12), 0))
        tk.Label(header, text="置顶便签" if note.get("pinned") else "便签", bg="#1e1e1e", fg="#b8c9e8",
                 font=("Microsoft YaHei UI", 10)).pack(side="left")
        close = tk.Label(header, text="×", bg="#1e1e1e", fg="#b8c9e8", cursor="hand2",
                         font=("Microsoft YaHei UI", 14))
        close.pack(side="right")
        close.bind("<Button-1>", lambda event: window.destroy())
        body = tk.Text(window, wrap="word", borderwidth=0, highlightthickness=0, font=("Microsoft YaHei UI", 12),
                       bg="#1e1e1e", fg="#e4e4e7", selectbackground="#3c4b63", padx=self.px(16), pady=self.px(12))
        body.pack(fill="both", expand=True)
        body.insert("1.0", note["text"])
        body.configure(state="disabled")
        window.bind("<Escape>", lambda event: window.destroy())
        place_by_tray(window, self.tray, self.px(440), self.px(320), self.px(10))
        body.focus_force()
        LOG.info("Note window shown id=%s",note.get("id"))


    def poll(self):
        try:
            if self.legacy_root is not None and self.legacy_root is not self.root:
                self.legacy_root.update()
            self.process_events()
        finally:
            if not self.closed:
                self.poll_timer = self.root.after(80, self.poll)

    def process_events(self):
        if self.shell:
            self.handle_shell_events()
        # Drain field changes before applying background model-list replies.
        if hasattr(getattr(self, "settings_ui", None), "dispatch"):
            self.settings_ui.dispatch()
        if getattr(self,"settings_window",None) and self.settings_window.winfo_exists() and time.monotonic() >= getattr(self,"news_status_checked_at",0):
            if getattr(self,"settings_ui",None):
                self.settings_ui.refresh()
            else:
                self.news_refresh_status.set(news_status_text(self.repository.directory))
            self.news_status_checked_at = time.monotonic()+2
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "quit":
                    self.calendar.request("quit")
                elif kind == "shutdown":
                    self.quit()
                    return
                elif kind in ("calendar", "calendar_input"):
                    self.calendar.request(kind)
                elif kind == "panel_snapshot":
                    self.publish_touch_panel()
                elif kind == "panel_order":
                    try:
                        self.repository.reorder_notes(value)
                    except (ValueError, OSError) as exc:
                        self.calendar.request("panel_order_error", str(exc))
                        self.publish_touch_panel()
                elif kind in ("panel_note", "panel_delete"):
                    error = ""
                    try:
                        if kind == "panel_delete":
                            self.repository.delete_note(value)
                            self.bridge.wake()
                            self.update_tray()
                        else:
                            identifier, content = value
                            self.enqueue(content, edit_id=identifier)
                    except (ValueError, OSError) as exc:
                        error = str(exc)
                    self.calendar.request("panel_note_result", error)
                    self.publish_touch_panel()
                elif kind == "notify":
                    title, message = value
                    self.tray.notify(message, title)
                elif kind == "calendar_error":
                    self.settings_done(value)
                elif kind == "calendar_saved":
                    if self.settings_window and self.settings_window.winfo_exists() and self.settings_ui.theme != value:
                        page = self.settings_ui.selected
                        self.settings_ui.close()
                        self.show_settings(page)
                    self.settings_done()
                elif kind == "wechat_relay":
                    self.wechat.set_calendar_enabled(value)
                elif kind == "compose":
                    self.show_input()
                elif kind == "settings":
                    self.show_settings()
                elif kind in ("wechat_login", "wechat_scan"):
                    self.show_settings("wechat")
                    if kind == "wechat_scan":
                        self.settings_ui.calendar_preferences.start_login()
                elif kind=='wechat_note':
                    self.update_tray()
                    LOG.info('WeChat text queued as a note')
                elif kind=="screenshot":
                    self.start_screenshot()
                elif kind=="screenshot_note":
                    try:
                        self.enqueue(value)
                    except Exception as exc:
                        self.record_error(exc)
                elif kind in ("shared_models", "shared_models_error"):
                    if self.settings_window and self.settings_window.winfo_exists():
                        self.settings_ui.models.result(kind, value)
                elif kind in ("api_verified", "api_verified_error"):
                    if self.settings_window and self.settings_window.winfo_exists():
                        self.settings_ui.models.verification_result(kind, value)
                elif kind == "capture":
                    try:
                        self.enqueue(value)  # Never opens a window or toast.
                    except Exception as exc:
                        self.record_error(exc)
                elif kind in ("capture_error", "error", "status", "brief_error","screenshot_note_error"):
                    self.record_error(value)
                elif kind == "touch_battery":
                    self.touch_battery = value
                    if self.connected:
                        self.publish_touch_panel()
                elif kind == "connection":
                    self.connected = bool(value[0])
                    if self.connected:
                        self.error = ""
                    else:
                        self.touch_battery = None
                    self.update_tray()
                    self.publish_touch_panel()
                elif kind in ("delivered", "changed", "settings_synced", "brief_ready"):
                    self.error = ""
                    self.update_tray()
                    self.publish_touch_panel()
                elif kind == "open_url":
                    webbrowser.open(value)
                elif kind == "open_note":
                    self.show_note(value)
                elif kind == "news_status":
                    LOG.info("%s", value)
                elif kind == "news_updated":
                    LOG.info("%s", value)
                elif kind == "hotkeys_ready" and self.pending_settings is not None:
                    settings, self.pending_settings = self.pending_settings, None
                    api_keys, self.pending_api_keys = self.pending_api_keys, {}
                    try:
                        for reference, key in api_keys.items():
                            api_key_store(self.repository.directory, reference).save(key)
                        old_config = self.repository.snapshot()["config"]
                        self.repository.configure(**settings)
                        if api_keys or any(old_config.get(k) != settings[k] for k in ("model_apis", "model_routes")):
                            self.bridge.refresh_news()
                        self.calendar.request("save", self.pending_calendar)
                        self.pending_calendar = None
                        self.bridge.settings_changed()
                        LOG.info("Settings saved")
                        self.update_tray()
                    except Exception as exc:
                        self.reload_hotkeys(self.repository.snapshot()["config"])
                        self.settings_done(exc)
                elif kind == "hotkeys_error":
                    self.pending_settings = None
                    self.pending_api_keys = {}
                    self.settings_done(value)
                    self.record_error(value)
        except queue.Empty:
            pass

    def sync_calendar_model(self):
        config = route_model(self.repository.snapshot()["config"], "calendar")
        self.calendar.request("model", (config["llm_base_url"], config["llm_model"], config["llm_key_ref"]))

    def quit(self):
        self.closed = True
        self.root.after_cancel(self.poll_timer)
        if not self.shell:
            self.hotkeys.stop()
        self.bridge.stop()
        self.wechat.stop()
        self.tray.stop()
        self.tray = self.shell = None
        settings_ui = getattr(self, "settings_ui", None)
        if settings_ui:
            settings_ui.close()
        if self.region_capture:
            self.region_capture.close()
        if self.legacy_root is not None and self.legacy_root is not self.root:
            self.legacy_root.destroy()
        self.root.destroy()

    def run(self):
        self.root.mainloop()
