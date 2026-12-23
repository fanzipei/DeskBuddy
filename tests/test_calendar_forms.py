"""Drive only test-owned controls. Never touch the real clipboard, hotkeys or database."""
import ctypes as c
from ctypes import wintypes as w
from dataclasses import asdict
import sys
from unittest.mock import Mock

import pytest

from deskbuddy.backend import native

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or not hasattr(native, "CalendarForm"), reason="Windows Rust calendar forms"
)


@pytest.fixture
def user():
    u = c.WinDLL("user32")
    u.GetDlgItem.argtypes = w.HWND, c.c_int
    u.GetDlgItem.restype = w.HWND
    u.SetWindowTextW.argtypes = w.HWND, w.LPCWSTR
    u.SendMessageW.argtypes = w.HWND, w.UINT, w.WPARAM, w.LPARAM
    u.SendMessageW.restype = w.LPARAM
    u.IsWindow.argtypes = u.IsWindowEnabled.argtypes = (w.HWND,)
    return u


@pytest.fixture
def controller(tmp_path):
    from PySide6.QtWidgets import QApplication
    from calendar_pet.core import Store, Settings

    app = QApplication.instance() or QApplication([])
    obj = Mock(settings=Settings(), store=Store(tmp_path / "test.sqlite3"))
    obj.apply_panel_action.side_effect = lambda change: obj.store.apply([change])
    try:
        yield obj
    finally:
        obj.store.db.close()
        app.processEvents()


def create(controller, **fields):
    data = dict(title="设计会", start="2028-02-28T23:30:00+08:00", end="2028-02-29T01:00:00+08:00",
                recurrence="weekly", repeat_until="2028-04-29", notes="第一行\n第二行", reminder_minutes=15)
    data.update(fields)
    changed, _ = controller.store.apply([{"kind": "create", "event": data}])
    return changed[0]


@pytest.fixture
def editor(controller):
    from calendar_pet.forms import NativeEditor

    event = create(controller)
    dialog = NativeEditor(controller, event, event)
    dialog.window.show_at((-4000, 0, 1600, 1200), 1.25, False, False)
    try:
        yield dialog
    finally:
        dialog.close()


def click(user, window, item):
    user.SendMessageW(user.GetDlgItem(window.handle, item), 0xF5, 0, 0)  # BM_CLICK


def test_edit_series_save_validate_and_undo(editor, controller, user):
    p = editor.window
    hwnd = p.handle
    original = controller.store.all()[0]
    # Legacy timed records have an implicit clock. As in Qt, saving makes it explicit.
    assert editor.values() == {**asdict(original), "time_specified": True}
    name = user.GetDlgItem(hwnd, 20)
    assert user.SetWindowTextW(name, " ")
    click(user, p, 11)
    editor.dispatch()
    assert p.visible() and not controller.apply_panel_action.called
    assert user.SetWindowTextW(name, "新的名称")
    assert user.SetWindowTextW(user.GetDlgItem(hwnd, 28), "10081")
    with pytest.raises(ValueError, match="10080"):
        editor.values()
    click(user, p, 27)  # reminder off
    click(user, p, 11)
    click(user, p, 11)
    editor.dispatch()
    assert not user.IsWindow(hwnd)
    controller.apply_panel_action.assert_called_once()
    saved = controller.store.all()[0]
    assert saved.title == "新的名称" and saved.reminder_minutes == -1
    assert saved.repeat_until == original.repeat_until and saved.id == original.id
    assert controller.store.undo() and controller.store.all() == [original]


def test_all_day_exclusive_end_and_stale_update(controller, user):
    from calendar_pet.forms import NativeEditor

    record = create(controller, start="2028-02-28T00:00:00+08:00", all_day=True,
                    end="2028-03-01T00:00:00+08:00", time_specified=False)
    editor = NativeEditor(controller, record, record)
    p = editor.window
    try:
        p.show_at((-4000, 0, 1000, 750), 1, True, False)
        assert editor.values() == asdict(record)
        assert not user.IsWindowEnabled(user.GetDlgItem(p.handle, 22))
        controller.store.apply([{"kind": "update", "event_id": record.id, "event": {"title": "已在别处修改"}}])
        click(user, p, 11)
        editor.dispatch()
        assert p.visible() and controller.store.all()[0].title == "已在别处修改"
        user.SendMessageW(user.GetDlgItem(p.handle, 33), 0x100, 27, 0)
        editor.dispatch()
        assert not p.handle
    finally:
        editor.close()


def test_date_notification_shifts_end_across_midnight(editor, user):
    class Header(c.Structure):
        _fields_ = [("source", w.HWND), ("id", c.c_size_t), ("code", w.UINT)]

    hwnd = editor.window.handle
    start = user.GetDlgItem(hwnd, 21)
    new_date = (c.c_ushort * 8)(2028, 2, 0, 29, 0, 0, 0, 0)
    assert user.SendMessageW(start, 4098, 0, c.addressof(new_date))  # DTM_SETSYSTEMTIME
    header = Header(start, 21, 4294966537)  # DTN_DATETIMECHANGE
    user.SendMessageW(hwnd, 0x4E, 21, c.addressof(header))
    saved = editor.values()
    assert saved["start"] == "2028-02-29T23:30:00+08:00"
    assert saved["end"] == "2028-03-01T01:00:00+08:00"
    click(user, editor.window, 24)
    assert editor.values()["end"] is None
    click(user, editor.window, 31)
    assert editor.values()["repeat_until"] is None


def test_compose_controls_and_attachments(controller, user):
    from PySide6.QtGui import QImage
    from calendar_pet.forms import NativeComposer

    composer = NativeComposer(controller)
    p = composer.window
    try:
        p.show_at((-4000, 0, 960, 800), 1, False, False)
        field = user.GetDlgItem(p.handle, 40)
        p.insert("第一行\n第二行")
        assert composer.get_text() == "第一行\n第二行"
        image = QImage(100, 80, QImage.Format.Format_RGB32)
        image.fill(0xFFAA3300)
        composer.add_image(image)
        for path in ["1.pdf", "1.pdf", "2.xlsx", "3.txt", "4.pdf", "5.exe"]:
            composer.add_file(path)
        assert composer.files == ["1.pdf", "2.xlsx", "3.txt"]
        click(user, p, 51)
        composer.dispatch()
        assert composer.files == ["2.xlsx", "3.txt"]
        click(user, p, 50)
        composer.dispatch()
        assert not composer.images
        composer.set_busy(True)
        p.insert("不可写")
        assert composer.get_text() == "第一行\n第二行"
        click(user, p, 11)
        composer.dispatch()
        controller.submit.assert_not_called()
        composer.set_busy(False)
        click(user, p, 11)
        composer.dispatch()
        controller.submit.assert_called_once()
        user.SendMessageW(field, 0x302, 0, 0)  # WM_PASTE queued, never access actual clipboard
        assert p.events() == [("paste", "")]
        click(user, p, 42)
        click(user, p, 43)
        click(user, p, 45)
        assert p.events() == [("capture", ""), ("file", ""), ("undo", "")]
        user.SendMessageW(field, 0x100, 27, 0)
        assert not p.visible() and composer.get_text() == "第一行\n第二行"
        composer.reset()
        assert not composer.get_text() and not composer.files
    finally:
        composer.close()


def test_attachment_draft_needs_second_submit(controller, user):
    from calendar_pet.app import Controller
    from calendar_pet.forms import NativeComposer

    composer = NativeComposer(controller)
    controller.composer = composer
    controller.commit_actions.side_effect = lambda actions: Controller.commit_actions(controller, actions)
    controller.submit.side_effect = lambda: Controller.submit(controller)
    try:
        composer.add_file("测试日程.ics")
        composer.set_busy(True)
        response = {"status": "ready", "actions": [{"kind": "create", "event": {
            "title": "讨论会", "start": "2028-02-29T09:00:00+08:00"}}]}
        controller.show_draft.side_effect = lambda result: Controller.show_draft(controller, result)
        Controller.handle_plan(controller, response, force_draft=True)
        assert composer.reviewing and "讨论会" in composer.get_text()
        assert not composer.files and not controller.store.all()
        click(user, composer.window, 11)
        composer.dispatch()
        assert controller.store.all()[0].title == "讨论会"
        assert not composer.get_text() and not composer.reviewing
        controller.task.assert_not_called()
    finally:
        composer.close()


def test_explicit_midnight_and_series_guard(controller, user):
    from calendar_pet.forms import NativeEditor

    event = create(controller, start="2028-02-29T00:00:00+08:00", time_specified=True)
    editor = NativeEditor(controller, event, event)
    try:
        assert editor.values() == asdict(event)
        click(user, editor.window, 13)
        assert editor.window.events() == [("delete", "")]
        controller.apply_panel_action.assert_not_called()
    finally:
        editor.close()


def test_ctrl_enter_submits_once_without_inserting_newline(user):
    # Modify the test thread's key state only. No global keyboard events.
    p = native.CalendarForm(False)
    try:
        field = user.GetDlgItem(p.handle, 40)
        keys = (c.c_ubyte * 256)()
        assert user.GetKeyboardState(keys)
        try:
            state = (c.c_ubyte * 256).from_buffer_copy(keys)
            state[17] = 128
            assert user.SetKeyboardState(state)
            user.SendMessageW(field, 0x100, 13, 1)
            user.SendMessageW(field, 0x100, 13, 1 << 30)
            user.SendMessageW(field, 0x102, 10, 0)
        finally:
            user.SetKeyboardState(keys)
        assert p.events() == [("submit", "")] and p.text() == ""
    finally:
        p.close()


def test_composer_paste_uses_isolated_worker_and_discards_late_results(controller, monkeypatch):
    from concurrent.futures import Future
    from io import BytesIO
    from PIL import Image
    from calendar_pet.forms import NativeComposer
    from pc import selection

    monkeypatch.setattr(selection, "clipboard_worker", lambda: "test-only")
    monkeypatch.setattr(NativeComposer, "_qt_paste", lambda _: pytest.fail("unexpected Qt clipboard access"))
    composer = NativeComposer(controller)
    try:
        composer.window.show_at((-4000, 0, 960, 800), 1, False, False)

        def paste(payload, data=b""):
            monkeypatch.setattr(selection, "read_paste", lambda _: (payload, data))
            composer.paste()
            composer.pending_paste.result(timeout=2)
            composer.dispatch()
            assert composer.pending_paste is None

        paste({"kind": "text", "text": "测试📅\r\n第二行"})
        assert composer.get_text() == "测试📅\n第二行"
        paste({"kind": "files", "paths": ["行程.pdf", "行程.pdf", "车票.png"]})
        assert composer.files == ["行程.pdf", "车票.png"]
        paste({"kind": "rgba", "width": 1, "height": 1}, bytes([7, 10, 33, 255]))
        assert composer.images[0].pixelColor(0, 0).getRgb() == (7, 10, 33, 255)
        buf = BytesIO()
        Image.new("RGB", (3, 2), (1, 2, 3)).save(buf, "PNG")
        paste({"kind": "png"}, buf.getvalue())
        assert composer.images[1].pixelColor(2, 1).getRgb() == (1, 2, 3, 255)
        composer.reset()
        paste({"kind": "rgba", "width": 99, "height": 99}, b"bad")
        assert not composer.images
        task = Future()
        task.set_result(({"kind": "text", "text": "stale"}, b""))
        composer.pending_paste = task
        composer.hide()
        composer.dispatch()
        assert not composer.get_text() and composer.pending_paste is None
    finally:
        composer.close()
