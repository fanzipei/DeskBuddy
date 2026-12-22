"""Start both desktop features under one Windows application and tray."""
import argparse
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import faulthandler
import hashlib
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import sys
import os
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
LEGACY_CALENDAR = ROOT.parent / "桌面日历"
LOG = logging.getLogger("deskbuddy")
_fault_log = None


def enable_crash_log():
    global _fault_log
    _fault_log = (ROOT / "logs" / "deskbuddy-crash.log").open("a", encoding="utf-8", buffering=1)
    faulthandler.enable(file=_fault_log, all_threads=True)


@contextmanager
def touch_app_lock(offline):
    if offline:
        yield True
        return
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.CreateMutexW(None, False, "Local\\DeskCompanion_44B176BE8446")
    already_running = ctypes.get_last_error() == 183
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield not already_running
    finally:
        kernel.CloseHandle(handle)


def connected_socket(key):
    from PySide6.QtNetwork import QLocalSocket
    socket = QLocalSocket()
    socket.connectToServer(key)
    return socket if socket.waitForConnected(350) else None


def legacy_calendar_running():
    key = "CalendarPet-" + hashlib.sha1(str(LEGACY_CALENDAR).encode()).hexdigest()[:12]
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.WaitNamedPipeW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD)
    kernel.WaitNamedPipeW.restype = wintypes.BOOL
    available = kernel.WaitNamedPipeW(fr"\\.\pipe\{key}", 1)
    return bool(available) or ctypes.get_last_error() in (121, 231)


def run(args, directory):
    from PySide6.QtCore import QLocale, QTimer
    from PySide6.QtGui import QIcon
    from PySide6.QtNetwork import QLocalServer
    from PySide6.QtWidgets import QApplication, QMessageBox
    from calendar_pet.app import Controller
    from calendar_pet.core import DATA as calendar_data
    from calendar_pet.native import set_taskbar_identity, set_autostart
    from calendar_pet.ui import STYLE
    from .desktop import CalendarLink
    from .migrate import import_calendar

    if not args.smoke_test:
        set_taskbar_identity()
    app = QApplication([sys.argv[0]])
    app.setApplicationName("DeskBuddy")
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    app.setWindowIcon(QIcon(str(ROOT / "assets/deskbuddy.ico")))
    QLocale.setDefault(QLocale(QLocale.Language.Chinese, QLocale.Country.China))
    key = "DeskBuddy-" + hashlib.sha1(str(directory).encode()).hexdigest()[:12]
    action = ("quit" if args.quit else "wechat_scan" if args.wechat_login else "wechat_login" if args.wechat else "settings" if args.settings
              else "compose" if args.input else "calendar_input" if args.show else "none")
    socket = connected_socket(key)
    if socket is not None:
        socket.write(action.encode("ascii"))
        socket.waitForBytesWritten(500)
        return 0
    if args.quit:
        return 0

    with touch_app_lock(args.smoke_test) as available:
        if not args.smoke_test and (not available or legacy_calendar_running()):
            QMessageBox.information(None, "DeskBuddy", "请先从托盘退出原来的日历搭子和触屏小伴侣，再启动 DeskBuddy。")
            return 1
        if not args.smoke_test:
            enable_crash_log()
            from .backend import native
            LOG.info("DeskBuddy started (pid=%s, Python %s, engine=%s)", os.getpid(),
                     sys.version.split()[0], "Rust" if native else "Python")
        import_calendar(directory / "empty-legacy" if args.smoke_test else LEGACY_CALENDAR / "data",
                        calendar_data, directory)
        QLocalServer.removeServer(key)
        server = QLocalServer()
        if not server.listen(key):
            raise RuntimeError(server.errorString())
        calendar = Controller(app, server, offline=args.smoke_test)
        if calendar.settings.autostart and not args.smoke_test:
            set_autostart(True, ROOT)
        desktop = CalendarLink(calendar, directory, offline=args.smoke_test)

        def incoming():
            connection = server.nextPendingConnection()
            if connection:
                connection.waitForReadyRead(200)
                command = bytes(connection.readAll()).decode("ascii", errors="ignore")
                connection.disconnectFromServer()
                connection.deleteLater()
                if command != "none":
                    desktop.events.put((command, None))

        server.newConnection.connect(incoming)
        app.aboutToQuit.connect(desktop.close)
        if action != "none":
            desktop.events.put((action, None))

        if args.smoke_test:
            assert calendar.pet.isVisible() and calendar.desktop is desktop
            from .backend import native
            if native is not None:
                from calendar_pet.pet import NativePet
                assert isinstance(calendar.pet, NativePet)
            if hasattr(native, "HoverPanel"):
                from calendar_pet.panel import NativePanel
                assert isinstance(calendar.panel, NativePanel)
            else:
                assert calendar.panel.tabs.count() == 2

            if hasattr(native, "CalendarForm"):
                from calendar_pet.forms import NativeComposer
                assert isinstance(calendar.composer, NativeComposer)
            calendar.show_composer("测试日程输入")
            assert calendar.composer.isVisible() and calendar.composer.get_text() == "测试日程输入"
            calendar.composer.reset()
            calendar.composer.hide()

            def check_note_panel():
                calendar.show_note_panel()
                calendar.panel.set_draft("悬浮面板测试便签")
                calendar.panel.send_note()
            QTimer.singleShot(220, check_note_panel)
            # The smoke test rebuilds the full Tk settings window six times.
            def smoke_timeout():
                LOG.error("DeskBuddy smoke test timed out after 60 seconds")
                app.exit(1)

            QTimer.singleShot(60000, smoke_timeout)
        result = app.exec()
        if not args.smoke_test:
            LOG.info("DeskBuddy event loop exited (pid=%s, status=%s)", os.getpid(), result)
        return result


def main():
    parser = argparse.ArgumentParser(description="DeskBuddy")
    actions = parser.add_mutually_exclusive_group()
    for option in ("settings", "wechat", "input", "show", "quit", "smoke-test"):
        actions.add_argument("--" + option, action="store_true")
    actions.add_argument("--wechat-login", action="store_true", help="打开微信设置并获取登录二维码")
    parser.add_argument("--background", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    log_dir = ROOT / "logs"
    log_dir.mkdir(exist_ok=True)
    handler = RotatingFileHandler(log_dir / "deskbuddy.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler], format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        if args.smoke_test:
            from unittest.mock import patch
            from pc.ai import AiClient

            with TemporaryDirectory(prefix="deskbuddy-smoke-") as directory:
                os.environ["CALENDAR_PET_DATA"] = str(Path(directory) / "calendar")
                with patch.object(AiClient, "models", return_value=("shared-test-model", "alternate-model")):
                    return run(args, Path(directory))
        return run(args, ROOT / "data")
    except Exception:
        LOG.exception("DeskBuddy startup failed")
        if sys.stderr:
            print("DeskBuddy 启动失败，请查看 logs/deskbuddy.log。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
