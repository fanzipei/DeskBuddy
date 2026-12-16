from __future__ import annotations

import calendar
import ctypes
from datetime import date, timedelta
import math
import re
import sys
from pathlib import Path

from PySide6.QtCore import QDate, QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAbstractTextDocumentLayout, QTextDocument, QTextOption
from PySide6.QtWidgets import QMessageBox, QStyledItemDelegate
from PySide6.QtGui import QColor, QCursor, QFont, QIcon, QImage, QKeySequence, QPainter, QPainterPath, QPalette, QPen, QPixmap, QShortcut, QTextCharFormat
from PySide6.QtWidgets import (QApplication, QCalendarWidget, QCheckBox, QComboBox, QDialog, QFileDialog,
    QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QPushButton,
    QSizePolicy, QTextEdit, QToolButton, QVBoxLayout, QWidget, QTabWidget, QScrollArea)

from .core import now
from .providers import PROVIDERS, LABELS, URL_FIELDS, MODEL_FIELDS, OPENAI_PROVIDERS

STYLE = '''
QWidget { color: #243f37; font-family: "Microsoft YaHei UI"; font-size: 13px; }
QDialog, QWidget#surface { background: #fbfcf8; border: 1px solid #dfe7dd; border-radius: 18px; }
QLabel { background: transparent; border: none; }
QLabel#eyebrow { color: #6c8577; font-size: 11px; letter-spacing: 2px; }
QLabel#heading { font-size: 24px; font-weight: 600; color: #203e34; }
QLabel#muted { color: #78867b; font-size: 11px; }
QLabel#feedback { background: #edf3eb; border-radius: 10px; padding: 12px; color: #3f6051; }
QPushButton { background: #edf2e9; border: none; border-radius: 9px; padding: 9px 14px; color: #345747; }
QPushButton:hover { background: #e0ebda; }
QPushButton:disabled { color: #99a69b; background: #f0f1eb; }
QPushButton#primary { background: #345e4f; color: white; }
QPushButton#primary:hover { background: #264c3e; }
QPushButton#deleteNote { background: #b54a43; color: white; }
QPushButton#deleteNote:hover { background: #983b35; }
QPushButton#plain { background: transparent; color: #7c8b7c; padding: 5px 10px; }
QTextEdit, QLineEdit, QComboBox, QDateEdit, QTimeEdit, QSpinBox { background: white; border: 1px solid #dbe4d8; border-radius: 10px; padding: 10px; selection-background-color: #d7e7c9; }
QTextEdit:focus, QLineEdit:focus { border: 1px solid #82a47c; }
QListWidget { background: transparent; border: none; outline: none; }
QListWidget::item { background: #f0f4ec; margin: 3px 0; border-radius: 9px; padding: 10px; }
QListWidget::item:selected { background: #dfead7; color: #243f37; }
QCalendarWidget { background: transparent; }
QCalendarWidget QWidget#qt_calendar_navigationbar { background: #f1f4ec; border-radius: 8px; }
QCalendarWidget QToolButton { color: #345747; background: transparent; padding: 7px; border: none; font-weight: 600; }
QCalendarWidget QAbstractItemView { background: #fbfcf8; alternate-background-color: #f1f4ec; border: none; selection-background-color: #476b55; selection-color: white; outline: none; font-size: 12px; }
QMenu { background: #fbfcf8; border: 1px solid #dfe7dd; padding: 6px; }
QMenu::item { padding: 8px 22px; }
QMenu::item:selected { background: #e5eedd; }
QTabWidget#buddyTabs::pane { border: none; border-top: 1px solid #dfe7dd; }
QTabBar::tab { padding: 8px 18px; margin-right: 4px; color: #78867b; background: transparent; border: none; }
QTabBar::tab:selected { color: #243f37; background: #edf2e9; border-radius: 8px; font-weight: 600; }
QTabBar::tab:focus { border: 1px solid #82a47c; border-radius: 8px; }
'''


def apply_theme(app, theme):
    dark = theme == 'dark'
    colors = {'#243f37': '#dfebe4', '#fbfcf8': '#202822', '#dfe7dd': '#455449',
              '#6c8577': '#a0baa9', '#203e34': '#ecf4ee', '#78867b': '#a9baad',
              '#edf3eb': '#2d3c31', '#3f6051': '#c4dbca', '#edf2e9': '#34463a',
              '#345747': '#d5e9db', '#e0ebda': '#435e4b', '#99a69b': '#839388',
              '#f0f1eb': '#29352c', '#345e4f': '#496e58', '#264c3e': '#547e65',
              '#7c8b7c': '#b1c6b6', '#dbe4d8': '#4c5c50', '#d7e7c9': '#4a6650',
              '#82a47c': '#9ebc96', '#f0f4ec': '#2c3b30', '#dfead7': '#48634d',
              '#f1f4ec': '#2d3b31', '#476b55': '#537a5d', '#e5eedd': '#3e5945'}
    style = re.sub(r'#[0-9a-f]{6}', lambda m: colors.get(m[0], m[0]), STYLE) if dark else STYLE
    if dark:
        style = style.replace('background: white;', 'background: #17221b;')
    app.setStyleSheet(style)
    palette = QPalette()
    for role, light, shade in [
        (QPalette.ColorRole.Window, '#fbfcf8', '#202822'),
        (QPalette.ColorRole.Base, '#ffffff', '#17221b'),
        (QPalette.ColorRole.Text, '#243f37', '#dfebe4'),
        (QPalette.ColorRole.WindowText, '#243f37', '#dfebe4'),
        (QPalette.ColorRole.Button, '#edf2e9', '#34463a'),
        (QPalette.ColorRole.ButtonText, '#243f37', '#dfebe4'),
        (QPalette.ColorRole.Highlight, '#476b55', '#537a5d'),
        (QPalette.ColorRole.HighlightedText, '#ffffff', '#ffffff')]:
        palette.setColor(role, QColor(shade if dark else light))
    app.setPalette(palette)
    for widget in app.allWidgets():
        if isinstance(widget, Calendar):
            widget.apply_colors(theme)


class DeviceStatus(QWidget):
    def __init__(self, controller):
        super().__init__()
        self.controller = controller
        self.connected, self.percent = False, -1
        self.setFixedHeight(27)
        self.setToolTip('蓝牙图标带斜线表示断开 · 电池电量由设备电压估算')

    def set_link(self, connected):
        self.connected = connected
        if not connected:
            self.percent = -1
            self.setToolTip('蓝牙未连接')
        self.update()

    def set_battery(self, millivolts, percent):
        self.percent = percent
        self.setToolTip(f'电压 {millivolts / 1000:.2f} V · 电量为电压估算值' if percent >= 0 else '暂无电量数据')
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(self.palette().windowText().color(), 1.6))
        x = self.width() - 155
        p.drawLine(x + 5, 3, x + 5, 23)
        p.drawLine(x + 5, 3, x + 12, 9)
        p.drawLine(x + 12, 9, x, 19)
        p.drawLine(x + 5, 23, x + 12, 17)
        p.drawLine(x + 12, 17, x, 7)
        if not self.connected:
            p.drawLine(x - 3, 23, x + 15, 3)
        p.setFont(QFont('Microsoft YaHei UI', 8))
        p.drawText(x + 20, 18, '已连接' if self.connected else '未连接')
        x = self.width() - 68
        p.drawRoundedRect(x, 7, 25, 13, 2, 2)
        p.drawLine(x + 27, 10, x + 27, 16)
        p.fillRect(x + 3, 10, round(19 * max(0, self.percent) / 100), 7, p.pen().color())
        p.drawText(x + 33, 18, f'{self.percent}%' if self.connected and self.percent >= 0 else '?')


def button(text, callback, kind=None):
    b = QPushButton(text)
    if kind:
        b.setObjectName(kind)
    b.clicked.connect(callback)
    return b


def label(text, name=None):
    w = QLabel(text)
    w.setTextFormat(Qt.TextFormat.PlainText)
    if name:
        w.setObjectName(name)
    return w


def mascot_paint(p: QPainter, rect: QRectF, day: int, phase: float = 0, hover=False):
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.save()
    p.translate(rect.x(), rect.y() + math.sin(phase) * 2)
    p.scale(rect.width() / 110, rect.height() / 115)
    dark, cream = QColor('#2c5245'), QColor('#fffdf0')
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(36, 65, 49, 22))
    p.drawEllipse(QRectF(20, 101, 73, 9))
    p.setPen(QPen(dark, 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawLine(37, 88, 32, 101)
    p.drawLine(75, 88, 80, 101)
    p.drawLine(28, 102, 37, 102)
    p.drawLine(75, 102, 84, 102)
    p.setPen(QPen(dark, 2.5))
    p.setBrush(cream)
    p.drawRoundedRect(QRectF(13, 15, 85, 76), 12, 12)
    p.save()
    clip = QPainterPath()
    clip.addRoundedRect(QRectF(13, 15, 85, 76), 12, 12)
    p.setClipPath(clip)
    p.fillRect(QRectF(13, 15, 85, 23), QColor('#f2aa7f'))
    p.restore()
    p.drawLine(14, 38, 97, 38)
    p.setPen(QPen(dark, 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawLine(33, 9, 33, 23)
    p.drawLine(78, 9, 78, 23)
    p.setPen(dark)
    p.setFont(QFont('Segoe UI', 14, QFont.Weight.DemiBold))
    p.drawText(QRectF(36, 16, 39, 21), Qt.AlignmentFlag.AlignCenter, f'{day:02d}')
    p.setPen(QPen(dark, 2.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    blink = int(phase * 10) % 100 >= 97
    if blink:
        p.drawLine(34, 51, 40, 51)
        p.drawLine(70, 51, 76, 51)
    else:
        p.drawEllipse(QRectF(35.5, 48, 3, 5))
        p.drawEllipse(QRectF(71.5, 48, 3, 5))
    p.drawArc(QRectF(50, 49, 11, 8), 190 * 16, 160 * 16)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor('#efc3a4'))
    p.drawEllipse(QRectF(25, 54, 10, 4))
    p.drawEllipse(QRectF(76, 54, 10, 4))

    # Cyan housing, dark bezel and wide blue LCD follow the physical touch display.
    p.setPen(QPen(QColor('#15354e'), 2.4))
    p.setBrush(QColor('#29c5ff' if hover else '#16aeea'))
    p.drawRoundedRect(QRectF(6, 61, 99, 33), 7, 7)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor('#132c46'))
    p.drawRoundedRect(QRectF(10, 65, 91, 25), 4, 4)
    p.setBrush(QColor('#216bd6'))
    p.drawRoundedRect(QRectF(14, 68, 83, 19), 3, 3)
    p.setPen(QPen(QColor('#c6ebff'), 2.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawLine(25, 75, 59, 75)
    p.drawLine(25, 81, 48, 81)
    p.drawLine(78, 78, 82, 81)
    p.drawLine(82, 81, 88, 74)
    p.setPen(QPen(dark, 2.2))
    p.setBrush(cream)
    p.drawEllipse(QRectF(3, 65, 13, 12))
    p.drawEllipse(QRectF(95, 65, 13, 12))
    p.restore()


def app_icon():
    pix = QPixmap(128, 128)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    mascot_paint(p, QRectF(6, 4, 116, 120), now().day)
    p.end()
    return QIcon(pix)


class Pet(QWidget):
    hovered = Signal()
    clicked = Signal()
    context = Signal(QPoint)
    moved = Signal()

    def __init__(self):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle('DeskBuddy')
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFixedSize(116, 126)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip('DeskBuddy · 拖动移动\n悬停看日历 · 点击记日程 · Ctrl+Alt+P')
        self.phase, self.over = 0.0, False
        self.drag_start = None
        self.did_drag = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.animate)
        self.timer.start(75)

    def animate(self):
        self.phase += 0.075
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        mascot_paint(p, QRectF(3, 5, 110, 115), now().day, self.phase, self.over)

    def enterEvent(self, event):
        self.over = True
        self.hovered.emit()

    def leaveEvent(self, event):
        self.over = False

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_start = event.globalPosition().toPoint() - self.pos()
            self.did_drag = False
            self.start_pos = self.pos()
        elif event.button() == Qt.MouseButton.RightButton:
            self.context.emit(event.globalPosition().toPoint())

    def mouseMoveEvent(self, event):
        if self.drag_start is not None:
            target = event.globalPosition().toPoint() - self.drag_start
            if self.did_drag or (target - self.start_pos).manhattanLength() > 5:
                self.did_drag = True
                self.move(target)

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self.drag_start is None:
            return
        self.drag_start = None
        if self.did_drag:
            screen = QApplication.screenAt(self.frameGeometry().center()) or QApplication.primaryScreen()
            area = screen.availableGeometry()
            self.move(max(area.left(), min(self.x(), area.right() - self.width())),
                      max(area.top(), min(self.y(), area.bottom() - self.height())))
            self.moved.emit()
        else:
            self.clicked.emit()


class Calendar(QCalendarWidget):
    def __init__(self):
        super().__init__()
        self.marked = set()
        self.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
        self.setFirstDayOfWeek(Qt.DayOfWeek.Monday)
        self.setGridVisible(False)
        self.setNavigationBarVisible(True)
        self.setMinimumHeight(276)
        self.apply_colors('dark' if QApplication.instance().palette().window().color().lightness() < 100 else 'light')

    def apply_colors(self, theme):
        fmt = QTextCharFormat()
        color = QColor('#dfebe4' if theme == 'dark' else '#345747')
        fmt.setForeground(QColor('#b8c4a6' if theme == 'dark' else '#7b8267'))
        self.setWeekdayTextFormat(Qt.DayOfWeek.Saturday, fmt)
        self.setWeekdayTextFormat(Qt.DayOfWeek.Sunday, fmt)
        for name, direction in [('qt_calendar_prevmonth', -1), ('qt_calendar_nextmonth', 1)]:
            control = self.findChild(QToolButton, name)
            if control:
                pixmap = QPixmap(18, 18); pixmap.fill(Qt.GlobalColor.transparent)
                painter = QPainter(pixmap)
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.setPen(QPen(color, 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                painter.drawLine(9 - direction * 3, 4, 9 + direction * 3, 9)
                painter.drawLine(9 + direction * 3, 9, 9 - direction * 3, 14)
                painter.end()
                control.setIcon(QIcon(pixmap))

    def paintCell(self, p, rect, day):
        super().paintCell(p, rect, day)
        if day.toPython() in self.marked:
            p.save()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor('#e2a56c') if day != self.selectedDate() else QColor('#f4d5ac'))
            p.drawEllipse(QPoint(rect.center().x(), rect.bottom() - 4), 2, 2)
            p.restore()


class NoteDelegate(QStyledItemDelegate):
    def document(self, index):
        view = self.parent()
        doc = QTextDocument()
        doc.setDefaultFont(view.font())
        doc.setDocumentMargin(0)
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        doc.setDefaultTextOption(option)
        doc.setPlainText(index.data())
        doc.setTextWidth(max(1, view.viewport().width() - 24))
        return doc

    def sizeHint(self, option, index):
        return QSize(self.parent().viewport().width(), math.ceil(self.document(index).size().height()) + 26)

    def paint(self, painter, option, index):
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(QApplication.palette().button())
        painter.drawRoundedRect(option.rect.adjusted(0, 3, 0, -3), 9, 9)
        painter.translate(option.rect.left() + 12, option.rect.top() + 13)
        context = QAbstractTextDocumentLayout.PaintContext()
        context.palette = QApplication.palette()
        doc = self.document(index)
        doc.documentLayout().draw(painter, context)
        painter.restore()


class CalendarPanel(QWidget):
    def __init__(self, controller):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.controller = controller
        self.touch_enabled = getattr(controller, 'embedded', False)
        self.setWindowTitle('DeskBuddy · 月历')
        self.setObjectName('surface')
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFixedSize(406, 596)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(10)
        top = QHBoxLayout()
        mascot = QLabel()
        mascot.setPixmap(app_icon().pixmap(30, 30))
        top.addWidget(mascot)
        top.addWidget(label('DeskBuddy', 'heading'))
        top.addStretch()
        top.addWidget(button('设置', controller.show_settings, 'plain'))
        layout.addLayout(top)
        self.tabs = QTabWidget()
        self.tabs.setObjectName('buddyTabs')
        layout.addWidget(self.tabs, 1)
        calendar_page = QWidget()
        calendar_layout = QVBoxLayout(calendar_page)
        calendar_layout.setContentsMargins(0, 8, 0, 0)
        self.tabs.addTab(calendar_page, '日程')
        self.cal = Calendar()
        self.cal.selectionChanged.connect(self.refresh_agenda)
        self.cal.currentPageChanged.connect(self.refresh_marks)
        calendar_layout.addWidget(self.cal)
        row = QHBoxLayout()
        self.day_label = label('', 'eyebrow')
        row.addWidget(self.day_label)
        row.addStretch()
        row.addWidget(button('回到今天', self.today, 'plain'))
        calendar_layout.addLayout(row)
        self.agenda = QListWidget()
        self.agenda.itemDoubleClicked.connect(self.edit_selected)
        self.enable_item_menu(self.agenda)
        calendar_layout.addWidget(self.agenda, 1)
        self.add_button = button('＋ 记日程', self.add, 'primary')
        calendar_layout.addWidget(self.add_button, 0, Qt.AlignmentFlag.AlignRight)
        self.device_status = DeviceStatus(controller)
        calendar_layout.addWidget(self.device_status)
        if self.touch_enabled:
            self._build_touch_page()
            self.tabs.currentChanged.connect(self.refresh_touch)

    def enable_item_menu(self, view):
        view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        view.customContextMenuRequested.connect(lambda pos: self.item_menu(view, pos))

    def item_menu(self, view, pos):
        item = view.itemAt(pos)
        target = item.data(Qt.ItemDataRole.UserRole) if item else None
        if not target:
            return
        is_note = view is not self.agenda
        if is_note and self.note_pending is not None:
            return
        menu = QMenu(self)
        edit = menu.addAction('编辑')
        delete = menu.addAction('删除')
        action = menu.exec(view.viewport().mapToGlobal(pos))
        menu.deleteLater()
        if action == edit:
            if is_note:
                current = next((view.item(i) for i in range(view.count())
                                if view.item(i).data(Qt.ItemDataRole.UserRole) == target), None)
                if current:
                    self.edit_note(current)
            else:
                self.controller.show_editor(target)
        elif action == delete:
            if is_note:
                self.delete_note(target)
            else:
                self.controller.delete_event(target)

    def confirm_delete(self, kind, text):
        dialog = QMessageBox(self)
        dialog.setOption(QMessageBox.Option.DontUseNativeDialog)
        dialog.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setWindowTitle('删除' + kind)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(f'确定删除{kind}吗？')
        dialog.setInformativeText(text[:90] + ('…' if len(text) > 90 else ''))
        remove = dialog.addButton('删除', QMessageBox.ButtonRole.DestructiveRole)
        cancel = dialog.addButton('取消', QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(cancel)
        dialog.show()
        if sys.platform == 'win32':
            # Native dialog creation can drop Qt's topmost flag on Windows.
            hwnd_topmost = ctypes.c_void_p(-1)
            ctypes.windll.user32.SetWindowPos(ctypes.c_void_p(int(dialog.winId())), hwnd_topmost,
                                              0, 0, 0, 0, 0x0001 | 0x0002)
        dialog.raise_()
        dialog.activateWindow()
        dialog.exec()
        confirmed = dialog.clickedButton() == remove
        dialog.deleteLater()
        return confirmed

    def _build_touch_page(self):
        self.touch_page = QWidget()
        self.tabs.addTab(self.touch_page, '小屏')
        layout = QVBoxLayout(self.touch_page)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(10)
        self.touch_status = label('触屏未连接', 'feedback')
        layout.addWidget(self.touch_status)
        self.note_edit = QTextEdit()
        self.note_edit.setAcceptRichText(False)
        self.note_edit.setPlaceholderText('写一条发到触屏的便签…')
        self.note_edit.setAccessibleName('触屏便签内容')
        self.note_edit.setFixedHeight(106)
        self.note_edit.textChanged.connect(self.note_changed)
        self.note_pending = None
        self.edit_id = None
        self.note_draft = ''
        self.note_rows = None
        layout.addWidget(self.note_edit)
        row = QHBoxLayout()
        self.note_result = label('', 'muted')
        self.note_result.setWordWrap(True)
        row.addWidget(self.note_result, 1)
        self.delete_button = button('删除便签', lambda: self.delete_note(self.edit_id), 'deleteNote')
        self.delete_button.hide()
        row.insertWidget(0, self.delete_button)
        self.cancel_edit = button('取消', self.finish_edit)
        self.cancel_edit.hide()
        row.addWidget(self.cancel_edit)
        self.send_button = button('保存到小屏', self.send_note, 'primary')
        self.send_button.setEnabled(False)
        row.addWidget(self.send_button)
        layout.addLayout(row)
        QShortcut(QKeySequence('Ctrl+Return'), self.note_edit, activated=self.send_note)
        layout.addWidget(label('最近便签', 'eyebrow'))
        self.recent_notes = QListWidget()
        self.recent_notes.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.recent_notes.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.recent_notes.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.recent_notes.setItemDelegate(NoteDelegate(self.recent_notes))
        self.recent_notes.itemDoubleClicked.connect(self.edit_note)
        self.enable_item_menu(self.recent_notes)
        self.recent_notes.setDragDropMode(QListWidget.DragDropMode.InternalMove)
        self.recent_notes.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.recent_notes.model().rowsMoved.connect(self.notes_moved)
        self.recent_notes.addItem('还没有便签')
        layout.addWidget(self.recent_notes, 1)
        self.touch_device_status = DeviceStatus(self.controller)
        layout.addWidget(self.touch_device_status)

    def notes_moved(self, *_):
        rows = [(self.recent_notes.item(i).data(Qt.ItemDataRole.UserRole), self.recent_notes.item(i).text())
                for i in range(self.recent_notes.count())]
        if rows != self.note_rows:
            self.note_rows = rows
            self.controller.desktop.events.put(('panel_order', [key for key, _ in rows]))

    def delete_note(self, identifier):
        if not identifier or self.note_pending is not None:
            return
        text = dict(self.note_rows or []).get(identifier)
        if text is None:
            self.note_result.setText('便签已移除。')
            return
        if self.confirm_delete('便签', text):
            self.set_pending(('delete', identifier))
            self.controller.desktop.events.put(('panel_delete', identifier))

    def edit_note(self, item):
        identifier = item.data(Qt.ItemDataRole.UserRole)
        if not identifier or self.note_pending is not None:
            return
        if self.edit_id is not None:
            if self.edit_id != identifier:
                self.note_result.setText('请先保存或取消当前编辑。')
            return
        self.note_draft = self.note_edit.toPlainText()
        self.edit_id = identifier
        self.note_edit.setPlainText(item.text())
        self.note_result.clear()
        self.delete_button.show()
        self.cancel_edit.show()
        self.send_button.setText('保存修改')
        self.write_note()

    def finish_edit(self):
        self.edit_id = None
        self.note_edit.setPlainText(self.note_draft)
        self.note_draft = ''
        self.note_result.clear()
        self.delete_button.hide()
        self.cancel_edit.hide()
        self.send_button.setText('保存到小屏')

    def write_note(self):
        self.tabs.setCurrentWidget(self.touch_page)
        self.activateWindow()
        self.note_edit.setFocus()

    def note_changed(self):
        self.send_button.setEnabled(self.note_pending is None and bool(self.note_edit.toPlainText().strip()))

    def send_note(self):
        if not self.send_button.isEnabled():
            return
        self.set_pending(('save', self.edit_id))
        self.controller.desktop.events.put(('panel_note', (self.edit_id, self.note_edit.toPlainText())))

    def set_pending(self, operation):
        self.note_pending = operation
        self.note_edit.setReadOnly(operation is not None)
        self.cancel_edit.setEnabled(operation is None)
        self.delete_button.setEnabled(operation is None)
        self.note_changed()

    def note_saved(self, error):
        operation, identifier = self.note_pending
        self.set_pending(None)
        if not error and (operation == 'save' or self.edit_id == identifier):
            self.finish_edit()
        self.note_result.setText(error or ('已删除。' if operation == 'delete' else '已保存。'))

    def refresh_touch(self, *_):
        if self.tabs.currentWidget() is self.touch_page and self.controller.desktop:
            self.controller.desktop.events.put(('panel_snapshot', None))

    def show_touch_snapshot(self, connected, pending, unread, notes, battery):
        self.touch_status.setText(f'{pending} 条待同步  ·  {unread} 条未读新闻')
        self.touch_device_status.set_link(connected)
        if connected:
            battery = battery or {}
            percent = battery.get('percent') if battery.get('valid') else None
            self.touch_device_status.set_battery(battery.get('millivolts', 0), percent if percent is not None else -1)
        if notes == self.note_rows:
            return
        self.note_rows = notes
        scroll = self.recent_notes.verticalScrollBar()
        position = scroll.value()
        self.recent_notes.clear()
        for identifier, text in notes:
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, identifier)
            item.setToolTip('双击编辑 · 右键操作 · 拖动排序')
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsDropEnabled)
            self.recent_notes.addItem(item)
        if not notes:
            self.recent_notes.addItem('还没有便签')
            self.recent_notes.item(0).setFlags(Qt.ItemFlag.NoItemFlags)
        self.recent_notes.doItemsLayout()
        scroll.setValue(position)

    def editing_note(self):
        return (self.touch_enabled and self.tabs.currentWidget() is self.touch_page
                and self.note_edit.hasFocus())

    def today(self):
        self.cal.setSelectedDate(QDate.currentDate())
        self.cal.showToday()

    def add(self):
        chosen = self.cal.selectedDate().toPython()
        self.controller.show_composer('' if chosen == now().date() else f'{chosen.year}年{chosen.month}月{chosen.day}日 ')

    def edit_selected(self, item):
        if item is None: return
        event = item.data(Qt.ItemDataRole.UserRole)
        if event:
            self.controller.show_editor(event)

    def refresh_marks(self, *args):
        first = date(self.cal.yearShown(), self.cal.monthShown(), 1)
        last = first.replace(day=calendar.monthrange(first.year, first.month)[1])
        self.cal.marked = {day for e in self.controller.store.between(first, last)
                           for day in self.event_days(e, first, last)}
        self.cal.updateCells()
        self.refresh_agenda()

    @staticmethod
    def event_days(e, first, last):
        from datetime import datetime
        begin = max(e.dt.date(), first)
        end = (datetime.fromisoformat(e.end) - timedelta(microseconds=1)).date() if e.end else e.dt.date()
        end = min(max(end, e.dt.date()), last)
        return [begin + timedelta(days=i) for i in range(max(0, (end - begin).days + 1))]

    def refresh_agenda(self):
        selected = self.cal.selectedDate().toPython()
        self.day_label.setText(f'{selected.month} 月 {selected.day} 日  /  星期{"一二三四五六日"[selected.weekday()]}')
        self.agenda.clear()
        events = self.controller.store.between(selected, selected)
        if not events:
            item = QListWidgetItem('当天没有日程')
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.agenda.addItem(item)
        for e in events:
            time = e.dt.strftime('%H:%M') if e.has_time else '全天'
            item = QListWidgetItem((time + '  ' if time else '') + e.title + (f'\n          {e.location}' if e.location else ''))
            item.setData(Qt.ItemDataRole.UserRole, e)
            item.setToolTip(e.notes + '\n双击打开日程编辑表单' + ('\n重复日程：修改作用于整个系列' if e.recurrence != 'none' else ''))
            self.agenda.addItem(item)


class InputEdit(QTextEdit):
    image_added = Signal(QImage)
    file_added = Signal(str)
    submit = Signal()

    def __init__(self):
        super().__init__()
        self.setAcceptRichText(False)
        self.setAcceptDrops(True)
        self.setAccessibleName('日程内容')

    def canInsertFromMimeData(self, source):
        return source.hasImage() or source.hasUrls() or super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source):
        if source.hasImage():
            self.image_added.emit(QImage(source.imageData()))
        elif source.hasUrls():
            for url in source.urls():
                if url.isLocalFile():
                    self.file_added.emit(url.toLocalFile())
        else:
            super().insertFromMimeData(source)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.submit.emit()
        else:
            super().keyPressEvent(event)


class Composer(QDialog):
    def __init__(self, controller):
        super().__init__(None, Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Dialog)
        self.controller = controller
        self.setWindowTitle('DeskBuddy · 记日程')
        self.setWindowIcon(app_icon())
        self.setMinimumSize(570, 470)
        self.resize(600, 530)
        self.images = []
        self.files = []
        self.conversation = []
        self.reviewing = False
        self.draft_text = ''
        self.draft_actions = None
        self.busy = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 25, 28, 25)
        layout.setSpacing(14)
        row = QHBoxLayout()
        row.addWidget(label('记日程', 'heading'))
        row.addStretch()
        row.addWidget(label('Ctrl + Alt + P 随时唤醒', 'muted'))
        layout.addLayout(row)
        layout.addWidget(label('文字、截图或文件，都可以记日程。', 'eyebrow'))
        self.feedback = label('明确的简短文字可直接加入。图片、文件和需要梳理的文字先在这里生成草稿，修改后再次点击“理解并加入”。', 'feedback')
        self.feedback.setWordWrap(True)
        self.feedback.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.feedback)
        self.edit = InputEdit()
        self.edit.setPlaceholderText('例如：明天下午 3 点和小林开产品会，提前 15 分钟提醒\n\n也可以粘贴截图，拖入文件，或选择一份行程单。')
        self.edit.image_added.connect(self.add_image)
        self.edit.file_added.connect(self.add_file)
        self.edit.submit.connect(controller.submit)
        layout.addWidget(self.edit, 1)
        self.attachments = QHBoxLayout()
        layout.addLayout(self.attachments)
        row = QHBoxLayout()
        self.paste_button = button('粘贴', self.paste)
        self.snip_button = button('截图', controller.capture)
        self.file_button = button('文件', self.choose_file)
        self.new_button = button('新话题', self.reset, 'plain')
        for b in (self.paste_button, self.snip_button, self.file_button, self.new_button):
            row.addWidget(b)
        row.addStretch()
        self.send_button = button('理解并加入  ↵', controller.submit, 'primary')
        row.addWidget(self.send_button)
        layout.addLayout(row)
        footer = QHBoxLayout()
        footer.addWidget(label('Ctrl+Enter 发送  ·  Esc 收起', 'muted'))
        footer.addStretch()
        footer.addWidget(button('撤销上次', controller.undo, 'plain'))
        layout.addLayout(footer)

    def paste(self):
        self.edit.insertFromMimeData(QApplication.clipboard().mimeData())

    def choose_file(self):
        paths, _ = QFileDialog.getOpenFileNames(self, '选择包含日程的图片或文件', '',
            '日程资料 (*.png *.jpg *.jpeg *.webp *.bmp *.pdf *.docx *.xlsx *.pptx *.txt *.md *.csv *.tsv *.json *.ics *.html *.htm);;所有文件 (*)')
        for path in paths:
            self.add_file(path)

    def add_file(self, path):
        from .inputs import FILE_TYPES
        if self.busy:
            return
        if Path(path).suffix.lower() not in FILE_TYPES:
            self.feedback.setText('支持图片、PDF、DOCX、XLSX、PPTX、文本、CSV、ICS 和 HTML 文件。')
            return
        if path in self.files:
            return
        if len(self.images) + len(self.files) >= 4:
            self.feedback.setText('一次最多添加 4 个附件。')
            return
        self.files.append(path)
        self.reviewing = False
        self.draft_actions = None
        self.refresh_images()

    def add_image(self, image):
        if self.busy or image.isNull():
            return
        if len(self.images) + len(self.files) >= 4:
            self.feedback.setText('一次最多添加 4 个附件。')
            return
        if image.width() * image.height() > 40_000_000:
            image = image.scaled(2200, 2200, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        self.images.append(image)
        self.reviewing = False
        self.draft_actions = None
        self.refresh_images()

    def refresh_images(self):
        while self.attachments.count():
            item = self.attachments.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for index, image in enumerate(self.images):
            b = QPushButton()
            b.setIcon(QIcon(QPixmap.fromImage(image)))
            b.setIconSize(QPixmap.fromImage(image).scaled(96, 52, Qt.AspectRatioMode.KeepAspectRatio).size())
            b.setFixedSize(110, 66)
            b.setToolTip('点击移除这张图片')
            b.clicked.connect(lambda checked=False, i=index: self.remove_image(i))
            b.setEnabled(not self.busy)
            self.attachments.addWidget(b)
        for index, path in enumerate(self.files):
            b = QPushButton(Path(path).name)
            b.setMaximumWidth(180)
            b.setToolTip(path + '\n点击移除附件')
            b.clicked.connect(lambda checked=False, i=index: self.remove_file(i))
            b.setEnabled(not self.busy)
            self.attachments.addWidget(b)
        if self.images or self.files:
            self.attachments.addStretch()

    def remove_file(self, index):
        if not self.busy and index < len(self.files):
            self.files.pop(index)
            self.refresh_images()

    def remove_image(self, index):
        if not self.busy and index < len(self.images):
            self.images.pop(index)
            self.refresh_images()

    def set_busy(self, busy):
        self.busy = busy
        self.edit.setReadOnly(busy)
        for b in (self.send_button, self.paste_button, self.snip_button, self.file_button, self.new_button):
            b.setEnabled(not busy)
        self.send_button.setText('正在理解…' if busy else '理解并加入  ↵')
        self.refresh_images()

    def reset(self):
        if self.busy:
            return
        self.conversation.clear()
        self.images.clear()
        self.files.clear()
        self.reviewing = False
        self.draft_text = ''
        self.draft_actions = None
        self.edit.clear()
        self.refresh_images()
        self.feedback.setText('新话题准备好了。告诉我接下来要记什么。')
        self.edit.setFocus()


class SettingsDialog(QDialog):
    def __init__(self, controller):
        super().__init__()
        self.controller = controller
        self.setWindowTitle('日历搭子 · 设置')
        self.setMinimumWidth(520)
        self.resize(600, 650)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(8)
        layout.addWidget(label('日历搭子的设置', 'heading'))
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        model_page = QWidget(); model_layout = QVBoxLayout(model_page)
        self.tabs.addTab(model_page, '模型')
        model_layout.addWidget(label('我的称呼（用于区分聊天中的主客）', 'eyebrow'))
        self.user_name = QLineEdit(controller.settings.user_name)
        model_layout.addWidget(self.user_name)
        self.provider = QComboBox()
        self.provider.addItems([LABELS[name] + '（本机）' for name in PROVIDERS])
        model_layout.addWidget(label('本地模型源', 'eyebrow')); model_layout.addWidget(self.provider)
        self.sources = {name: [getattr(controller.settings, URL_FIELDS[name]), getattr(controller.settings, MODEL_FIELDS[name])]
                        for name in PROVIDERS}
        self.active_provider = controller.settings.provider if controller.settings.provider in PROVIDERS else 'ollama'
        self.provider.setCurrentIndex(PROVIDERS.index(self.active_provider))
        model_layout.addWidget(label('本机接口地址', 'eyebrow'))
        self.url = QLineEdit(self.sources[self.active_provider][0])
        model_layout.addWidget(self.url)
        model_layout.addWidget(label('理解文字和图片的模型', 'eyebrow'))
        row = QHBoxLayout()
        self.model = QComboBox()
        self.model.setEditable(True)
        self.model.addItem(self.sources[self.active_provider][1])
        row.addWidget(self.model, 1)
        self.refresh_button = button('检测模型', self.refresh)
        row.addWidget(self.refresh_button)
        model_layout.addLayout(row)
        from .credentials import load
        self.api_keys = {name: load(name).get('api_key', '') for name in OPENAI_PROVIDERS}
        self.key_label = label('', 'eyebrow')
        self.api_key = QLineEdit(self.api_keys.get(self.active_provider, ''))
        self.api_key.setEchoMode(QLineEdit.EchoMode.Password)
        model_layout.addWidget(self.key_label); model_layout.addWidget(self.api_key)
        self.update_key_field()
        self.provider.currentIndexChanged.connect(self.change_provider)
        self.info = label('先在对应服务加载模型。Strata 默认端口8080；启用认证时填写密钥。图片输入取决于所选模型和视觉功能。', 'muted')
        self.info.setWordWrap(True)
        model_layout.addWidget(self.info); model_layout.addStretch()

        wechat_page = QWidget(); wx_layout = QVBoxLayout(wechat_page)
        self.tabs.addTab(wechat_page, '微信')
        help_text = label('用手机微信扫码连接后，给日历机器人发指令即可新增、删除或改期。只接受扫码账号的私聊；图片和长文先回复文字草稿，确认后保存。', 'muted')
        help_text.setWordWrap(True); wx_layout.addWidget(help_text)
        self.wechat_status = label(getattr(controller, 'wechat_status', '尚未登录微信'), 'feedback')
        self.wechat_status.setWordWrap(True); wx_layout.addWidget(self.wechat_status)
        self.wechat_qr = QLabel(); self.wechat_qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.wechat_qr.setMinimumHeight(230); wx_layout.addWidget(self.wechat_qr)
        self.wechat_login_button = button('微信扫码连接', lambda: controller.start_wechat_login(self))
        wx_layout.addWidget(self.wechat_login_button)
        self.verify_code = QLineEdit(); self.verify_code.setPlaceholderText('微信要求验证码时在这里填写')
        self.verify_button = button('提交验证码', lambda: controller.submit_wechat_code(self.verify_code.text()))
        wx_layout.addWidget(self.verify_code); wx_layout.addWidget(self.verify_button)
        self.verify_code.hide(); self.verify_button.hide()
        self.wechat_enabled = QCheckBox('接收并回复我的微信日程指令')
        self.wechat_enabled.setChecked(controller.settings.wechat_enabled); wx_layout.addWidget(self.wechat_enabled)
        wx_layout.addWidget(button('断开微信并清除本机登录', controller.logout_wechat, 'plain'))
        example = label('例如：\n明天下午3点开产品会\n把产品会延后2小时\n删除11月2日的产品会\n\n可发送“确认加入”“新话题”“查看日程”。', 'muted')
        example.setWordWrap(True); wx_layout.addWidget(example); wx_layout.addStretch()

        device_page = QWidget(); device_layout = QVBoxLayout(device_page)
        device_scroll = QScrollArea(); device_scroll.setWidgetResizable(True); device_scroll.setWidget(device_page)
        self.tabs.addTab(device_scroll, '设备与桌面')
        self.ble = QCheckBox('通过蓝牙自动连接并同步日历屏')
        self.ble.setChecked(controller.settings.ble_enabled)
        device_layout.addWidget(self.ble)
        device_layout.addWidget(label('日历屏显示方向', 'eyebrow'))
        self.rotation = QComboBox()
        self.rotation.addItems(['竖屏 · 0°', '横屏 · 顺时针 90°', '竖屏 · 180°', '横屏 · 逆时针 90°'])
        self.rotation.setCurrentIndex(controller.settings.rotation)
        device_layout.addWidget(self.rotation)
        device_layout.addWidget(label('日历主题（桌面与日历屏）', 'eyebrow'))
        self.theme = QComboBox()
        self.theme.addItems(['浅色 · 白底深字', '深色 · 黑底浅字'])
        self.theme.setCurrentIndex(1 if controller.settings.theme == 'dark' else 0)
        device_layout.addWidget(self.theme)
        self.address = label('已绑定设备：' + (controller.settings.ble_address or '首次连接后自动绑定'), 'muted')
        device_layout.addWidget(self.address)
        device_layout.addWidget(button('重新寻找日历屏', self.forget, 'plain'))
        self.startup = QCheckBox('登录 Windows 后自动启动')
        self.startup.setChecked(controller.settings.autostart)
        device_layout.addWidget(self.startup)
        self.status = label(controller.ble_status, 'muted')
        self.status.setWordWrap(True)
        device_layout.addWidget(self.status); device_layout.addStretch()
        row = QHBoxLayout()
        row.addWidget(button('导出日历 .ics', controller.export_ics))
        row.addStretch()
        row.addWidget(button('保存设置', self.save, 'primary'))
        layout.addLayout(row)

    def refresh(self):
        self.refresh_button.setEnabled(False)
        self.provider.setEnabled(False)
        self.info.setText('正在检测本机模型源…')
        self.controller.detect_models(self)

    def capture_model_source(self):
        self.sources[self.active_provider] = [self.url.text().strip(), self.model.currentText().strip()]
        if self.active_provider in OPENAI_PROVIDERS:
            self.api_keys[self.active_provider] = self.api_key.text().strip()

    def update_key_field(self):
        visible = self.active_provider in OPENAI_PROVIDERS
        self.key_label.setText(LABELS[self.active_provider] + ' API 密钥（本机加密保存）')
        self.api_key.setPlaceholderText('可选；Strata 启用API认证时填写' if self.active_provider == 'strata' else '从 Unsloth Studio 的 API 密钥设置复制到这里')
        self.key_label.setVisible(visible); self.api_key.setVisible(visible)

    def change_provider(self, index):
        self.capture_model_source()
        self.active_provider = PROVIDERS[index]
        self.url.setText(self.sources[self.active_provider][0])
        self.model.clear(); self.model.addItem(self.sources[self.active_provider][1])
        self.api_key.setText(self.api_keys.get(self.active_provider, ''))
        self.update_key_field()

    def forget(self):
        self.controller.settings.ble_address = ''
        self.controller.settings.save()
        self.address.setText('已清除绑定，稍后自动重新搜索。')

    def save(self):
        self.controller.save_settings(self)
