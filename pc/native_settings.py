"""Bind the native settings controls to DeskBuddy's existing save and worker paths."""
from datetime import date
import logging
import os
from pathlib import Path

import qrcode

from deskbuddy.api_profiles import DEFAULT_API, PURPOSES
from deskbuddy.backend import native
from deskbuddy.settings import CalendarPreferences, ROTATIONS, THEMES
from .display import FONT_SIZES
from .model_settings import ModelSettings
from .news_feeds import FEEDS
from .news_network import PROXY_MODES
from .news_recommender import news_status_text

LOG = logging.getLogger(__name__)
ICON = Path(__file__).resolve().parents[1] / "assets" / "deskbuddy.ico"


class Field:
    """Read through to Win32. Do not cache edit-box contents or credentials."""
    def __init__(self, view, key, kind):
        self.view, self.key, self.kind = view, key, kind
        self.control = view.control
        self.state = "readonly" if kind == "combo" else "normal"
        self.values = ()
        self.changed = None

    def get(self):
        value = self.control.get(self.key)
        return value == "true" if self.kind == "check" else value

    def set(self, value):
        value = str(bool(value)).lower() if self.kind == "check" else str(value)
        self.control.set(self.key, value)
        if self.changed:
            self.changed()

    def configure(self, *, state=None, values=None, text=None):
        if values is not None:
            self.values = tuple(str(item) for item in values)
            self.control.choices(self.key, self.values)
        if state is not None:
            self.state = state
            self.control.enable(self.key, state != "disabled")
        if text is not None:
            self.set(text)

    def current(self, index):
        self.set(self.values[index])

    def cget(self, name):
        return {"state": self.state, "values": self.values}[name]

    __getitem__ = cget

    def focus_set(self):
        self.control.focus(self.key)

    def invoke(self):
        if self.state != "disabled":
            self.view.action(self.key)

    def winfo_ismapped(self):
        return self.control.bounds(self.key)[4]

    def winfo_rootx(self):
        return self.control.bounds(self.key)[0]

    def winfo_width(self):
        return self.control.bounds(self.key)[2]


class Report:
    def __init__(self, view, key):
        self.control, self.key, self.text = view.control, key, ""

    def set(self, value):
        self.text = str(value)
        if self.control.handle:
            self.control.label(self.key, self.text)

    def get(self):
        return self.text

    def configure(self, *, text):
        self.set(text)

    def cget(self, name):
        if name != "text":
            raise KeyError(name)
        return self.text


class NativeModels(ModelSettings):
    def __init__(self, view):
        self.init_profiles(view)
        fields = view.fields
        self.tabs = {key: fields[key] for key in ("profiles", "routes")}
        self.tab = "profiles"
        self.selector = fields["model_profile"]
        self.model = fields["model_id"]
        self.key_entry = fields["model_key"]
        self.key_status = Report(view, "key_status")
        self.status = Report(view, "model_status")
        self.refresh_button = fields["refresh_models"]
        self.text_button = fields["verify_text"]
        self.app.verify_button = fields["verify_image"]
        self.route_selectors = {p: fields["model_route_" + p] for p in PURPOSES}
        self.route_models = {p: Report(view, "out_" + p) for p in PURPOSES}
        fields["model_name"].changed = self.rename
        fields["model_base"].changed = fields["model_key"].changed = self.invalidate
        fields["model_id"].changed = self.model_changed
        self.load_editor(DEFAULT_API, refresh=False)

    def show_tab(self, key):
        self.tab = key
        if key == "routes":
            self.update_routes()
        self.view.control.select("api" if key == "profiles" else "routes")

    def show_profile_actions(self, default):
        self.view.default_api = default
        self.view.options()

    def message(self, text, state=None):
        self.status.set(text)
        self.view.control.label("model_level", state or "")


class NativePreferences(CalendarPreferences):
    def __init__(self, view, calendar):
        self.view, self.calendar = view, calendar
        self.variables = view.app.settings
        self.qr_content = ""
        self.qr_side = 0
        self.login = view.fields["login"]
        self.pause = view.fields["pause"]
        self.wechat_status = Report(view, "wechat_status")

    def export(self):
        path = self.view.control.export_path()
        if path:
            self.calendar.request("export", path)

    def submit_code(self):
        field = self.view.fields["code"]
        self.calendar.request("verify", field.get())
        field.set("")

    def disconnect(self):
        if self.view.control.confirm("解除微信绑定", "清除这台电脑上的微信登录？之后可以重新扫码连接。"):
            self.calendar.request("wechat_disconnect")

    def refresh(self):
        cal = self.calendar
        address = cal.settings.ble_address or "自动发现"
        window = self.view.control
        window.label("calendar_status", f"{cal.ble_status} · {address}")
        self.wechat_status.set(cal.wechat_status)
        self.login.configure(state="disabled" if cal.logging_in else "normal")
        self.pause.configure(text="暂停接收" if cal.settings.wechat_enabled else "恢复接收",
                             state="normal" if cal.wechat_connected else "disabled")
        if self.qr_content != cal.wechat_qr_content:
            self.qr_side = 0
            self.qr_content = ""
            window.set_qr(b"")
            if cal.wechat_qr_content:
                try:
                    qr = qrcode.QRCode(border=4)
                    qr.add_data(cal.wechat_qr_content)
                    matrix = qr.get_matrix()
                    window.set_qr(bytes(pixel for row in matrix for pixel in row))
                    self.qr_side = len(matrix)
                    self.qr_content = cal.wechat_qr_content
                except (ValueError, qrcode.exceptions.DataOverflowError):
                    self.wechat_status.set("二维码显示失败，正在重新加载…")
        if self.view.verify and not cal.wechat_verify_needed:
            self.view.fields["code"].set("")
        self.view.verify = cal.wechat_verify_needed
        self.view.options()


class NativeSettings:
    def __init__(self, app):
        self.app = app
        self.config = app.repository.snapshot()["config"]
        calendar = app.calendar
        self.theme = calendar.settings.theme
        self.control = native.SettingsWindow(self.theme == "dark", str(ICON))
        self.fields = {key: Field(self, key, kind) for key, kind in self.control.fields()}
        self.selected = "overview"
        self.device = "screen"
        self.notes = []
        self.verify = False
        self.default_api = True
        try:
            self.populate(calendar)
            self.models = NativeModels(self)
            self.calendar_preferences = NativePreferences(self, calendar)
            self.refresh()
        except Exception:
            self.close()
            raise
        app.settings_window = self
        self.control.show()
        LOG.info("Settings window: Rust/Win32")

    def populate(self, calendar):
        app = self.app
        app.settings_status = Report(self, "status")
        app.news_refresh_status = Report(self, "news_status")
        app.settings_save = self.fields["save"]
        app.news_status_checked_at = 0
        app.settings = {k: f for k, f in self.fields.items() if f.kind != "button" and k != "code"}
        s = calendar.settings
        values = dict(self.config, calendar_autostart=s.autostart, calendar_user_name=s.user_name,
                      calendar_theme=next(k for k, v in THEMES.items() if v == self.theme),
                      calendar_ble_enabled=s.ble_enabled, calendar_rotation=ROTATIONS[s.rotation],
                      screen_theme="黑底白字" if self.config["screen_theme"] == "dark" else "白底黑字",
                      news_proxy_mode=PROXY_MODES.get(self.config["news_proxy_mode"], PROXY_MODES["auto"]))
        for key, choices in {"calendar_theme": THEMES, "calendar_rotation": ROTATIONS,
                             "screen_theme": ("白底黑字", "黑底白字"), "screen_font_size": FONT_SIZES,
                             "news_proxy_mode": PROXY_MODES.values()}.items():
            self.fields[key].configure(values=choices)
        for key, field in app.settings.items():
            if not key.startswith("model_"):
                field.set(values.get(key, ""))
        self.fields["news_proxy_mode"].changed = self.proxy_changed
        self.proxy_changed()
        self.control.label("feed_hint", f"{len(FEEDS)} 个订阅源，每 15 分钟收集一次。入选后再读取正文。")
        self.control.label("shortcut", "记日程快捷键 · " + (calendar.calendar_shortcut or "未注册，可点击桌宠"))

    def proxy_changed(self):
        enabled = self.fields["news_proxy_mode"].get() == PROXY_MODES["custom"]
        self.fields["news_proxy_url"].configure(state="normal" if enabled else "disabled")

    def options(self):
        self.control.options(self.default_api, self.verify, len(self.notes))

    def show_page(self, key):
        key = {"calendar": "screen", "tools": "general"}.get(key, key)
        if key not in ("overview", "general", "screen", "news", "api", "wechat"):
            return
        self.selected = key
        if key == "api":
            self.models.show_tab(self.models.tab)
            self.models.refresh()
        else:
            self.control.select(self.device if key == "screen" else key)

    def select_device(self, name):
        self.device = "touch" if name == "触屏" else "screen"
        self.control.select(self.device)

    def action(self, key):
        app, model, cal = self.app, self.models, self.calendar_preferences
        if key == "close":
            self.close()
        elif key in ("overview", "general", "screen", "api", "news", "wechat"):
            self.show_page(key)
        elif key in ("routes", "profiles"):
            model.show_tab(key)
        elif key.startswith("model_route_"):
            model.set_route(key.removeprefix("model_route_"))
        elif key.startswith("note_") and key[-1].isdigit():
            index = int(key[-1])
            if index < len(self.notes):
                app.show_note(dict(self.notes[index]))
        elif key in self.fields and self.fields[key].changed:
            self.fields[key].changed()
        else:
            actions = {
                "save": app.save_settings, "model_profile": model.switch,
                "calendar_tab": lambda: self.select_device("日历屏"),
                "touch_tab": lambda: self.select_device("触屏"),
                "new_event": lambda: app.calendar.request("calendar_input"),
                "new_note": lambda: app.calendar.request("touch_input"),
                "collect": app.bridge.refresh_news, "recommend": lambda: self.show_page("news"),
                "preferences": lambda: os.startfile(str(app.bridge.recommender.preferences.path)),
                "to_api": lambda: self.show_page("api"),
                "api_add": model.add, "api_delete": model.delete, "refresh_models": model.refresh,
                "verify_image": lambda: model.verify(True), "verify_text": lambda: model.verify(False),
                "forget": cal.forget, "export": cal.export, "login": cal.start_login,
                "pause": cal.toggle_wechat, "unbind": cal.disconnect, "verify_code": cal.submit_code,
                "rejected": app.show_wechat_rejected,
            }
            if key in actions:
                actions[key]()

    def dispatch(self):
        for key in self.control.events():
            if not self.control.handle:
                break
            try:
                self.action(key)
            except (ValueError, OSError) as exc:
                self.app.settings_status.set(str(exc))

    def refresh(self):
        app = self.app
        snapshot = app.repository.snapshot()
        link = "已连接" if app.calendar.calendar_linked else "未连接"
        touch = "已连接" if app.connected else "未连接"
        for key, text in {"calendar_link": link, "touch_link": touch, "queued": str(len(snapshot["outbox"])),
                          "link_calendar": "日历屏    " + link, "link_touch": "触屏       " + touch,
                          "today": str(date.today().day)}.items():
            self.control.label(key, text)
        app.news_refresh_status.set(news_status_text(app.repository.directory, snapshot))
        notes = snapshot["notes"][-3:][::-1]
        if notes != self.notes:
            self.notes = notes
            for i, note in enumerate(notes):
                prefix = "●  " if note.get("pinned") else ""
                self.fields[f"note_{i}"].set(prefix + " ".join(note["text"].split())[:100])
        self.calendar_preferences.refresh()

    def present(self):
        self.control.show()

    def winfo_exists(self):
        return bool(self.control.handle)

    def geometry(self, size):
        self.control.resize(*map(int, size.split("x")))

    def close(self):
        if not self.control.handle:
            return
        self.control.close()
        for field in self.fields.values():
            field.changed = None
        if hasattr(self, "models"):
            self.models.pending_keys.clear()
            self.models = None
        self.calendar_preferences = None
        self.app.settings.clear()
        self.app.settings_window = self.app.settings_ui = None
        self.app.settings_save = self.app.verify_button = None
