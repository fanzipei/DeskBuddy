"""Direct editing of an existing calendar record; no model call is involved."""
from dataclasses import asdict
from datetime import datetime, timedelta

from PySide6.QtCore import QDate, QTime, Qt
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QFormLayout,
    QLineEdit, QDateEdit, QTimeEdit, QCheckBox, QSpinBox, QTextEdit, QComboBox, QLabel, QPushButton,
    QScrollArea, QWidget, QFrame)

from .core import TZ, Clarification, validate_event


class EventEditor(QDialog):
    def __init__(self, event, apply, occurrence=None):
        super().__init__(None, Qt.WindowType.Dialog | Qt.WindowType.WindowStaysOnTopHint)
        self.record, self.apply = event, apply
        self.setWindowTitle('DeskBuddy · 修改日程')
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.resize(590, 690)
        layout = QVBoxLayout(self); layout.setContentsMargins(24, 22, 24, 22); layout.setSpacing(12)
        heading = QLabel('修改日程'); heading.setObjectName('heading'); layout.addWidget(heading)
        self.notice = QLabel('直接修改下面的内容，保存后同步到日历屏。')
        if event.recurrence != 'none':
            self.notice.setText('这是重复日程。修改或删除会作用于整个系列。' +
                (f' 当前查看：{occurrence.dt:%Y-%m-%d}。' if occurrence else ''))
        self.notice.setWordWrap(True); self.notice.setObjectName('muted'); layout.addWidget(self.notice)
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget(); form = QFormLayout(body); form.setVerticalSpacing(10); form.setContentsMargins(0, 0, 12, 0)
        scroll.setWidget(body); layout.addWidget(scroll, 1)
        self.title = QLineEdit(event.title); self.title.setMaxLength(160); form.addRow('日程名称', self.title)
        self.date = QDateEdit(QDate(event.dt.year, event.dt.month, event.dt.day))
        self.date.setCalendarPopup(True); self.date.setDisplayFormat('yyyy年MM月dd日')
        form.addRow('系列起始日期' if event.recurrence != 'none' else '日期', self.date)
        time_row = QHBoxLayout()
        self.all_day = QCheckBox('全天'); self.all_day.setChecked(not event.has_time)
        self.time = QTimeEdit(QTime(event.dt.hour, event.dt.minute)); self.time.setDisplayFormat('HH:mm')
        time_row.addWidget(self.all_day); time_row.addWidget(self.time, 1); form.addRow('开始时间', time_row)
        self.has_end = QCheckBox('设置结束时间' if event.has_time else '设置结束日期')
        self.has_end.setChecked(bool(event.end)); form.addRow('', self.has_end)
        end = datetime.fromisoformat(event.end).astimezone(TZ) if event.end else event.dt + timedelta(hours=1)
        if not event.has_time:
            end = (end - timedelta(days=1)) if event.end else event.dt
        end_row = QHBoxLayout()
        self.end_date = QDateEdit(QDate(end.year, end.month, end.day))
        self.end_date.setCalendarPopup(True); self.end_date.setDisplayFormat('yyyy年MM月dd日')
        self.end_time = QTimeEdit(QTime(end.hour, end.minute)); self.end_time.setDisplayFormat('HH:mm')
        self.end_label = QLabel('结束时间')
        end_row.addWidget(self.end_date, 1); end_row.addWidget(self.end_time); form.addRow(self.end_label, end_row)
        remind_row = QHBoxLayout()
        self.remind = QCheckBox('提醒'); self.remind.setChecked(event.reminder_minutes >= 0)
        self.minutes = QSpinBox(); self.minutes.setRange(0, 10080); self.minutes.setSuffix(' 分钟')
        self.minutes.setValue(max(0, event.reminder_minutes)); self.minutes.setPrefix('提前 ')
        remind_row.addWidget(self.remind); remind_row.addWidget(self.minutes, 1); form.addRow('提醒设置', remind_row)
        self.all_day_hint = QLabel('全天事项在当天首次连接日历屏时提醒一次。')
        self.all_day_hint.setWordWrap(True); self.all_day_hint.setObjectName('muted'); form.addRow('', self.all_day_hint)
        self.location = QLineEdit(event.location); self.location.setMaxLength(300); form.addRow('地点', self.location)
        self.recurrence = QComboBox(); self.recurrence.addItems(['不重复', '每天', '每周', '每月'])
        self.recurrence.setCurrentIndex(['none', 'daily', 'weekly', 'monthly'].index(event.recurrence))
        form.addRow('重复', self.recurrence)
        until_row = QHBoxLayout()
        self.has_until = QCheckBox('截至'); self.has_until.setChecked(bool(event.repeat_until))
        until = datetime.fromisoformat(event.repeat_until).date() if event.repeat_until else event.dt.date()
        self.until = QDateEdit(QDate(until.year, until.month, until.day)); self.until.setCalendarPopup(True)
        self.until.setDisplayFormat('yyyy年MM月dd日'); until_row.addWidget(self.has_until); until_row.addWidget(self.until, 1)
        form.addRow('重复截止', until_row)
        self.notes = QTextEdit(); self.notes.setAcceptRichText(False); self.notes.setPlainText(event.notes)
        self.notes.setMinimumHeight(75); form.addRow('备注', self.notes)
        self.error = QLabel(); self.error.setWordWrap(True); self.error.setStyleSheet('color:#b54a43;'); layout.addWidget(self.error)
        buttons = QHBoxLayout()
        self.delete_button = QPushButton('删除整个系列' if event.recurrence != 'none' else '删除此日程')
        self.delete_button.setStyleSheet('QPushButton { background:#b54a43; color:white; }')
        self.delete_button.setAutoDefault(False)
        self.delete_button.clicked.connect(self.delete); buttons.addWidget(self.delete_button); buttons.addStretch()
        cancel = QPushButton('取消'); cancel.setAutoDefault(False); cancel.clicked.connect(self.reject); buttons.addWidget(cancel)
        self.save_button = QPushButton('保存修改'); self.save_button.setObjectName('primary')
        self.save_button.setDefault(True)
        self.save_button.clicked.connect(self.save); buttons.addWidget(self.save_button); layout.addLayout(buttons)
        self._last_start = event.dt
        self.all_day.toggled.connect(self.update_controls); self.has_end.toggled.connect(self.update_controls)
        self.remind.toggled.connect(self.update_controls); self.has_until.toggled.connect(self.update_controls)
        self.recurrence.currentIndexChanged.connect(self.update_controls)
        self.date.dateChanged.connect(self.move_end_with_start); self.time.timeChanged.connect(self.move_end_with_start)
        self.update_controls()

    def present(self, screen):
        area = screen.availableGeometry()
        self.resize(min(self.width(), area.width() - 32), min(self.height(), area.height() - 64))
        self.move(area.center() - self.rect().center())
        self.show()
        self.focus_editor()

    def focus_editor(self):
        self.raise_()
        self.activateWindow()

    def start_datetime(self):
        day = self.date.date().toPython()
        clock = self.time.time().toPython()
        return datetime.combine(day, clock, TZ).replace(second=0, microsecond=0)

    def move_end_with_start(self):
        current = self.start_datetime()
        delta = current - self._last_start; self._last_start = current
        if self.has_end.isChecked():
            end = datetime.combine(self.end_date.date().toPython(), self.end_time.time().toPython(), TZ) + delta
            self.end_date.setDate(QDate(end.year, end.month, end.day)); self.end_time.setTime(QTime(end.hour, end.minute))

    def update_controls(self, *_):
        day = self.all_day.isChecked()
        self.time.setEnabled(not day)
        self.has_end.setText('设置结束日期' if day else '设置结束时间')
        self.end_label.setText('结束日期（含当天）' if day else '结束时间')
        self.end_date.setEnabled(self.has_end.isChecked()); self.end_time.setVisible(not day)
        self.end_time.setEnabled(self.has_end.isChecked() and not day)
        self.minutes.setEnabled(self.remind.isChecked() and not day); self.minutes.setVisible(not day)
        self.all_day_hint.setVisible(day)
        repeats = self.recurrence.currentIndex() > 0
        self.has_until.setEnabled(repeats); self.until.setEnabled(repeats and self.has_until.isChecked())

    def values(self):
        raw = asdict(self.record)
        start = self.start_datetime()
        day = self.all_day.isChecked()
        if day: start = start.replace(hour=0, minute=0)
        end = None
        if self.has_end.isChecked():
            end = datetime.combine(self.end_date.date().toPython(), self.end_time.time().toPython(), TZ)
            if day: end = end.replace(hour=0, minute=0) + timedelta(days=1)
        raw.update(title=self.title.text().strip(), start=start.isoformat(), end=end.isoformat() if end else None,
            all_day=day, time_specified=not day, location=self.location.text().strip(), notes=self.notes.toPlainText(),
            reminder_minutes=self.minutes.value() if self.remind.isChecked() else -1,
            recurrence=['none', 'daily', 'weekly', 'monthly'][self.recurrence.currentIndex()],
            repeat_until=self.until.date().toPython().isoformat() if self.recurrence.currentIndex() and self.has_until.isChecked() else None)
        if len(raw['notes']) > 2000:
            raise Clarification('备注最多2000字，请缩短后保存。')
        return asdict(validate_event(raw, self.record.id))

    def save(self):
        try:
            action = {'kind': 'update', 'event_id': self.record.id, 'event': self.values(), '_expected_event': asdict(self.record)}
            self.apply(action)
        except (Clarification, ValueError) as error:
            self.error.setText(str(error)); return
        self.accept()

    def delete(self):
        try:
            self.apply({'kind': 'delete', 'event_id': self.record.id, '_expected_event': asdict(self.record)})
        except (Clarification, ValueError) as error:
            self.error.setText(str(error)); return
        self.accept()
