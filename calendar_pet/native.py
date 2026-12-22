from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys
import os
from pathlib import Path
import logging

from PySide6.QtCore import QAbstractNativeEventFilter, QProcess, QBuffer, QIODevice, QObject, QRect, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QImage, QPainter, QPen
from PySide6.QtWidgets import QApplication, QWidget


APP_USER_MODEL_ID = 'CalendarPet.Desktop'
CALENDAR_SHORTCUT = 'Ctrl+Alt+P'
CALENDAR_SHORTCUT_FALLBACK = 'Ctrl+Alt+Shift+P'


def set_taskbar_identity(app_id=APP_USER_MODEL_ID):
    """Keep calendar windows grouped with the installed calendar shortcut."""
    if sys.platform == 'win32':
        set_id = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
        set_id.argtypes = [wintypes.LPCWSTR]
        set_id.restype = ctypes.HRESULT
        result = set_id(app_id)
        if result < 0:
            raise OSError(result, 'Unable to set calendar taskbar identity')


class Hotkey(QAbstractNativeEventFilter):
    # Separate application IDs let us acquire the primary before releasing
    # the fallback. RegisterHotKey belongs to the Qt thread, not the registry.
    PRIMARY = 0x4A17
    FALLBACK = 0x4A18
    KEY = 0x50

    def __init__(self, callback, *, fallback=False, override=False):
        super().__init__()
        self.callback = callback
        self.fallback = fallback
        self.override = override
        self.helper = None
        self.active_id = None
        self.shortcut = ''
        self.registration_error = 0
        self.user32 = ctypes.WinDLL('user32', use_last_error=True) if sys.platform == 'win32' else None
        self.retry()

    @property
    def ok(self):
        return self.active_id is not None or self.helper is not None

    def _start_override(self):
        program = Path(os.environ.get("ProgramW6432", r"C:\Program Files")) / "AutoHotkey/v2/AutoHotkey64.exe"
        script = Path(__file__).resolve().parents[1] / "tools/deskbuddy-calendar.ahk"
        if not program.is_file() or not script.is_file():
            return False
        child = QProcess()
        child.start(str(program), ["/ErrorStdOut", str(script), str(os.getpid())])
        if not child.waitForReadyRead(2000) or bytes(child.readLine()).strip() != b"ready":
            child.kill()
            child.waitForFinished(1000)
            logging.warning("Calendar shortcut override unavailable")
            return False
        self.helper = child
        child.readyReadStandardOutput.connect(self._receive)
        self.shortcut = CALENDAR_SHORTCUT
        logging.info("Calendar shortcut override active: %s", self.shortcut)
        return True

    def _receive(self):
        while self.helper is not None and self.helper.canReadLine():
            if bytes(self.helper.readLine()).strip() == b"compose":
                self.callback()

    def _stop_override(self):
        child, self.helper = self.helper, None
        if child is not None:
            child.kill()
            child.waitForFinished(1000)
            self.shortcut = ''

    def retry(self):
        if self.user32 is None or self.active_id == self.PRIMARY:
            return False
        if self.helper is not None and self.helper.state() == QProcess.ProcessState.NotRunning:
            self._stop_override()
        modifiers = 0x0001 | 0x0002 | 0x4000
        for identifier, shortcut, mask in (
                (self.PRIMARY, CALENDAR_SHORTCUT, modifiers),
                (self.FALLBACK, CALENDAR_SHORTCUT_FALLBACK, modifiers | 0x0004)):
            if not self.user32.RegisterHotKey(None, identifier, mask, self.KEY):
                self.registration_error = ctypes.get_last_error()
                if self.ok or not self.fallback or self.registration_error != 1409:
                    return False
                if identifier == self.PRIMARY and self.override and self._start_override():
                    return True
                continue
            self._stop_override()
            if self.active_id is not None:
                if not self.user32.UnregisterHotKey(None, self.active_id):
                    self.registration_error = ctypes.get_last_error()
                    self.user32.UnregisterHotKey(None, identifier)
                    return False
            else:
                QApplication.instance().installNativeEventFilter(self)
            self.active_id = identifier
            self.shortcut = shortcut
            if identifier == self.PRIMARY:
                self.registration_error = 0
            return True
        return False

    def nativeEventFilter(self, event_type, message):
        if sys.platform == 'win32':
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == 0x0312 and msg.wParam == self.active_id:
                self.callback()
                return True, 0
        return False, 0

    def close(self):
        self._stop_override()
        if self.active_id is not None:
            self.user32.UnregisterHotKey(None, self.active_id)
            self.active_id = None
            self.shortcut = ''
            QApplication.instance().removeNativeEventFilter(self)


def set_autostart(enabled, root, launcher='启动日历.vbs', *, name='CalendarPet'):
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Run') as key:
        if enabled:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, f'wscript.exe "{root / launcher}"')
        else:
            try:
                winreg.DeleteValue(key, name)
            except FileNotFoundError:
                pass


class SnipOverlay(QWidget):
    captured = Signal(QImage)
    cancelled = Signal()

    def __init__(self, screen, snapshot):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.setWindowTitle('DeskBuddy · 日历截图')
        self.setGeometry(screen.geometry())
        self.snapshot = snapshot
        self.origin = None
        self.selection = QRect()
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)

    def paintEvent(self, event):
        p = QPainter(self)
        p.drawPixmap(self.rect(), self.snapshot)
        p.fillRect(self.rect(), QColor(9, 28, 24, 115))
        if not self.selection.isEmpty():
            p.save()
            p.setClipRect(self.selection)
            p.drawPixmap(self.rect(), self.snapshot)
            p.restore()
            p.setPen(QPen(QColor('#80e4c1'), 2))
            p.drawRect(self.selection)
        p.setPen(Qt.GlobalColor.white)
        p.drawText(QRect(24, 24, self.width() - 48, 40), '拖动框选日程内容  ·  松开完成  ·  Esc 取消')

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.origin = event.position().toPoint()
        elif event.button() == Qt.MouseButton.RightButton:
            self.cancelled.emit()

    def mouseMoveEvent(self, event):
        if self.origin is not None:
            self.selection = QRect(self.origin, event.position().toPoint()).normalized().intersected(self.rect())
            self.update()

    def mouseReleaseEvent(self, event):
        if self.origin is None or event.button() != Qt.MouseButton.LeftButton:
            return
        if self.selection.width() < 8 or self.selection.height() < 8:
            self.origin = None
            return
        scale_x = self.snapshot.width() / self.width()
        scale_y = self.snapshot.height() / self.height()
        r = self.selection
        native = QRect(round(r.x() * scale_x), round(r.y() * scale_y),
                       round(r.width() * scale_x), round(r.height() * scale_y))
        self.captured.emit(self.snapshot.copy(native).toImage())

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.cancelled.emit()


def image_base64(image: QImage) -> str:
    import base64
    if image.width() > 2200 or image.height() > 2200:
        image = image.scaled(2200, 2200, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, 'PNG')
    return base64.b64encode(bytes(buffer.data())).decode('ascii')
