"""Win32 settings, message pump and region tests. Use synthetic pixels only."""
import ctypes as c
from ctypes import wintypes as w
from pathlib import Path
import sys

import pytest

from deskbuddy.backend import native

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or not hasattr(native, "SettingsWindow"), reason="Rust settings v6"
)


@pytest.fixture
def user():
    u = c.WinDLL("user32")
    u.SendMessageW.argtypes = u.PostMessageW.argtypes = w.HWND, w.UINT, w.WPARAM, w.LPARAM
    u.SendMessageW.restype = w.LPARAM
    u.SetWindowTextW.argtypes = w.HWND, w.LPCWSTR
    u.IsWindow.argtypes = (w.HWND,)
    u.GetWindowTextW.argtypes = w.HWND, w.LPWSTR, c.c_int
    u.GetParent.argtypes = (w.HWND,)
    u.GetParent.restype = w.HWND
    return u


@pytest.fixture
def window(user):
    icon = Path(__file__).resolve().parents[1] / "assets/deskbuddy.ico"
    ui = native.SettingsWindow(True, str(icon))
    handle = ui.handle
    try:
        ui.show()
        yield ui
    finally:
        ui.close()
        ui.close()
        assert not user.IsWindow(handle)


def test_navigation_scroll_and_save_commands(window, user):
    ui = window
    ui.resize(820, 550)
    for page, key in [("overview", "new_note"), ("general", "compose_hotkey"), ("screen", "export"),
                      ("touch", "screen_theme"), ("api", "model_base"), ("routes", "model_route_calendar"),
                      ("wechat", "login"), ("news", "news_limit")]:
        ui.select(page)
        assert ui.bounds(key)[4]
        assert ui.bounds("save")[4]
    save = ui.bounds("save")
    before = ui.bounds("news_limit")[1]
    user.SendMessageW(ui.control("news_limit"), 0x20A, (-120 & 0xffff) << 16, 0)
    assert ui.bounds("news_limit")[1] < before and ui.bounds("save") == save
    user.SendMessageW(ui.control("save"), 0xF5, 0, 0)
    user.SendMessageW(ui.control("news_limit"), 0x100, 27, 0)
    assert ui.events() == ["save", "close"]


def test_masked_input_and_offline_model_display(window, user):
    ui = window
    ui.select("api")
    field = ui.control("model_key")
    assert user.SendMessageW(field, 0xD2, 0, 0)  # EM_GETPASSWORDCHAR
    assert user.SetWindowTextW(field, "temporary-test-only")
    assert ui.events() == ["model_key"]
    ui.set("model_key", "")
    ui.set("model_id", "saved-model")
    ui.choices("model_id", [])
    ui.enable("model_id", False)
    text = c.create_unicode_buffer(100)
    user.GetWindowTextW(ui.control("model_id"), text, 100)
    assert ui.get("model_id") == text.value == "saved-model"
    ui.choices("model_id", ["a", "b"])
    assert ui.get("model_id") == "saved-model"
    assert user.SendMessageW(ui.control("model_id"), 0x146, 0, 0) == 2  # CB_GETCOUNT
    ui.set("model_id", "b")
    ui.select("routes")
    ui.select("api")
    assert ui.get("model_id") == "b" and not ui.get("model_key")
    assert not ui.events()


def test_wechat_qr_reflows_controls(window):
    window.select("wechat")
    before = window.bounds("login")[1]
    assert not window.bounds("code")[4]
    window.set_qr(bytes([0, 1, 0]) * 300)
    window.options(True, True, 0)
    assert window.bounds("login")[1] > before and window.bounds("code")[4]
    with pytest.raises(ValueError):
        window.set_qr(b"bad")
    window.set_qr(b"")
    assert window.bounds("login")[1] == before


def test_native_loop_dispatch_and_cancellation(window, user):
    pump = native.DesktopLoop()
    calls = []
    timer = pump.after(0, lambda: calls.append("cancelled"))
    pump.after_cancel(timer)
    assert user.PostMessageW(window.control("api"), 0xF5, 0, 0)

    def first():
        calls.extend(window.events())
        pump.after(0, pump.destroy)

    pump.after(5, first)
    pump.after(1000, pump.destroy)
    pump.mainloop()
    assert calls == ["api"]


def test_synthetic_capture_drag_and_cancel(user, monkeypatch):
    from PIL import Image
    from pc.capture import NativeCapture
    from pc import capture

    picture = Image.new("RGB", (120, 90), "steelblue")
    picture.putpixel((10, 12), (255, 0, 0))
    picture.putpixel((97, 69), (0, 255, 0))

    def synthetic(selector):
        window = selector(-3000, -3000, *picture.size, picture.tobytes("raw", "BGRX"))
        return window, None if hasattr(window, "selected_rgb") else picture.copy()

    monkeypatch.setattr(capture, "_capture_window", synthetic)
    for end in ((10, 12), (11, 13), (95, 69), None):
        result = []
        tasks = []
        raw = end == (11, 13)
        overlay = NativeCapture(lambda ms, callback: tasks.append(callback), result.append,
                                rgb_image=(lambda size, pixels: (size, pixels)) if raw else None)
        h = overlay.window.handle
        try:
            user.SendMessageW(h, 0x201, 1, 98 | 70 << 16)
            if end is None:
                user.SendMessageW(h, 0x100, 27, 0)
            else:
                point = end[0] | end[1] << 16
                user.SendMessageW(h, 0x200, 1, point)
                user.SendMessageW(h, 0x202, 0, point)
            tasks.pop()()
            assert not user.IsWindow(h)
            if end == (10, 12):
                assert result[0].size == (88, 58)
                assert result[0].getpixel((0, 0)) == picture.getpixel((10, 12))
                assert result[0].getpixel((87, 57)) == picture.getpixel((97, 69))
            elif raw:
                assert result == [((87, 57), picture.crop((11, 13, 98, 70)).tobytes())]
            else:
                assert result == [None]
        finally:
            overlay.close()
