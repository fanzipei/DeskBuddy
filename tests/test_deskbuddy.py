import pytest
import asyncio
import json
import queue
import sqlite3
import struct
from contextlib import closing
from unittest.mock import AsyncMock, MagicMock, Mock
from types import SimpleNamespace

from calendar_pet.credentials import crypt
from calendar_pet.wechat import WechatQueue
from deskbuddy.migrate import import_calendar
from pc.core import Repository
from pc.secrets import ApiKeyStore
from pc.wechat import WechatNotes


def test_calendar_waits_for_current_header_before_sending_payload(monkeypatch):
    from calendar_pet import ble

    monkeypatch.setattr(ble.asyncio, "sleep", AsyncMock())
    client = AsyncMock()
    stale = struct.pack("<BII", 4, 41, 123)
    client.read_gatt_char.side_effect = [
        stale, stale, stale, struct.pack("<BII", 1, 42, 0), struct.pack("<BII", 2, 42, 456)]
    worker = ble.BleWorker(SimpleNamespace())
    stream = iter([b"header", b"data", b"end"])
    assert asyncio.run(worker.send_transfer(client, ble.WRITE, stream, 42, 456, 1))
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        b"header", b"header", b"data", b"end"]

    client.read_gatt_char.side_effect = [struct.pack("<BII", 131, 43, 0)] * 3
    client.write_gatt_char.reset_mock()
    assert not asyncio.run(worker.send_transfer(client, ble.WRITE, iter([b"header", b"data"]), 43, 456, 1))
    assert all(call.args[1] == b"header" for call in client.write_gatt_char.await_args_list)


def test_panel_order_survives_restart_edit_and_pending_delete(tmp_path):
    repo = Repository(tmp_path)
    repo.apply_state({"notes": [{"id": "a", "text": "first"}, {"id": "b", "text": "second"}]})
    pending = repo.enqueue_note("draft")
    repo.reorder_notes(["b", pending["id"], "a"])
    repo = Repository(tmp_path)
    repo.enqueue_edit("b", "updated")
    assert [row["text"] for row in repo.panel_notes(repo.snapshot())] == ["updated", "draft", "first"]
    repo.delete_note(pending["id"])
    repo.delete_note(repo.panel_notes(repo.snapshot())[0]["id"])
    saved = Repository(tmp_path).snapshot()
    assert [row["id"] for row in repo.panel_notes(saved)] == ["a"]
    assert all(op["op"] == "delete" for op in saved["outbox"])
    assert "b" in [op["id"] for op in saved["outbox"]]


def test_panel_edit_retries_after_disconnect_and_preserves_pin(tmp_path):
    from pc.bridge import Bridge

    repo = Repository(tmp_path)
    original = dict(id="old", text="old text", created=123, pinned=True)
    repo.apply_state({"notes": [original]})
    repo.enqueue_edit("old", "first line\n" + "x" * 200)
    edit = repo.next_operation()
    assert [n["text"] for n in repo.panel_notes(repo.snapshot())] == [edit["text"]]
    device = {"old": original}

    async def request(packet):
        identifier = packet["id"]
        if packet["op"] == "delete":
            del device[identifier]
        elif packet["op"] == "add":
            assert not device
            device[identifier] = dict(id=identifier, text=packet["text"], created=packet["created"], pinned=False)
        elif packet["op"] == "pin":
            device[identifier]["pinned"] = packet["pinned"]
        return {"ok": True}

    protocol = SimpleNamespace(request=request)
    for phase in ("initial", "after_delete", "after_add"):
        repo = Repository(tmp_path)
        bridge = Bridge(repo, queue.Queue())
        if phase == "after_delete":
            device.clear()
        repo.apply_state({"notes": list(device.values())})
        assert asyncio.run(bridge.sync_edit(protocol, repo.next_operation(), 1))["ok"]
        assert list(device.values()) == [dict(id=edit["id"], text=edit["text"], created=123, pinned=True)]
    repo.apply_state({"notes": list(device.values())})
    repo.acknowledge(edit["qid"])
    assert repo.panel_notes(repo.snapshot()) == list(device.values())


def test_existing_calendar_and_touch_settings_migrate_once(tmp_path, monkeypatch):
    from deskbuddy.api_profiles import migrate_api_profiles
    monkeypatch.setenv("MYLLM_BASE_URL", "https://ignored.example.test/v1")
    monkeypatch.setenv("MYLLM_MODEL", "ignored-model")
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
    migrate_api_profiles(repo)
    config = repo.snapshot()["config"]
    assert (config["llm_base_url"], config["llm_model"]) == ("https://example.com/v1", "old")
    assert config["screenshot_enabled"]
    assert config["model_apis"]["default"]["key_ref"] == ""
    assert repo.next_operation()["text"] == "existing note"
    repo.configure(llm_model="user-choice")
    migrate_api_profiles(Repository(touch))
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
    relay = WechatNotes(repository, queue.Queue(), Mock(), calendar_db=inbox.path)
    relay.set_calendar_enabled(True)
    relay.shared_step()
    relay.shared_step()
    assert not hasattr(relay, "client")
    assert "bot_token" not in relay.state
    assert repository.next_operation()["text"] == "合成测试"
    assert len(repository.snapshot()["outbox"]) == 1


def test_calendar_uses_shared_endpoint_and_its_own_credential_scope(tmp_path, monkeypatch):
    from calendar_pet import llm
    from calendar_pet.core import Settings

    monkeypatch.setattr(llm, "DATA", tmp_path / "calendar")
    hosted_base = "https://model.example.test/v1"
    monkeypatch.setenv("MYLLM_API_KEY", "test-myllm-key")
    ApiKeyStore(tmp_path).save("test-shared-key")
    hosted = llm.Ollama(Settings(provider="myllm", shared_api_url=hosted_base, myllm_model="vision-model", shared_api_key_ref=""))
    custom = llm.Ollama(Settings(provider="myllm", myllm_model="chosen-model",
                                 shared_api_url="https://example.test/v1/chat/completions"))
    assert hosted.openai_base() == hosted_base
    assert hosted.headers() == {}
    assert custom.openai_base() == "https://example.test/v1"
    assert custom.headers() == {"Authorization": "Bearer test-shared-key"}


def test_shared_model_picker_reads_openai_model_ids(tmp_path, monkeypatch):
    from pc import ai

    opener = MagicMock()
    response = opener.open.return_value.__enter__.return_value
    response.read.return_value = json.dumps({"data": [
        {"id": "vision-model"}, {"id": "text-model"}, {"id": "vision-model"}, {"id": ""},
    ]}).encode()
    monkeypatch.setattr(ai, "getproxies", lambda: {"https": "http://proxy.example.test"})
    monkeypatch.setattr(ai, "build_opener", lambda policy: opener)
    client = ai.AiClient(SimpleNamespace(load=lambda: "test-api-key"), tmp_path)
    config = {"llm_base_url": "https://example.test/v1/chat/completions/"}
    assert client.models(config) == ("vision-model", "text-model")
    request = opener.open.call_args.args[0]
    assert request.full_url == "https://example.test/v1/models"
    assert request.get_method() == "GET"
    assert request.get_header("User-agent").startswith("DeskBuddy/")
    assert request.get_header("Authorization") == "Bearer test-api-key"


def test_api_capabilities_stay_available_after_verifying_another_model(tmp_path, monkeypatch):
    from pc import ai

    client = ai.AiClient(SimpleNamespace(load=lambda: "test-api-key"), tmp_path)
    first = {"llm_base_url": "https://first.example.test/v1", "llm_model": "first"}
    second = {"llm_base_url": "https://second.example.test/v1", "llm_model": "second"}
    font = ai.ImageFont.load_default()
    monkeypatch.setattr(ai.ImageFont, "truetype", lambda *_: font)
    monkeypatch.setattr(ai.secrets, "randbelow", lambda _: 0)
    monkeypatch.setattr(client, "complete",
                        lambda config, system, content: "READY" if isinstance(content, str) else "100000")
    client.path.write_text(json.dumps({"signature": client.signature(first), "vision": True}),
                           encoding="utf-8")
    assert client.verified(first)
    client.verify(second)
    assert client.verified(first)
    client.verify(first)
    assert client.verified(first) and client.verified(second)


def test_named_model_migration_preserves_purpose_routes_and_separates_keys(tmp_path):
    from deskbuddy.api_profiles import migrate_api_profiles, profile_api_key, route_model
    from pc.news_model_config import stage_config

    repo = Repository(tmp_path)
    repo.configure(llm_base_url="https://shared.example.test/v1", llm_model="common",
                   news_model_provider="configured", news_translation_provider="ollama",
                   news_ollama_model="translation-model", news_brief_provider="local_openai",
                   news_local_model="brief-model", news_local_url="http://localhost:8001/v1")
    shared_store = ApiKeyStore(tmp_path)
    shared_store.save("test-shared-key")
    ApiKeyStore(tmp_path, "news-local-api-key.dpapi").save("test-brief-key")
    migrate_api_profiles(repo)
    config = repo.snapshot()["config"]
    recommendation = stage_config(config, "recommendation")
    translation = stage_config(config, "translation")
    brief = stage_config(config, "brief")
    assert recommendation["llm_model"] == "common"
    assert translation["llm_base_url"] == "http://127.0.0.1:11434/v1"
    assert translation["llm_model"] == "translation-model"
    assert profile_api_key(translation, tmp_path, shared_store) == ""
    assert profile_api_key(brief, tmp_path, shared_store) == "test-brief-key"
    assert profile_api_key(route_model(config, "screenshot"), tmp_path, shared_store) == "test-shared-key"
    assert all(stage["news_model_provider"] == "configured" for stage in (recommendation, translation, brief))
    assert "test-brief-key" not in (tmp_path / "state.json").read_text(encoding="utf-8")
    migrate_api_profiles(repo)
    assert repo.snapshot()["config"] == config


def test_note_ack_failure_and_replay(tmp_path):
    from pc.core import Repository
    from unittest.mock import patch
    repo = Repository(tmp_path)
    note = repo.enqueue_note("first")
    repo.enqueue_edit(note["id"], "second")
    for expected in ("first", "second"):
        before = repo.snapshot()
        qid = repo.next_operation()["qid"]
        with patch.object(repo, "_save", side_effect=OSError("disk full")), pytest.raises(OSError):
            repo.acknowledge(qid)
        assert repo.snapshot() == before == Repository(tmp_path).snapshot()
        repo.acknowledge(qid)
        repo.acknowledge(qid)
        assert repo.last_sent_note()["text"] == expected
    repo.enqueue_mutation("delete", repo.last_sent_note()["id"])
    repo.acknowledge(repo.next_operation()["qid"])
    assert Repository(tmp_path).last_sent_note() is None
