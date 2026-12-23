"""Cross-engine calendar and WeChat persistence, using disposable databases."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import asdict
from datetime import datetime
import json
import sqlite3
from threading import Barrier
from unittest.mock import patch

import pytest

from calendar_pet import core
from calendar_pet.wechat import WechatQueue
from deskbuddy import database
from deskbuddy.backend import native
from pc.wechat_shared import CalendarInbox


@pytest.fixture
def path(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "DATA", tmp_path)
    return tmp_path / "日程 #1.sqlite3"


def create(title="讨论会📅"):
    return {"kind": "create", "event": {"title": title, "start": "2029-01-05T14:00:00+08:00"}}


def test_cross_engine_replay_undo_and_device_ack(path):
    with patch.object(database, "native", None):
        legacy = core.Store(path)
        with closing(legacy.db):
            original, duplicates = legacy.apply([create(), create()], receipt="wx/1")
            assert duplicates == 1
    store = core.Store(path)
    with closing(store.db):
        assert store.db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        assert store.apply([], receipt="wx/1") == (original, 1)
        assert store.delete_from_device("device/1", original[0].id) == original[0]
        assert not store.all()
        assert store.undo()
        assert store.delete_from_device("device/1", original[0].id) is None
        assert store.all() == original
        assert store.apply([create("第二项")], receipt="wx/2")[1] == 0
    with patch.object(database, "native", None):
        legacy = core.Store(path)
        with closing(legacy.db):
            assert legacy.receipt("wx/2")[0][0].title == "第二项"
            assert legacy.undo()
            assert legacy.all() == original
            assert legacy.undo()
            assert not legacy.undo()


def test_receipt_failure_rolls_back_history_and_events(path):
    store = core.Store(path)
    with closing(store.db) as db:
        original = store.apply([create()])[0]
        db.executescript("""
            CREATE TRIGGER fail_receipt BEFORE INSERT ON command_receipts
            BEGIN SELECT RAISE(ABORT,'synthetic receipt failure'); END;
        """)
        with pytest.raises(sqlite3.IntegrityError, match="synthetic"):
            store.apply([create("失败")], receipt="wx/fail")
        assert store.receipt("wx/fail") is None
        assert store.all() == original
        assert db.execute("SELECT count(*) FROM history").fetchone() == (1,)
        with pytest.raises(core.Clarification):
            store.apply([create("合法"), create("")])
        assert store.all() == original
        assert store.undo() and not store.all()


def test_concurrent_commands_and_reminder_claims(path):
    core.Store(path).db.close()
    barrier = Barrier(2)

    def write(n):
        store = core.Store(path)
        with closing(store.db):
            barrier.wait(timeout=10)
            result = store.apply([create()], receipt="same-id")
            store.apply([create(f"并行 {n}")])
            barrier.wait(timeout=10)
            due = store.due_reminders(datetime(2029, 1, 5, 13, 55, tzinfo=core.TZ))
            return result, [event.id for event in due]

    with ThreadPoolExecutor(max_workers=2) as pool:
        one, two = pool.map(write, [1, 2])
    assert one[0] == two[0]
    assert len(set(one[1] + two[1])) == len(one[1] + two[1]) == 3
    store = core.Store(path)
    with closing(store.db):
        assert {e.title for e in store.all()} == {"讨论会📅", "并行 1", "并行 2"}
        assert store.db.execute("SELECT count(*) FROM history").fetchone() == (3,)


def test_stale_edit_is_rejected_and_unchanged_rows_survive(path):
    first, second = core.Store(path), core.Store(path)
    with closing(first.db), closing(second.db):
        target, other = first.apply([create("一"), create("二")])[0]
        if hasattr(native, "Database"):
            first.db.executescript("""
                CREATE TRIGGER no_delete BEFORE DELETE ON events
                BEGIN SELECT RAISE(ABORT, 'unnecessary delete'); END;
                CREATE TRIGGER no_update BEFORE UPDATE ON events
                WHEN OLD.id = (SELECT id FROM events ORDER BY rowid DESC LIMIT 1)
                BEGIN SELECT RAISE(ABORT, 'unnecessary update'); END;
            """)
        action = {"kind": "update", "event_id": target.id, "_expected_event": asdict(target)}
        second.apply([{**action, "event": {"title": "修改"}}])
        with pytest.raises(core.Clarification, match="已变化"):
            first.apply([{**action, "event": {"title": "过期"}}])
        assert first.all()[0].title == "修改"
        assert first.all()[1] == other


def test_in_memory_and_connection_reminders(path):
    store = core.Store(":memory:")
    with closing(store.db):
        action = create()
        action["event"]["all_day"] = True
        events = store.apply([action])[0]
        instant = datetime(2029, 1, 5, 9, tzinfo=core.TZ)
        assert store.connection_day_reminders(instant) == events
        assert store.connection_day_reminders(instant) == []
    assert not path.exists()


def test_wal_import_preserves_blobs_and_missing_inbox_never_creates(path):
    target = path.with_name("备份.sqlite3")
    with closing(sqlite3.connect(path)) as old:
        old.execute("PRAGMA journal_mode=WAL")
        old.execute("PRAGMA wal_autocheckpoint=0")
        old.execute("CREATE TABLE test_data(data BLOB, note TEXT)")
        old.execute("INSERT INTO test_data VALUES(?,?)", (b"\x00\xff", "剪贴板🌿"))
        old.commit()
        database.backup(path, target)
    with closing(database.connect(target, create=False)) as db:
        assert db.execute("SELECT * FROM test_data").fetchall() == [(b"\x00\xff", "剪贴板🌿")]
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    inbox = CalendarInbox(target)
    target.unlink()
    with pytest.raises(sqlite3.OperationalError):
        inbox.inspect()
    assert not target.exists()


def test_wechat_cursor_and_job_rollback_together(path):
    queue = WechatQueue(path)
    login = {"ilink_bot_id": "bot", "ilink_user_id": "me"}
    result = {"get_updates_buf": "next", "msgs": [
        {"from_user_id": "me", "message_id": 1, "message_type": 1}]}

    def fail(db, *_):
        db.execute("INSERT INTO wechat_jobs(key,account,payload) VALUES (?,?,?)",
                   ("test", "bot", b"\x00\xff"))
        raise ValueError("interrupted")

    with patch("calendar_pet.wechat.accept_routed", fail), pytest.raises(ValueError, match="interrupted"):
        queue.accept(login, result)
    assert queue.cursor("bot") == ""
    with queue.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM wechat_jobs").fetchone() == (0,)


@pytest.mark.skipif(not hasattr(native, "Database"), reason="native storage")
def test_native_data_path_never_opens_python_sqlite(path, monkeypatch):
    monkeypatch.setattr(sqlite3, "connect", lambda *_a, **_kw: pytest.fail("unexpected sqlite3.connect"))
    store = core.Store(path)
    with closing(store.db):
        store.apply([create()])
        assert len(store.all()) == 1
        queue = WechatQueue(path)
        queue.activate({"ilink_bot_id": "bot", "ilink_user_id": "owner"})
        assert CalendarInbox(path).inspect()["router/owner"] == "owner"
        database.backup(path, path.with_name("clone.sqlite3"))


@pytest.mark.skipif(not hasattr(native, "Database"), reason="native storage")
def test_bad_history_cannot_erase_events(path):
    store = core.Store(path)
    with closing(store.db) as db:
        original = store.apply([create()])[0]
        with db:
            db.execute("UPDATE history SET before_json=?", (json.dumps([{"id": "broken"}]),))
        with pytest.raises(ValueError, match="历史"):
            store.undo()
        assert store.all() == original
        assert db.execute("SELECT COUNT(*) FROM history").fetchone() == (1,)


def test_reply_only_finishes_once_for_its_account(path):
    queue = WechatQueue(path)
    with queue.connect() as db:
        db.execute("INSERT INTO wechat_jobs(key,account,route) VALUES (?,?,?)", ("k", "bot", "calendar"))
    queue.finish("k", "wrong", "other", {"text": "wrong"})
    assert queue.session("other") == {}
    queue.finish("k", "ok", "bot", {"text": "保存"})
    queue.finish("k", "late", "bot", {"text": "过时"})
    assert queue.session("bot") == {"text": "保存"}


def test_connection_thread_boundary_and_close(path):
    db = database.connect(path)
    with closing(db):
        with ThreadPoolExecutor(max_workers=1) as pool:
            with pytest.raises(sqlite3.ProgrammingError):
                pool.submit(db.execute, "SELECT 1").result(timeout=5)
        assert db.execute("SELECT 1").fetchone() == (1,)
    with pytest.raises(sqlite3.ProgrammingError):
        db.execute("SELECT 1")
