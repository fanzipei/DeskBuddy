from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys

from PySide6.QtCore import QAbstractNativeEventFilter, QBuffer, QIODevice, QObject, QRect, Qt, Signal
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
    ID = 0xCA17

    def __init__(self, callback, *, fallback=False):
        super().__init__()
        self.callback = callback
        self.ok = False
        self.shortcut = ''
        self.registration_error = 0
        if sys.platform == 'win32':
            user32 = ctypes.WinDLL('user32', use_last_error=True)
            modifiers = 0x0001 | 0x0002 | 0x4000
            for shortcut, mask in ((CALENDAR_SHORTCUT, modifiers), (CALENDAR_SHORTCUT_FALLBACK, modifiers | 0x0004)):
                if user32.RegisterHotKey(None, self.ID, mask, 0x50):
                    self.ok = True
                    self.shortcut = shortcut
                    QApplication.instance().installNativeEventFilter(self)
                    break
                self.registration_error = ctypes.get_last_error()
                if not fallback or self.registration_error != 1409:
                    break

    def nativeEventFilter(self, event_type, message):
        if sys.platform == 'win32':
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == 0x0312 and msg.wParam == self.ID:
                self.callback()
                return True, 0
        return False, 0

    def close(self):
        if self.ok:
            ctypes.windll.user32.UnregisterHotKey(None, self.ID)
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
