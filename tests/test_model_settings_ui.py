"""Use real settings fields and DPAPI in a temporary Windows profile."""
import queue
import sys
from unittest.mock import Mock

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk and DPAPI")


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    from deskbuddy.api_profiles import api_profile, api_key_store
    from pc.app import App
    from pc.core import Repository
    from pc.ai import AiClient

    api_key_store(tmp_path, "b"*32).save("text-test-only")
    monkeypatch.setenv("MYLLM_API_KEY", "environment-test-only")
    api_key_store(tmp_path, "a"*32).save("encrypted-test-only")
    repo = Repository(tmp_path)
    repo.configure(model_apis={
        "default": api_profile("文字", "https://old.example.test/v1", "text", "b"*32),
        "img": api_profile("图片", "https://image.example.test/v1", "vision", "a"*32),
    }, model_routes={"screenshot": "img"}, screenshot_enabled=True)
    monkeypatch.setattr(AiClient, "models", lambda *_: ("text", "vision"))
    from calendar_pet.core import Settings

    calendar = Mock(settings=Settings(), events=queue.Queue(), store_path=tmp_path / "calendar.sqlite3",
                    wechat_connected=False, calendar_linked=False, ble_status="", wechat_status="",
                    wechat_qr_content="", logging_in=False, wechat_verify_needed=False, calendar_shortcut="")

    def request(command, value=None):
        if command == "save":
            calendar.events.put(("calendar_saved", calendar.settings.theme))

    calendar.request.side_effect = request
    app = App(calendar=calendar, directory=tmp_path, offline=True)
    app.background_ai = Mock()
    app.show_settings("api")
    try:
        yield app
    finally:
        app.quit()


def save(app):
    app.save_settings()
    app.process_events()
    assert app.settings_status.get().startswith("设置已保存"), app.settings_status.get()


def test_change_only_url_without_retyping_or_listing(desktop, monkeypatch):
    from deskbuddy.api_profiles import route_model
    from pc.core import Repository
    ask = Mock(return_value=True)
    monkeypatch.setattr("pc.model_settings.confirm_server", ask)
    editor = desktop.settings_ui.models
    desktop.settings["model_base"].set("https://new.example.test/v1/models/")
    assert not desktop.settings["model_key"].get()
    save(desktop)
    ask.assert_called_once()
    desktop.settings_ui.close()
    desktop.show_settings("api")
    assert desktop.settings["model_base"].get() == "https://new.example.test/v1"
    assert desktop.settings["model_id"].get() == "text"
    editor = desktop.settings_ui.models
    desktop.settings["model_profile"].set("图片")
    editor.switch()
    desktop.settings["model_base"].set("https://new-image.example.test/v1")
    editor.refresh()
    client, config = editor.selected_client_config()
    assert client.key(config) == "encrypted-test-only"
    save(desktop)
    assert ask.call_count == 2
    assert "需重新验证" in desktop.settings_status.get()
    repo = Repository(desktop.repository.directory)
    config = repo.snapshot()["config"]
    assert desktop.ai.key(route_model(config, "calendar")) == "text-test-only"
    assert desktop.ai.key(route_model(config, "screenshot")) == "encrypted-test-only"
    assert "test-only" not in repo.path.read_text("utf8")


def test_verify_screenshot_uses_its_own_model_and_key(desktop, monkeypatch):
    editor = desktop.settings_ui.models
    editor.model_ids = ("text",)
    calls = []

    def verify(client, config):
        calls.append((config["llm_model"], client.key(config)))
        return {"vision": True, "text": True}

    monkeypatch.setattr("pc.ai.AiClient.verify", verify)
    desktop.verify_button.invoke()
    result = desktop.background_ai.call_args.args[1]()
    assert calls == [("vision", "encrypted-test-only")]
    assert result["model"] == "vision"
    editor.verification_result("api_verified", (editor.verification, result))
    assert "vision" in editor.status.cget("text")


def test_cancel_and_late_replies(desktop, monkeypatch):
    monkeypatch.setattr("pc.model_settings.confirm_server", lambda *a, **kw: False)
    editor = desktop.settings_ui.models
    previous = editor.request
    editor.verify(False)
    check = editor.verification
    desktop.settings["model_base"].set("https://other.example.test/v1")
    desktop.background_ai.reset_mock()
    editor.refresh()
    desktop.background_ai.assert_not_called()
    editor.result("shared_models", (previous, ("obsolete",)))
    editor.verification_result("api_verified", (check, {"text": True}))
    assert "取消" in editor.status.cget("text")
    assert not editor.model_ids
    desktop.save_settings()
    assert "取消" in desktop.settings_status.get()
    assert not desktop.pending_settings
    desktop.settings["model_key"].set("replacement-test-only")
    editor.refresh()
    editor.result("shared_models", (editor.request, ("new",)))
    desktop.save_settings()
    assert "新接口没有原模型" in desktop.settings_status.get()
    editor.model.current(0)
    save(desktop)
    assert not desktop.settings["model_key"].get()
    client, config = editor.selected_client_config()
    assert client.key(config) == "replacement-test-only"
    assert "test-only" not in desktop.repository.path.read_text("utf8")


def test_retired_key_never_falls_back_to_environment_or_other_keys(tmp_path, monkeypatch):
    from deskbuddy.api_profiles import api_profile, migrate_api_profiles, route_model, NEEDS_KEY
    from pc.ai import AiClient
    from pc.core import Repository
    from pc.secrets import ApiKeyStore
    from calendar_pet.core import Settings
    from calendar_pet.llm import Ollama

    for name in ("MYLLM_API_KEY", "MY_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.setenv(name, "ignore-test-only")
    repo = Repository(tmp_path)
    fresh = repo.snapshot()["config"]
    assert fresh["llm_base_url"] == fresh["llm_model"] == ""
    assert Settings().shared_api_url == Settings().myllm_model == ""
    keys = ApiKeyStore(tmp_path)
    keys.save("unrelated-test-only")
    client = AiClient(keys, tmp_path)
    client.opener = Mock(side_effect=AssertionError("unexpected network request"))
    base = "https://old.example.test/v1"
    config = {"model_apis": {"default": api_profile("文字", base, "text", "myllm-env")}}
    # Simulate an older installation without passing through new validation.
    repo.data["config"].update(config)
    repo._save()
    migrate_api_profiles(repo)
    saved = Repository(tmp_path).snapshot()["config"]
    routed = route_model(saved, "calendar")
    assert routed["llm_key_ref"] == NEEDS_KEY
    assert client.key(dict(routed, llm_key_ref="")) == ""
    with pytest.raises(ValueError, match="密钥"):
        client.models(routed)
    with pytest.raises(ValueError, match="密钥"):
        client.complete(routed, "test", "test")
    with pytest.raises(ValueError, match="密钥"):
        Ollama(Settings(provider="myllm", shared_api_url=base, shared_api_key_ref=NEEDS_KEY)).headers()
    assert "test-only" not in repo.path.read_text("utf8")


def test_first_key_for_retired_profile_is_saved_locally(desktop):
    from deskbuddy.api_profiles import NEEDS_KEY, route_model
    from pc.core import Repository
    desktop.settings_ui.close()
    repo = desktop.repository
    apis = repo.snapshot()["config"]["model_apis"]
    for entry in apis.values():
        entry["key_ref"] = NEEDS_KEY
    repo.configure(model_apis=apis)
    desktop.show_settings("api")
    editor = desktop.settings_ui.models
    assert "尚未保存密钥" in editor.key_status.cget("text")
    assert not desktop.settings["model_key"].get()
    desktop.settings["model_key"].set("manually-entered-test-only")
    save(desktop)
    desktop.settings_ui.close()
    desktop.show_settings("api")
    assert "本机保存" in desktop.settings_ui.models.key_status.cget("text")
    assert not desktop.settings["model_key"].get()
    config = Repository(repo.directory).snapshot()["config"]
    assert desktop.ai.key(route_model(config, "calendar")) == "manually-entered-test-only"
    with pytest.raises(ValueError, match="密钥"):
        desktop.ai.key(route_model(config, "screenshot"))
    assert "test-only" not in repo.path.read_text("utf8")


def test_tabs_preserve_edits_and_show_resolved_model(desktop):
    window = desktop.settings_window
    editor = desktop.settings_ui.models
    window.geometry("820x550")
    desktop.root.update_idletasks()
    for name in ("model_name", "model_base", "model_key", "model_id"):
        widget = desktop.settings_ui.fields[name]
        assert widget.winfo_rootx() == editor.model.winfo_rootx()
        assert widget.winfo_width() > 120
    desktop.settings["model_name"].set("改名后的文本接口")
    editor.tabs["routes"].invoke()
    desktop.root.update_idletasks()
    assert not editor.model.winfo_ismapped()
    assert editor.route_models["calendar"].cget("text") == "text"
    assert editor.route_models["screenshot"].cget("text") == "vision"
    route = editor.route_selectors["calendar"]
    route.set("图片")
    if hasattr(window, "control"):
        import ctypes
        from ctypes import wintypes
        user = ctypes.WinDLL("user32")
        user.GetParent.restype = wintypes.HWND
        handle = window.control.control("model_route_calendar")
        user.SendMessageW(user.GetParent(handle), 0x111, (1 << 16) | user.GetDlgCtrlID(handle), handle)
        desktop.process_events()
    else:
        route.event_generate("<<ComboboxSelected>>")
    desktop.root.update()
    assert editor.route_models["calendar"].cget("text") == "vision"
    editor.tabs["profiles"].invoke()
    desktop.root.update_idletasks()
    assert editor.model.winfo_ismapped()
    assert editor.selector.get() == "改名后的文本接口"
    save(desktop)
    assert desktop.repository.snapshot()["config"]["model_routes"]["calendar"] == "img"
