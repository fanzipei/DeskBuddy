"""Thread boundary between the Win32 settings and Qt calendar windows."""
from dataclasses import replace
import gc
import logging
from pathlib import Path
from queue import Empty, Queue
from threading import Thread

from PySide6.QtCore import QTimer

from calendar_pet.core import ROOT
from calendar_pet.native import set_autostart
from calendar_pet.ui import apply_theme
from pc.app import App

LOG = logging.getLogger(__name__)


class CalendarLink:
    def __init__(self, calendar, directory, *, offline):
        self.store_path = calendar.store.path
        self.offline = offline
        self.events = Queue()
        self.commands = Queue()
        self.publish(calendar)
        self.calendar = calendar
        calendar.desktop = self
        self.timer = QTimer(calendar)
        self.timer.timeout.connect(self.poll)
        self.timer.start(80)
        self.thread = Thread(target=self.run_settings, args=(directory,), name="deskbuddy-settings")
        self.thread.start()

    def publish(self, calendar):
        self.settings = replace(calendar.settings)
        self.ble_status = calendar.ble_status
        self.calendar_linked = calendar.panel.device_status.connected
        self.calendar_shortcut = calendar.calendar_shortcut
        self.wechat_status = calendar.wechat_status
        self.wechat_qr_content = calendar.wechat_qr_content
        self.wechat_verify_needed = calendar.wechat_verify_needed
        self.logging_in = bool(calendar.wechat_login_worker and calendar.wechat_login_worker.isRunning())
        self.wechat_connected = bool(calendar.wechat_login.get("bot_token"))

    def request(self, command, value=None):
        self.commands.put((command, value))

    def show_settings(self):
        self.events.put(("settings", None))

    def notify(self, title, message):
        self.events.put(("notify", (title, message)))

    def poll(self):
        calendar = self.calendar
        while True:
            try:
                command, value = self.commands.get_nowait()
            except Empty:
                break
            try:
                if command == "quit":
                    calendar.quit()
                elif command == "failure":
                    calendar.app.exit(1)
                elif command == "calendar":
                    calendar.show_calendar()
                elif command == "calendar_input":
                    calendar.show_composer()
                elif command == "touch_input":
                    calendar.show_note_panel()
                elif command == "panel_snapshot":
                    calendar.panel.show_touch_snapshot(*value)
                elif command == "panel_note_result":
                    calendar.panel.note_saved(value)
                elif command == "panel_order_error":
                    calendar.panel.show_note_error(value)
                elif command == "model":
                    calendar.settings.provider = "myllm"
                    (calendar.settings.shared_api_url, calendar.settings.myllm_model,
                     calendar.settings.shared_api_key_ref) = value
                elif command == "save":
                    self.save_calendar(value)
                    self.publish(calendar)
                    self.events.put(("calendar_saved", calendar.settings.theme))
                elif command == "forget":
                    calendar.settings.ble_address = ""
                    calendar.settings.save()
                    calendar.sync(True)
                elif command == "export":
                    calendar.store.export_ics(Path(value))
                elif command == "login":
                    calendar.start_wechat_login()
                elif command == "verify":
                    calendar.submit_wechat_code(value)
                elif command == "wechat_toggle":
                    calendar.settings.wechat_enabled = not calendar.settings.wechat_enabled
                    calendar.settings.save()
                    calendar.configure_wechat()
                elif command == "wechat_disconnect":
                    calendar.logout_wechat()
            except Exception as error:
                LOG.exception("Desktop command failed: %s", command)
                self.events.put(("calendar_error", str(error)))
        self.publish(calendar)

    def save_calendar(self, values):
        calendar = self.calendar
        current = calendar.settings
        candidate = replace(current, **values)
        if not self.offline and current.autostart != candidate.autostart:
            set_autostart(candidate.autostart, ROOT)
        candidate.save()
        theme_changed = candidate.theme != current.theme
        for name, value in values.items():
            setattr(current, name, value)
        if theme_changed:
            apply_theme(calendar.app, current.theme)
        calendar.sync(True)

    def run_settings(self, directory):
        try:
            self.toplevel(directory)
        except Exception:
            LOG.exception("Settings thread failed")
            self.request("failure")
        finally:
            # Release native and fallback widgets on their owning thread.
            gc.collect()

    def toplevel(self, directory):
        desktop = App(calendar=self, directory=directory, offline=self.offline)
        if self.offline:
            desktop.root.after(300, lambda: self.smoke_test(desktop))
        desktop.run()

    def smoke_test(self, desktop):
        def choose_model(second=False):
            try:
                editor = desktop.settings_ui.models
                if editor.request is not None:
                    desktop.root.after(80, lambda: choose_model(second))
                    return
                selector = editor.model
                assert str(selector.cget("state")) == "readonly"
                assert tuple(selector["values"]) == ("shared-test-model", "alternate-model")
                selector.current(int(second))
                if not second:
                    editor.add()
                    desktop.settings["model_name"].set("日历测试接口")
                    desktop.settings["model_base"].set("https://calendar.example.test/v1")
                    editor.refresh()
                    desktop.root.after(80, lambda: choose_model(True))
                    return
                desktop.settings["model_route_calendar"].set("日历测试接口")
                editor.set_route("calendar")
                desktop.save_settings()
                assert desktop.pending_settings is not None
                desktop.events.put(("hotkeys_ready", None))
                desktop.root.after(80, check_saved)
            except Exception:
                LOG.exception("Model picker smoke test failed")
                self.request("failure")

        def check_saved():
            status = desktop.settings_status.get()
            if status == "正在保存…":
                desktop.root.after(80, check_saved)
                return
            try:
                assert status == "设置已保存", status
                assert self.settings.user_name == "测试"
                assert self.settings.shared_api_url == "https://calendar.example.test/v1"
                assert self.settings.myllm_model == "alternate-model"
                config = desktop.repository.snapshot()["config"]
                assert config["note_limit"] == 15
                assert config["llm_model"] == "shared-test-model"
                assert len(config["model_apis"]) == 2
                assert desktop.repository.next_operation()["text"] == "悬浮面板测试便签"
                desktop.show_settings("wechat")
                assert desktop.settings_ui.selected == "wechat"
                assert desktop.settings_window is window
                preferences = desktop.settings_ui.calendar_preferences
                from unittest.mock import patch
                from types import SimpleNamespace
                login = SimpleNamespace(settings=self.settings, ble_status="", wechat_status="扫码测试",
                                        logging_in=True, wechat_connected=False, wechat_verify_needed=False,
                                        wechat_qr_content="https://example.test/qr")
                with patch.object(preferences, "calendar", login):
                    preferences.refresh()
                    desktop.root.update_idletasks()
                    if hasattr(preferences, "qr_side"):
                        assert preferences.qr_side >= 29 and window.control.bounds("login")[4]
                        with_qr = window.control.bounds("login")[1]
                    else:
                        assert preferences.qr.winfo_ismapped() and preferences.qr.image.width() > 100
                        assert preferences.qr.winfo_y() < preferences.wechat_actions.winfo_y()
                    login.wechat_qr_content = ""
                    preferences.refresh()
                    if hasattr(preferences, "qr_side"):
                        assert not preferences.qr_side and window.control.bounds("login")[1] < with_qr
                    else:
                        assert not preferences.qr.winfo_ismapped() and preferences.qr.image is None
                    login.wechat_qr_content = "https://example.test/new"
                    preferences.refresh()
                    assert preferences.qr_content == login.wechat_qr_content
                LOG.info("Smoke test: rebuilding settings six times")
                for _ in range(6):
                    previous_view = desktop.settings_ui
                    previous_view.close()
                    assert desktop.settings_window is None
                    if hasattr(previous_view, "control"):
                        assert not previous_view.control.handle
                    else:
                        assert not previous_view.traces
                    desktop.show_settings("api")
            except Exception:
                LOG.exception("Settings smoke test failed")
                self.request("failure")
            else:
                LOG.info("Smoke test: settings checks passed")
                self.request("quit")

        try:
            from .backend import native
            if native is not None:
                assert isinstance(desktop.shell, native.DesktopShell)
            desktop.show_settings("screen")
            window = desktop.settings_window
            if hasattr(native, "SettingsWindow"):
                assert isinstance(window.control, native.SettingsWindow)
                assert isinstance(desktop.root, native.DesktopLoop) and desktop.legacy_root is None
            assert desktop.settings_ui.selected == "screen"
            assert self.settings.provider == "myllm"
            desktop.settings_ui.select_device("触屏")
            desktop.root.update_idletasks()
            assert desktop.settings_ui.fields["device_address"].winfo_ismapped()
            desktop.show_settings("api")
            assert desktop.settings_window is window
            desktop.root.update_idletasks()
            assert desktop.verify_button.winfo_ismapped()
            desktop.settings["calendar_user_name"].set("测试")
            desktop.settings["note_limit"].set("15")
            desktop.settings["model_key"].set("synthetic-smoke-key")
            desktop.settings["model_base"].set("https://example.test/v1")
            desktop.show_settings("api")
            assert desktop.settings_ui.models.request is not None
            desktop.root.after(80, choose_model)
        except Exception:
            LOG.exception("Settings smoke test failed")
            self.request("failure")

    def close(self):
        self.timer.stop()
        self.events.put(("shutdown", None))
        self.thread.join()
