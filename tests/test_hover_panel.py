"""Drive only temporary Win32 windows, with no global mouse or keyboard input."""
from datetime import date
import sys

import pytest

from deskbuddy.backend import native

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or not hasattr(native, "HoverPanel"), reason="Windows Rust hover panel"
)
TODAY = date(2024, 1, 31).toordinal()


@pytest.fixture
def user():
    import ctypes as c
    from ctypes import wintypes as w

    lib = c.WinDLL("user32")
    lib.GetDlgItem.argtypes = w.HWND, c.c_int
    lib.GetDlgItem.restype = w.HWND
    lib.SetWindowTextW.argtypes = w.HWND, w.LPCWSTR
    lib.SendMessageW.argtypes = w.HWND, w.UINT, w.WPARAM, w.LPARAM
    lib.SendMessageW.restype = w.LPARAM
    lib.UpdateWindow.argtypes = lib.IsWindow.argtypes = (w.HWND,)
    return lib


@pytest.fixture
def panel(user):
    p = native.HoverPanel(TODAY)
    hwnd = p.handle
    try:
        p.show_at(-4000, 0, 1)
        assert p.visible()
        yield p
    finally:
        p.close()
        p.close()
        assert not p.handle and not user.IsWindow(hwnd)


def click(user, p, x, y, double=False):
    user.UpdateWindow(p.handle)
    point = x | y << 16
    user.SendMessageW(p.handle, 0x203 if double else 0x201, 1, point)
    user.SendMessageW(p.handle, 0x202, 0, point)


def test_calendar_navigation_and_selection(user, panel):
    p = panel
    first, last, chosen = p.calendar_range()
    assert last - first == 41 and date.fromordinal(first).weekday() == 0 and chosen == TODAY
    click(user, p, 362, 121)
    assert date.fromordinal(p.calendar_range()[2]) == date(2024, 2, 29)
    click(user, p, 45, 185)
    assert p.calendar_range()[2] == date(2024, 1, 29).toordinal()
    user.SendMessageW(p.handle, 0x100, 0x27, 0)  # right
    assert p.calendar_range()[2] == TODAY - 1
    click(user, p, 300, 121)
    assert p.calendar_range()[2] == TODAY
    assert p.events() == [("date", [])] * 4
    p.set_agenda([TODAY], [("id/start", "09:00", "测试会议", "办公室", "带资料")])
    user.UpdateWindow(p.handle)
    user.SendMessageW(p.handle, 0x200, 0, 60 | 440 << 16)
    assert "带资料" in p.tooltip()
    click(user, p, 60, 440, double=True)
    click(user, p, 306, 390)
    assert p.events() == [("edit_event", ["id/start"]), ("add", ["2024-01-31"])]
    p.show_at(-4000, 10, 1.5)
    p.update_style(TODAY, True)
    click(user, p, 525, 45)
    assert p.events() == [("settings", [])]
    with pytest.raises(ValueError):
        p.show_at(0, 0, 0)


def test_note_save_and_delete_restore_draft(user, panel):
    p = panel
    click(user, p, 300, 77)
    assert p.is_notes() and p.events() == [("snapshot", [])]
    p.set_notes([("a", "原文"), ("b", "https://example.com/" + "abc" * 100)], 2, 5, True, 3610, 0)
    edit = user.GetDlgItem(p.handle, 20)
    assert user.SetWindowTextW(edit, "草稿\r\n第二行")
    click(user, p, 90, 318, double=True)
    click(user, p, 55, 250)
    assert p.events() == [("remove", ["a"])]
    click(user, p, 230, 250)  # cancel
    click(user, p, 90, 318, double=True)
    assert user.SetWindowTextW(edit, "修改后的正文")
    click(user, p, 325, 250)
    p.send_note()
    assert p.events() == [("save", ["a", "修改后的正文"])]
    p.complete("模拟保存失败")
    p.send_note()
    assert p.events() == [("save", ["a", "修改后的正文"])]
    p.complete("")
    click(user, p, 90, 318, double=True)
    p.delete_note("stale")
    p.delete_note("a")
    assert p.events() == [("delete_note", ["a"])]
    p.complete("")
    p.hide()
    p.prepare()
    assert p.is_notes()
    p.send_note()
    assert p.events() == [("save", ["", "草稿\n第二行"])]
    p.complete("")
    p.prepare()
    assert not p.is_notes()


def test_reorder_and_snapshot_during_drag(user, panel):
    p = panel
    p.write_note()
    p.events()
    notes = [(key, key) for key in "abc"]
    p.set_notes(notes, 0, 0, False, 0, -1)
    for refresh in (False, True):
        user.UpdateWindow(p.handle)
        user.SendMessageW(p.handle, 0x201, 1, 90 | 315 << 16)
        user.SendMessageW(p.handle, 0x200, 1, 90 | 454 << 16)
        if refresh:
            p.set_notes(notes[1:], 0, 0, False, 0, -1)
        user.SendMessageW(p.handle, 0x202, 0, 90 | 454 << 16)
        assert p.events() == ([] if refresh else [("order", ["b", "c", "a"])])
        click(user, p, 90, 318, double=True)
        p.send_note()
        assert p.events() == [("save", ["b", "b"])]
        p.complete("")
    user.SendMessageW(p.handle, 0x100, 9, 0)
    assert not p.is_notes()
    user.SendMessageW(p.handle, 0x100, 27, 0)
    assert not p.visible()


def test_controller_routes_actions_and_confirms_before_delete(user):
    from queue import Queue
    from unittest.mock import Mock
    from PySide6.QtWidgets import QApplication
    from calendar_pet.core import Event, now
    from calendar_pet.panel import NativePanel, event_days

    app = QApplication.instance() or QApplication([])
    controller = Mock()
    controller.desktop.events = Queue()
    event = Event("event1", "测试", "2024-02-27T10:00:00+08:00", "2024-03-01T00:00:00+08:00")
    assert list(event_days(event, date(2024, 2, 28), date(2024, 3, 1))) == [
        date(2024, 2, 28), date(2024, 2, 29)]
    controller.store.between.return_value = [event]
    adapter = NativePanel(controller)
    try:
        adapter.set_link(True)
        adapter.set_battery(4010, 80)
        adapter.refresh_marks()
        p = adapter.window
        p.show_at(-4000, 0, 1)
        assert p.calendar_range()[2] == now().date().toordinal()
        click(user, p, 75, 438, double=True)
        click(user, p, 310, 392)
        adapter.dispatch()
        controller.show_editor.assert_called_once_with(event)
        controller.show_composer.assert_called_once_with("")
        adapter.write_note()
        adapter.dispatch()
        commands = controller.desktop.events
        assert commands.get_nowait() == ("panel_snapshot", None)
        adapter.show_touch_snapshot(True, 0, 0, [("key", "待修改")], {"valid": True, "percent": 0})
        click(user, p, 60, 320, double=True)
        adapter.confirm_delete = Mock(side_effect=[False, True])
        for _ in range(2):
            click(user, p, 53, 250)
            adapter.dispatch()
            assert commands.empty()
        adapter.dispatch()
        assert commands.get_nowait() == ("panel_delete", "key")
        adapter.note_saved("")
        adapter.set_draft("新便签")
        adapter.send_note()
        adapter.dispatch()
        assert commands.get_nowait() == ("panel_note", (None, "新便签"))
    finally:
        adapter.close()
        app.processEvents()
