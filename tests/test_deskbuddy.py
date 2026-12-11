import json
import queue
import sqlite3
from contextlib import closing
from unittest.mock import Mock

from calendar_pet.credentials import crypt
from calendar_pet.wechat import WechatQueue
from deskbuddy.migrate import activate_model_defaults, import_calendar
from deskbuddy.models import MYLLM_MODEL, MYLLM_URL
from pc.core import Repository
from pc.secrets import ApiKeyStore
from pc.wechat import WechatNotes


def test_existing_calendar_and_touch_settings_migrate_once(tmp_path, monkeypatch):
    from deskbuddy import migrate
    default_url, default_model = "https://model.example.test/v1", "vision-model"
    monkeypatch.setattr(migrate, "MYLLM_URL", default_url)
    monkeypatch.setattr(migrate, "MYLLM_MODEL", default_model)
    source, touch, target = [tmp_path / name for name in ("calendar", "touch", "new")]
    source.mkdir()
    touch.mkdir()
    (source / "settings.json").write_text(json.dumps({
        "provider": "unsloth", "unsloth_model": "previous-model", "wechat_enabled": True,
    }), encoding="utf-8")
    login = {"bot_token": "test-only", "ilink_bot_id": "bot", "ilink_user_id": "owner"}
    (source / "wechat.credential").write_bytes(crypt(json.dumps(login).encode("utf-8")))
    with closing(sqlite3.connect(source / "calendar.sqlite3")) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE sample(value TEXT)")
        db.execute("INSERT INTO sample VALUES ('synthetic event')")
        db.commit()
        import_calendar(source, target, touch)
    (source / "settings.json").write_text("{}", encoding="utf-8")
    import_calendar(source, target, touch)
    with closing(sqlite3.connect(target / "calendar.sqlite3")) as db:
        assert db.execute("SELECT value FROM sample").fetchone() == ("synthetic event",)
    assert json.loads(crypt((target / "wechat.credential").read_bytes(), decrypt=True)) == login
    settings = json.loads((target / "settings.json").read_text("utf-8"))
    assert settings["provider"] == "myllm"
    assert settings["unsloth_model"] == "previous-model"

    repo = Repository(touch)
    repo.configure(llm_base_url="https://example.com/v1", llm_model="old", screenshot_enabled=True)
    repo.enqueue_note("existing note")
    activate_model_defaults(repo)
    config = repo.snapshot()["config"]
    assert (config["llm_base_url"], config["llm_model"]) == (default_url, default_model)
    assert not config["screenshot_enabled"]
    assert config["deskbuddy_previous_model"]["llm_model"] == "old"
    assert repo.next_operation()["text"] == "existing note"
    repo.configure(llm_model="user-choice")
    activate_model_defaults(Repository(touch))
    assert Repository(touch).snapshot()["config"]["llm_model"] == "user-choice"


def test_existing_touch_login_powers_the_single_calendar_poller_and_relay(tmp_path):
    touch = tmp_path / "touch"
    touch.mkdir()
    ApiKeyStore(touch, "wechat-session.dpapi").save(json.dumps({
        "bot_token": "test-only", "owner": "owner", "bot_id": "bot",
        "cursor": "saved-cursor", "enabled": True,
    }))
    target = tmp_path / "new-calendar"
    import_calendar(tmp_path / "missing", target, touch)
    login = json.loads(crypt((target / "wechat.credential").read_bytes(), decrypt=True))
    inbox = WechatQueue(target / "calendar.sqlite3")
    assert inbox.cursor("bot") == "saved-cursor"
    inbox.activate(login)
    inbox.accept(login, {"msgs": [{
        "message_id": 123, "from_user_id": "owner", "message_type": 1, "message_state": 2,
        "item_list": [{"type": 1, "text_item": {"text": "便签：合成测试"}}],
    }]})
    repository = Repository(touch)
    client = Mock()
    relay = WechatNotes(repository, queue.Queue(), Mock(), client=client, calendar_db=inbox.path)
    relay.shared_step(dict(relay.state), relay.generation)
    relay.shared_step(dict(relay.state), relay.generation)
    client.updates.assert_not_called()
    assert "bot_token" not in relay.state
    assert repository.next_operation()["text"] == "合成测试"
    assert len(repository.snapshot()["outbox"]) == 1


def test_calendar_uses_shared_endpoint_and_its_own_credential_scope(tmp_path, monkeypatch):
    from calendar_pet import llm
    from calendar_pet.core import Settings
    from deskbuddy import models

    monkeypatch.setattr(llm, "DATA", tmp_path / "calendar")
    hosted_base = "https://model.example.test/v1"
    monkeypatch.setattr(models, "MYLLM_URL", hosted_base)
    monkeypatch.setenv("MYLLM_API_KEY", "test-myllm-key")
    ApiKeyStore(tmp_path).save("test-shared-key")
    hosted = llm.Ollama(Settings(provider="myllm", shared_api_url=hosted_base, myllm_model="vision-model"))
    custom = llm.Ollama(Settings(provider="myllm", myllm_model="chosen-model",
                                 shared_api_url="https://example.test/v1/chat/completions"))
    assert hosted.openai_base() == hosted_base
    assert hosted.headers() == {"Authorization": "Bearer test-myllm-key"}
    assert custom.openai_base() == "https://example.test/v1"
    assert custom.headers() == {"Authorization": "Bearer test-shared-key"}
