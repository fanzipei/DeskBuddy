"""Exercise Win32 ownership with an isolated key, never the user's P key."""
import ctypes
import sys
from unittest.mock import patch

import pytest


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 system hotkeys")
def test_reclaim_shortcut():
    from calendar_pet import native
    user = ctypes.WinDLL("user32", use_last_error=True)
    key = 0x87  # F24
    owner, probe = 0x4A19, 0x4A1A
    if not user.RegisterHotKey(None, owner, 3, key):
        pytest.skip("Ctrl+Alt+F24 already in use")
    with patch.object(native, "QApplication"), patch.object(native.Hotkey, "KEY", key):
        hotkey = None
        try:
            hotkey = native.Hotkey(lambda: None, fallback=True)
            assert hotkey.active_id == hotkey.FALLBACK
            assert hotkey.registration_error == 1409
            assert not hotkey.retry()
            assert user.UnregisterHotKey(None, owner)
            assert hotkey.retry()
            assert hotkey.active_id == hotkey.PRIMARY
            assert hotkey.registration_error == 0
            assert user.RegisterHotKey(None, probe, 7, key)
            assert user.UnregisterHotKey(None, probe)
            assert not user.RegisterHotKey(None, probe, 3, key)
            hotkey.close()
            assert user.RegisterHotKey(None, probe, 3, key)
        finally:
            if hotkey:
                hotkey.close()
            user.UnregisterHotKey(None, owner)
            user.UnregisterHotKey(None, probe)
