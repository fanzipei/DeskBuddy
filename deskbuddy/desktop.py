"""Thread boundary between the Win32 Tk settings and Qt calendar windows."""
from dataclasses import replace
import gc
import logging
from pathlib import Path
from queue import Empty, Queue
from threading import Thread

from PySide6.QtCore import QTimer

from calendar_pet import credentials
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
        self.thread = Thread(target=self.run_tk, args=(directory,), name="deskbuddy-settings")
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
                elif command == "model":
                    calendar.settings.shared_api_url, calendar.settings.myllm_model = value
                elif command == "save":
                    self.save_calendar(*value)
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

    def save_calendar(self, values, keys):
        calendar = self.calendar
        current = calendar.settings
        candidate = replace(current, **values)
        for provider, key in keys.items():
            if key:
                credentials.save(provider, {"api_key": key})
        if not self.offline and current.autostart != candidate.autostart:
            set_autostart(candidate.autostart, ROOT, launcher="DeskBuddy.vbs", name="DeskBuddy")
        candidate.save()
        theme_changed = candidate.theme != current.theme
        for name, value in values.items():
            setattr(current, name, value)
        if theme_changed:
            apply_theme(calendar.app, current.theme)
        calendar.sync(True)

    def run_tk(self, directory):
        try:
            self.toplevel(directory)
        except Exception:
            LOG.exception("Settings thread failed")
            self.request("failure")
        finally:
            # Collect Tcl objects on their owning thread.
            gc.collect()

    def toplevel(self, directory):
        desktop = App(calendar=self, directory=directory, offline=self.offline)
        if self.offline:
            desktop.root.after(300, lambda: self.smoke_test(desktop))
        desktop.run()

    def smoke_test(self, desktop):
        def check_saved():
            try:
                assert self.settings.user_name == "测试"
                assert self.settings.shared_api_url == "https://example.test/v1"
                assert self.settings.myllm_model == "shared-test-model"
                assert desktop.repository.snapshot()["config"]["note_limit"] == 15
                assert desktop.repository.next_operation()["text"] == "悬浮面板测试便签"
                desktop.show_wechat_login()
                assert desktop.settings_ui.selected == "wechat"
                assert desktop.settings_window is window
            except Exception:
                LOG.exception("Settings smoke test failed")
                self.request("failure")
            else:
                self.request("quit")

        try:
            desktop.show_settings("screen")
            window = desktop.settings_window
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
            desktop.settings["llm_base_url"].set("https://example.test/v1")
            desktop.settings["llm_model"].set("shared-test-model")
            desktop.save_settings()
            assert desktop.pending_settings is not None
            desktop.events.put(("hotkeys_ready", None))
            desktop.root.after(450, check_saved)
        except Exception:
            LOG.exception("Settings smoke test failed")
            self.request("failure")

    def close(self):
        self.timer.stop()
        self.events.put(("shutdown", None))
        self.thread.join()
