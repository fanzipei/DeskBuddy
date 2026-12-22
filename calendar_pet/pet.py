"""Bridge native Win32 mascot events to the existing Qt calendar panel."""
import logging

from PySide6.QtCore import QObject, QPoint, QRect, QTimer, Signal
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication, QToolTip

from deskbuddy.backend import native
from .core import now


def create_pet():
    from .ui import Pet, app_icon

    if native and hasattr(native, "Mascot"):
        try:
            return NativePet()
        except OSError:
            logging.exception("Native mascot initialization failed, using Qt")
    pet = Pet()
    pet.setWindowIcon(app_icon())
    return pet


class NativePet(QObject):
    hovered = Signal()
    clicked = Signal()
    context = Signal(QPoint)
    moved = Signal()

    def __init__(self):
        super().__init__()
        self.window = native.Mascot()
        self.window.refresh(now().day)
        self.tip = ""
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.dispatch)
        self.timer.start(40)
        self.tooltip = QTimer(self)
        self.tooltip.setSingleShot(True)
        self.tooltip.timeout.connect(self.show_tip)
        logging.info("Desktop mascot: Rust/Win32")

    def show_tip(self):
        point = QCursor.pos()
        if self.isVisible() and self.frameGeometry().contains(point) and not self.window.dragging():
            QToolTip.showText(point, self.tip)

    def setToolTip(self, text):
        self.tip = text

    def dispatch(self):
        if self.isVisible():
            self.window.refresh(now().day)
        for event in self.window.events():
            if event == "move":
                self.moved.emit()
            elif QApplication.activeModalWidget() is None:
                if event == "hover":
                    self.tooltip.start(800)
                    self.hovered.emit()
                elif event == "click":
                    self.clicked.emit()
                elif event == "context":
                    self.context.emit(QCursor.pos())

    def move(self, point):
        screen = QApplication.screenAt(point) or QApplication.primaryScreen()
        origin = screen.geometry().topLeft()
        pixel = origin + (point - origin) * screen.devicePixelRatio()
        self.window.move_to(pixel.x(), pixel.y())
        self.window.refresh(now().day)

    def geometry(self):
        # Qt uses logical sizes, but retains Win32 monitor origins on Windows.
        pos = QPoint(*self.window.position())
        for screen in QApplication.screens():
            rect = screen.geometry()
            local = pos - rect.topLeft()
            ratio = screen.devicePixelRatio()
            if QRect(QPoint(), rect.size() * ratio).contains(local):
                return screen, rect.topLeft() + local / ratio
        return QApplication.primaryScreen(), pos

    def screen(self):
        return self.geometry()[0]

    def frameGeometry(self):
        pos = self.geometry()[1]
        return QRect(pos.x(), pos.y(), self.width(), self.height())

    def x(self):
        return self.geometry()[1].x()

    def y(self):
        return self.geometry()[1].y()

    def width(self):
        return 116

    def height(self):
        return 126

    @property
    def drag_start(self):
        return True if self.window.dragging() else None

    def show(self):
        self.window.show(True)

    def hide(self):
        self.tooltip.stop()
        self.window.show(False)

    def isVisible(self):
        return self.window.visible()

    def close(self):
        self.timer.stop()
        self.tooltip.stop()
        self.window.close()
