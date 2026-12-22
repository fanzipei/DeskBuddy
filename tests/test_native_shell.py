"""Exercise Win32 controls without sending keystrokes to other windows."""
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from deskbuddy.backend import native

pytestmark = pytest.mark.skipif(sys.platform != "win32" or not native, reason="Windows Rust UI")


@pytest.fixture
def shell():
    icon = Path(__file__).resolve().parents[1] / "assets/deskbuddy.ico"
    ui = native.DesktopShell(str(icon), 1.25)
    try:
        yield ui
    finally:
        ui.stop()


def test_commands_and_placement(shell):
    from pc import windows, placement
    for key in ["Ctrl+Alt+p", "CONTROL + space", "Win+Shift+F24", "ALT+9"]:
        with patch.object(windows, "native", None):
            assert native.parse_hotkey(key) == windows.parse_hotkey(key)
    for key in ("Ctrl", "X+P", "Ctrl+Alt+F25", "Ctrl+Ctrl+D"):
        with pytest.raises(ValueError):
            native.parse_hotkey(key)
    with pytest.raises(ValueError):
        shell.register_keys(["Ctrl+Alt+F23", "Alt+Ctrl+F23"])
    work = (-1920, 50, 0, 1030)
    for icon in (None, (-100, 1030, -80, 1050), (-30, 0, -10, 30), (-1950, 300, -1920, 330),
                 (0, 700, 25, 725), (-800, 100, -780, 120)):
        args = work, icon, 450, 300, 12
        assert native.popup_position(*args) == placement.popup_position(*args)


def test_native_edit_and_cleanup(shell):
    import ctypes as c
    from ctypes import wintypes as w

    user = c.WinDLL("user32", use_last_error=True)
    user.GetDlgItem.argtypes = w.HWND, c.c_int
    user.GetDlgItem.restype = w.HWND
    user.SetWindowTextW.argtypes = w.HWND, w.LPCWSTR
    user.GetWindowTextW.argtypes = w.HWND, w.LPWSTR, c.c_int
    user.SendMessageW.argtypes = w.HWND, w.UINT, w.WPARAM, w.LPARAM
    user.IsWindow.argtypes = w.HWND,
    parent, preview = shell.input_handle, shell.preview_handle
    edit = user.GetDlgItem(parent, 11)
    assert edit and user.IsWindow(preview)
    text = c.create_unicode_buffer(512)
    assert user.SetWindowTextW(edit, "测试🌿\r\n第二行")
    user.SendMessageW(edit, 0x102, 13, 0)
    user.SendMessageW(edit, 0x102, 13, 0)
    assert shell.events() == [("native_note", "测试🌿\n第二行")]
    shell.finish_input("保存失败")
    user.GetWindowTextW(edit, text, len(text))
    assert text.value == "测试🌿\r\n第二行"
    user.SendMessageW(edit, 0x102, 13, 0)
    assert shell.events() == [("native_note", "测试🌿\n第二行")]
    shell.finish_input("")
    assert not user.GetWindowTextW(edit, text, len(text))
    user.SendMessageW(parent, 0x8000 + 38, 1, 0x202)
    assert shell.events() == [("settings", "")]
    shell.stop()
    assert not user.IsWindow(parent) and not user.IsWindow(preview)


def test_layered_pet_and_day_frames():
    assert native.mascot_pixels(12, 1) != native.mascot_pixels(13, 1)
    assert len(native.mascot_pixels(31, 2)) == 232 * 252 * 4
    with pytest.raises(ValueError):
        native.mascot_pixels(0, 1)
    pet = native.Mascot()
    try:
        pet.move_to(80, 90)
        pet.refresh(1)
        pet.refresh(31)
        assert pet.position() == (80, 90)
        assert not pet.dragging()
        assert not pet.visible()
    finally:
        pet.close()


def test_dpapi_compatibility():
    from pc import secrets
    from calendar_pet.credentials import crypt

    for raw in (b"", "仅用于测试🌱".encode(), bytes(range(256))):
        protected = crypt(raw)
        with patch.object(secrets, "native", None):
            assert secrets._transform(protected, False) == raw
            previous = secrets._transform(raw, True)
        assert crypt(previous, decrypt=True) == raw
    with pytest.raises(OSError):
        crypt(b"invalid input", decrypt=True)


def test_message_pump_and_atomic_hotkey_reload(shell):
    import ctypes as c
    from ctypes import wintypes as w
    import tkinter as tk

    user = c.WinDLL("user32", use_last_error=True)
    user.PostMessageW.argtypes = w.HWND, w.UINT, w.WPARAM, w.LPARAM
    icon = Path(__file__).resolve().parents[1] / "assets/deskbuddy.ico"
    other = native.DesktopShell(str(icon), 1)
    root = tk.Tk()
    root.withdraw()
    primary, reserved, candidate = (f"Ctrl+Shift+Alt+F{n}" for n in (22, 23, 24))
    try:
        # Temporary window-owned bindings only. No keystrokes are sent.
        shell.register_keys([primary])
        other.register_keys([reserved])
        with pytest.raises(OSError):
            shell.register_keys([candidate, reserved])
        with pytest.raises(OSError):
            other.register_keys([primary])
        other.register_keys([reserved, candidate])
        assert user.PostMessageW(shell.input_handle, 0x312, 101, 0)  # WM_HOTKEY
        assert user.PostMessageW(shell.input_handle, 0x8000 + 38, 1, 0x202)
        root.update()
        assert shell.events() == [("native_capture", ""), ("settings", "")]
        shell.stop()
        other.register_keys([primary])
    finally:
        other.stop()
        root.destroy()
