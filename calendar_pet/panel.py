"""Pass calendar data and desktop commands between the controller and Win32."""
from datetime import date, datetime, timedelta
import logging

from PySide6.QtCore import QObject, QPoint, QRect, QTimer
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QToolTip

from deskbuddy.backend import native
from .core import now


def event_days(event, first, last):
    start = event.dt.date()
    end = (datetime.fromisoformat(event.end) - timedelta(microseconds=1)).date() if event.end else start
    begin, end = max(start, first), min(max(end, start), last)
    for offset in range((end - begin).days + 1):
        yield begin + timedelta(days=offset)


def create_panel(controller):
    if native and hasattr(native, "HoverPanel"):
        try:
            return NativePanel(controller)
        except OSError:
            logging.exception("Native panel initialization failed, using Qt")
    from .ui import CalendarPanel
    return CalendarPanel(controller)


class NativePanel(QObject):
    def __init__(self, controller):
        super().__init__()
        self.controller = controller
        self.window = native.HoverPanel(now().date().toordinal())
        self.rect = QRect()
        self.occurrences = {}
        self.note_rows = {}
        self.connected = False
        self.millivolts, self.percent = 0, -1
        self.tip = ""
        self.tooltip = QTimer(self)
        self.tooltip.setSingleShot(True)
        self.tooltip.timeout.connect(self.show_tip)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.dispatch)
        self.timer.start(40)
        logging.info("Hover panel: Rust/Win32")

    @property
    def device_status(self):
        return self

    def set_link(self, connected):
        self.connected = connected
        if not connected:
            self.millivolts, self.percent = 0, -1
        self.window.set_calendar_status(connected, self.millivolts, self.percent)

    def set_battery(self, millivolts, percent):
        self.millivolts, self.percent = millivolts, percent
        self.window.set_calendar_status(self.connected, millivolts, percent)

    def refresh_marks(self):
        self.update_style()
        first, last, chosen = map(date.fromordinal, self.window.calendar_range())
        marked = {d.toordinal() for e in self.controller.store.between(first, last)
                  for d in event_days(e, first, last)}
        self.occurrences = {f"{e.id}/{e.start}": e for e in self.controller.store.between(chosen, chosen)}
        rows = []
        for token, event in self.occurrences.items():
            time = event.dt.strftime("%H:%M") if event.has_time else "全天"
            detail = event.notes or ""
            if event.recurrence != "none":
                detail += "\n修改将作用于整个重复日程系列"
            rows.append((token, time, event.title, event.location or "", detail))
        self.window.set_agenda(list(marked), rows)

    def refresh_touch(self):
        if self.window.is_notes() and self.controller.desktop:
            self.controller.desktop.events.put(("panel_snapshot", None))

    def show_touch_snapshot(self, connected, pending, unread, notes, battery):
        battery = battery or {}
        percent = battery.get("percent") if connected and battery.get("valid") else None
        self.note_rows = dict(notes)
        self.window.set_notes(notes, pending, unread, connected, battery.get("millivolts") or 0,
                              percent if percent is not None else -1)

    def note_saved(self, error):
        self.window.complete(error or "")

    def show_note_error(self, message):
        self.window.error(message)

    def editing_note(self):
        return self.window.interacting()

    def confirm_delete(self, kind, text):
        return self.window.confirm(kind, text[:120] + ("…" if len(text) > 120 else ""))

    def write_note(self):
        self.window.write_note()

    def set_draft(self, value):
        self.window.set_draft(value)

    def send_note(self):
        self.window.send_note()

    def update_style(self):
        self.window.update_style(now().date().toordinal(), self.controller.settings.theme == "dark")

    def prepare(self):
        self.window.prepare()

    def show_tip(self):
        if self.isVisible() and self.tip and self.tip == self.window.tooltip().strip():
            QToolTip.showText(QCursor.pos(), self.tip)

    def dispatch(self):
        if self.isVisible():
            self.update_style()
            tip = self.window.tooltip().strip()
            if tip != self.tip:
                self.tip = tip
                self.tooltip.stop()
                QToolTip.hideText()
                if tip:
                    self.tooltip.start(650)
        events = self.window.events()
        if any(kind == "date" for kind, _ in events):
            self.refresh_marks()
        for kind, args in events:
            if kind == "settings":
                self.controller.show_settings()
            elif kind == "add":
                chosen = date.fromisoformat(args[0])
                self.controller.show_composer("" if chosen == now().date() else
                                              f"{chosen.year}年{chosen.month}月{chosen.day}日 ")
            elif kind in ("edit_event", "delete_event"):
                event = self.occurrences.get(args[0])
                if event:
                    if kind == "edit_event":
                        self.controller.show_editor(event)
                    else:
                        self.controller.delete_event(event)
            elif kind == "snapshot":
                self.refresh_touch()
            elif kind == "remove":
                text = self.note_rows.get(args[0])
                if text is not None and self.confirm_delete("便签", text):
                    self.window.delete_note(args[0])
            elif kind in ("save", "delete_note", "order"):
                if not self.controller.desktop:
                    self.note_saved("小屏服务尚未启动")
                    continue
                command = {"save": "panel_note", "delete_note": "panel_delete", "order": "panel_order"}[kind]
                value = (args[0] or None, args[1]) if kind == "save" else args[0] if kind == "delete_note" else args
                self.controller.desktop.events.put((command, value))

    def width(self):
        return 406

    def height(self):
        return 596

    def frameGeometry(self):
        return self.rect

    def show_panel(self, x, y, screen):
        # Qt's Windows backend preserves physical screen origins, scaling only offsets.
        area = screen.availableGeometry()
        fit = min(1, (area.height() - 16) / self.height(), area.width() / self.width())
        ratio = screen.devicePixelRatio()
        origin = screen.geometry().topLeft()
        pos = origin + (QPoint(x, y) - origin) * ratio
        self.window.show_at(pos.x(), pos.y(), max(0.5, fit * ratio))
        self.rect = QRect(x, y, round(self.width() * fit), round(self.height() * fit))

    def isVisible(self):
        return self.window.visible()

    def hide(self):
        self.tooltip.stop()
        self.tip = ""
        self.window.hide()

    def close(self):
        self.timer.stop()
        self.tooltip.stop()
        self.window.close()
