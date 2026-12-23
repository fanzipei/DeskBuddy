"""Shared composer state and bridges for the native calendar windows."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime
import json
import logging
from pathlib import Path
import sqlite3

from PySide6.QtCore import QObject, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QImage
from PySide6.QtWidgets import QApplication

from deskbuddy.backend import native
from .core import ROOT, TZ, validate_event


class ComposerState:
    def init_state(self, controller):
        self.controller = controller
        self.images = []
        self.files = []
        self.conversation = []
        self.reviewing = False
        self.draft_text = ''
        self.draft_actions = None
        self.busy = False

    def add_file(self, path):
        from .inputs import FILE_TYPES
        if self.busy:
            return
        if Path(path).suffix.lower() not in FILE_TYPES:
            self.set_feedback('支持图片、PDF、DOCX、XLSX、PPTX、文本、CSV、ICS 和 HTML 文件。')
            return
        if path in self.files:
            return
        if len(self.images) + len(self.files) >= 4:
            self.set_feedback('一次最多添加 4 个附件。')
            return
        self.files.append(path)
        self.reviewing = False
        self.draft_actions = None
        self.refresh_images()

    def add_image(self, image):
        if self.busy or image.isNull():
            return
        if len(self.images) + len(self.files) >= 4:
            self.set_feedback('一次最多添加 4 个附件。')
            return
        if image.width() * image.height() > 40_000_000:
            image = image.scaled(2200, 2200, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        self.images.append(image)
        self.reviewing = False
        self.draft_actions = None
        self.refresh_images()

    def remove_file(self, index):
        if not self.busy and index < len(self.files):
            self.files.pop(index)
            self.refresh_images()

    def remove_image(self, index):
        if not self.busy and index < len(self.images):
            self.images.pop(index)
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
        self.set_text('')
        self.refresh_images()
        self.set_feedback('新话题准备好了。告诉我接下来要记什么。')
        self.focus_input()


def create_composer(controller):
    if hasattr(native, "CalendarForm"):
        try:
            return NativeComposer(controller)
        except OSError:
            logging.exception("Native composer failed, using Qt")
    from .ui import Composer
    return Composer(controller)


def create_editor(controller, record, occurrence):
    if hasattr(native, "CalendarForm"):
        try:
            return NativeEditor(controller, record, occurrence)
        except (ValueError, OSError):
            logging.exception("Native editor failed, using Qt")
    from .editor import EventEditor
    return EventEditor(record, controller.apply_panel_action, occurrence)


def present(window, screen, dark, review=False):
    area = screen.availableGeometry()
    origin = screen.geometry().topLeft()
    ratio = screen.devicePixelRatio()
    point = origin + (area.topLeft() - origin) * ratio
    window.show_at((point.x(), point.y(), round(area.width() * ratio), round(area.height() * ratio)),
                   ratio, dark, review)


class NativeForm(QObject):
    def __init__(self, controller, *, editor):
        super().__init__()
        self.controller = controller
        self.window = native.CalendarForm(editor)
        self.window.set_icon(str(ROOT / "assets" / "deskbuddy.ico"))
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.dispatch)
        self.timer.start(35)

    def present(self, screen):
        present(self.window, screen, self.controller.settings.theme == "dark", getattr(self, "reviewing", False))

    def isVisible(self):
        return self.window.visible()

    def close(self):
        self.timer.stop()
        self.window.close()


class NativeEditor(NativeForm):
    finished = Signal(int)

    def __init__(self, controller, record, occurrence):
        super().__init__(controller, editor=True)
        self.record = record
        raw = asdict(record)
        raw.update(start=record.dt.replace(tzinfo=None).isoformat(), all_day=not record.has_time)
        if record.end:
            raw["end"] = datetime.fromisoformat(record.end).astimezone(TZ).replace(tzinfo=None).isoformat()
        try:
            self.window.load(json.dumps(raw, ensure_ascii=False), occurrence.dt.date().isoformat())
        except Exception:
            self.close()
            raise
        logging.info("Event editor: Rust/Win32")

    def focus_editor(self):
        self.window.focus()

    def values(self):
        raw = json.loads(self.window.values())
        for key in ("start", "end"):
            if raw[key]:
                raw[key] = datetime.fromisoformat(raw[key]).replace(tzinfo=TZ).isoformat()
        return asdict(validate_event(raw, self.record.id))

    def dispatch(self):
        for command, _ in self.window.events():
            if command == "cancel":
                self.close()
                self.finished.emit(0)
                return
            action = {"event_id": self.record.id, "_expected_event": asdict(self.record)}
            try:
                if command == "save":
                    action.update(kind="update", event=self.values())
                elif command == "delete":
                    if not self.window.confirm_delete(self.record.title):
                        self.window.feedback("")
                        continue
                    action["kind"] = "delete"
                else:
                    continue
                self.controller.apply_panel_action(action)
            except (ValueError, OSError, sqlite3.Error) as error:
                self.window.feedback(str(error))
                continue
            self.close()
            self.finished.emit(1)
            return


def thumbnail(image):
    scaled = image.scaled(192, 96, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    canvas = QImage(192, 96, QImage.Format.Format_RGB32)
    canvas.fill(Qt.GlobalColor.white)
    from PySide6.QtGui import QPainter
    painter = QPainter(canvas)
    painter.drawImage(QPoint((192 - scaled.width()) // 2, (96 - scaled.height()) // 2), scaled)
    painter.end()
    return bytes(canvas.constBits())


class NativeComposer(NativeForm, ComposerState):
    def __init__(self, controller):
        super().__init__(controller, editor=False)
        self.init_state(controller)
        self.paste_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="calendar-paste")
        self.pending_paste = None
        self.set_feedback("例如，明天下午三点开会，提前 15 分钟提醒。\n图片、文件和复杂内容会先生成草稿，确认后加入日历。")
        logging.info("Calendar composer: Rust/Win32")

    def set_text(self, text):
        self.window.set_text(text)

    def get_text(self):
        return self.window.text()

    def set_feedback(self, text):
        self.window.feedback(text)

    def focus_input(self):
        self.window.focus()

    def hide(self):
        self.window.hide()

    def set_busy(self, busy):
        self.busy = busy
        self.window.set_busy(busy)

    def refresh_images(self):
        items = [("截图", thumbnail(image)) for image in self.images]
        items.extend((Path(path).name, b"") for path in self.files)
        self.window.set_attachments(items)

    def close(self):
        self.paste_worker.shutdown(wait=False, cancel_futures=True)
        self.pending_paste = None
        super().close()

    def paste(self):
        from pc.selection import clipboard_worker, read_paste

        worker = clipboard_worker()
        if worker is None:
            self._qt_paste()
        elif self.pending_paste is None:
            self.focus_input()
            self.pending_paste = self.paste_worker.submit(read_paste, worker)

    def _finish_paste(self):
        task = self.pending_paste
        if task is None:
            return
        if self.busy or not self.isVisible():
            task.cancel()
            self.pending_paste = None
            return
        if not task.done():
            return
        self.pending_paste = None
        try:
            payload, data = task.result()
            kind = payload.get("kind")
            if kind == "text":
                self.window.insert(payload["text"])
            elif kind == "files":
                for path in payload["paths"]:
                    self.add_file(path)
            elif kind in ("rgba", "png"):
                if kind == "png":
                    image = QImage.fromData(data, "PNG")
                else:
                    w, h = payload["width"], payload["height"]
                    if w <= 0 or h <= 0 or len(data) != w * h * 4:
                        raise ValueError("剪贴板图片尺寸无效。")
                    image = QImage(data, w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
                if image.isNull():
                    raise ValueError("无法读取剪贴板图片，请重新复制。")
                self.add_image(image)
            elif kind == "unsupported":
                self._qt_paste()
            else:
                raise ValueError("无法识别剪贴板内容。")
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.set_feedback(str(error))

    def _qt_paste(self):
        source = QApplication.clipboard().mimeData()
        if source is None:
            return
        if source.hasImage():
            self.add_image(QImage(source.imageData()))
        elif source.hasUrls() and any(url.isLocalFile() for url in source.urls()):
            for url in source.urls():
                if url.isLocalFile():
                    self.add_file(url.toLocalFile())
        elif source.hasText():
            self.window.insert(source.text())
        self.focus_input()

    def dispatch(self):
        self._finish_paste()
        for command, value in self.window.events():
            if self.busy:
                continue
            if self.pending_paste is not None:
                if command == "reset":
                    self.pending_paste.cancel()
                    self.pending_paste = None
                else:
                    self.set_feedback("正在读取剪贴板，请稍后再操作。")
                    continue
            if command == "paste":
                self.paste()
            elif command == "file":
                for path in self.window.choose_files():
                    self.add_file(path)
                self.focus_input()
            elif command == "attach":
                self.add_file(value)
            elif command == "remove":
                index = int(value)
                if index < len(self.images):
                    self.remove_image(index)
                else:
                    self.remove_file(index - len(self.images))
            elif command == "reset":
                self.reset()
            elif command == "capture":
                self.controller.capture()
            elif command == "submit":
                self.controller.submit()
            elif command == "undo":
                self.controller.undo()
