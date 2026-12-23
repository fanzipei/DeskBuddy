"""No clipboard access. Exercise process selection and the binary response protocol."""
import json
from pathlib import Path
import subprocess
from unittest.mock import Mock

import pytest

from deskbuddy.backend import native
from pc import selection


def test_selection_worker_dispatch_and_version(monkeypatch):
    helper = selection.clipboard_worker()
    if getattr(native, "API_VERSION", 0) >= 8:
        assert helper and helper.is_file()
        value = subprocess.check_output([str(helper), "--version"], creationflags=subprocess.CREATE_NO_WINDOW)
        assert json.loads(value) == {"protocol": 1}
    else:
        assert helper is None
    run = Mock(return_value=Mock(returncode=0, stdout=json.dumps({"ok": True, "text": "测试"})))
    monkeypatch.setattr(selection.subprocess, "run", run)
    assert selection.capture_selection() == "测试"
    command = run.call_args.args[0]
    if helper:
        assert command == [str(helper), "--selection"]
    else:
        assert command[1:] == ["-m", "pc.selection"]
    assert run.call_args.kwargs["timeout"] == 8


def test_worker_not_installed_preserves_python_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr("deskbuddy.backend.native", Mock(API_VERSION=8, __file__=str(tmp_path / "_native.pyd")))
    assert selection.clipboard_worker() is None


def test_worker_binary_data_and_recoverable_errors(monkeypatch):
    helper = Path("synthetic.exe")
    pixels = b"\n\r\x00\xff"
    run = Mock(return_value=Mock(returncode=0, stdout=b'{"kind":"rgba","width":1,"height":1}\n' + pixels))
    monkeypatch.setattr(selection.subprocess, "run", run)
    result, raw = selection.read_paste(helper)
    assert result["kind"] == "rgba" and raw == pixels
    assert run.call_args.args[0] == [str(helper), "--paste"]
    run.return_value.stdout = b"bad frame"
    with pytest.raises(ValueError, match="格式"):
        selection.read_paste(helper)
    run.return_value.stdout = '{"ok":false,"error":"剪贴板忙"}\n'.encode()
    with pytest.raises(ValueError, match="剪贴板忙"):
        selection.read_paste(helper)
    run.side_effect = subprocess.TimeoutExpired("helper", 3)
    with pytest.raises(ValueError, match="超时"):
        selection.read_paste(helper)
