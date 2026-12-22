"""Exercise the installed Rust extension against the source-only implementation."""
from unittest.mock import patch

import pytest
from PIL import Image

from deskbuddy.backend import native
from calendar_pet import ble, device_data, display
from pc import protocol

pytestmark = pytest.mark.skipif(native is None, reason="Build tools/build-native.ps1 first")


@pytest.mark.parametrize("rotation", range(4))
def test_calendar_wire(rotation):
    size = (400, 300) if rotation % 2 else (300, 400)
    image = Image.frombytes("L", size, bytes(range(250)) * 480)
    pixels = display.pack_frame(image)
    with patch.object(display, "native", None):
        assert pixels == display.pack_frame(image)
    for chunk in (13, 173):
        args = (pixels, 0xffffffff, 1800000000, True, chunk, rotation, "dark")
        actual = list(ble.packets(*args))
        with patch.object(ble, "native", None):
            assert actual == list(ble.packets(*args))


def test_calendar_snapshot_offsets():
    raw = bytes(range(256)) * 512
    actual = list(device_data.snapshot_packets(raw, 42))
    with patch.object(device_data, "native", None):
        assert actual == list(device_data.snapshot_packets(raw, 42))
    with pytest.raises(ValueError):
        list(device_data.snapshot_packets(raw + b"x", 42))


def test_touch_wire():
    data = ('{"text":"日程😀"}\n\n{"id":9007199254740991}\n' * 10).encode()
    for mtu in (23, 64, 185, 512):
        chunks = protocol.request_chunks(data, mtu)
        with patch.object(protocol, "native", None):
            assert chunks == protocol.request_chunks(data, mtu)
        rust = protocol.FrameDecoder()
        reference = protocol._PythonFrameDecoder()
        for chunk in chunks:
            assert rust.feed(bytearray(chunk)) == reference.feed(chunk)
            assert rust.buffer == reference.buffer
    with pytest.raises(ValueError):
        protocol.request_chunks(bytes(16385), 23)
    decoder = protocol.FrameDecoder(20)
    with pytest.raises(ValueError):
        decoder.feed(b'[]\n{"ok":true}\n')
    assert decoder.feed(b"") == [{"ok": True}]


def test_schedule_phases():
    from pc import news_schedule as s
    for interval in (30, 601, 900):
        a, b = s.NewsSchedule(1, interval), s._PythonNewsSchedule(1, interval)
        c, d = s.CollectionSchedule(1, interval), s._PythonCollectionSchedule(1, interval)
        for now in (1, 31, 300, 601, 1900, 90000, 90500):
            assert a.due(now) == b.due(now)
            assert a.delay(now) == b.delay(now)
            for obj in (a, b):
                if obj.due(now):
                    obj.started(obj.due(now), now)
                obj.defer("gdelt", now, 1200)
            assert a.next_due == b.next_due
            c.started(now)
            d.started(now)
            assert c.delay(now) == d.delay(now)


def test_headline_index():
    from random import Random
    from pc.news_exploration import STOP, same_event
    from pc import news_context
    rng = Random(42)
    words = "The AFTER 能源 卫星 电池 测试 天文 大模型 Robot GPU run42 power OPEN 投资 新 闻 😀".split()
    index = native.HeadlineIndex(STOP)
    kept = []
    for _ in range(220):
        title = " ".join(rng.choices(words, k=rng.randrange(2, 14)))
        item = dict(url=str(rng.randrange(160)), title=title)
        accepted = not any(same_event(item, old) for old in kept)
        assert index.insert(item["url"], title) == accepted
        if accepted:
            kept.append(item)
        with patch.object(news_context, "native", None):
            assert native.estimate_tokens(title) == news_context.tokens(title)


@pytest.mark.parametrize("rule", ["daily", "weekly", "monthly"])
@pytest.mark.parametrize("start", ["2024-01-31", "2024-02-29", "2099-12-30"])
def test_occurrences(rule, start):
    from datetime import date, timedelta
    from calendar_pet import core
    origin = date.fromisoformat(start)
    event = core.Event("id", "test", start + "T23:30:00+08:00",
                       f"{origin + timedelta(days=1)}T01:15:00+08:00",
                       recurrence=rule, repeat_until=str(origin + timedelta(days=450)))
    for offset in (-10, 1, 365, 451):
        args = event, origin + timedelta(days=offset), origin + timedelta(days=500)
        actual = core.occurrences(*args)
        with patch.object(core, "native", None):
            assert actual == core.occurrences(*args)


def test_news_mix():
    from random import Random
    from pc import news_exploration as news
    rng = Random(123)
    for limit in range(40):
        stories = [dict(id=rng.randrange(60), recommendation_topic=str(rng.randrange(4)),
                        publisher=str(rng.randrange(3))) for _ in range(80)]
        reserved = rng.sample(range(70), 12)
        actual = news.ExplorationPlanner.mix(stories, reserved, limit)
        with patch.object(news, "native", None):
            assert actual == news.ExplorationPlanner.mix(stories, reserved, limit)


def test_snapshot_replace(tmp_path):
    from pc import core
    repo = core.Repository(tmp_path / "便签😀")
    repo.enqueue_note("中文\n📅", receipt="a")
    original = repo.path.read_bytes()
    with patch.object(core, "native", None):
        repo._save()
    assert repo.path.read_bytes() == original
    repo.enqueue_note("next")
    assert core.Repository(repo.directory).snapshot() == repo.snapshot()
    blocked = tmp_path / "blocked"
    blocked.mkdir()
    with pytest.raises(OSError):
        native.save_snapshot(blocked, b"oops")
    assert blocked.is_dir()
    assert not list(tmp_path.rglob("*.tmp"))


def test_note_projection_and_retirement(tmp_path):
    from pc import core
    from random import Random
    repo = core.Repository(tmp_path)
    rng = Random(71)
    for _ in range(150):
        notes = [dict(id=str(i), created=i % 3) for i in range(10)]
        ops = [dict(op=rng.choice(["edit", "delete", "add", "pin"]), id=str(rng.randrange(20)),
                    original_id=str(rng.randrange(20)), created=rng.randrange(5)) for _ in range(24)]
        repo.data.update(notes=notes, outbox=ops, panel_note_order=["1", "3", "9", "18"])
        rows = repo.panel_notes(repo.data)
        with patch.object(core, "native", None):
            assert rows == repo.panel_notes(repo.data)
    repo.data.update(notes=[], outbox=[], panel_note_order=[])
    first = repo.enqueue_note("一")
    repo.enqueue_edit(first["id"], "二")
    repo.enqueue_edit(repo.panel_notes(repo.data)[0]["id"], "三")
    versions = [op["id"] for op in repo.data["outbox"]]
    repo.delete_note(versions[-1])
    assert [(op["op"], op["id"]) for op in repo.data["outbox"]] == [
        ("delete", key) for key in reversed(versions)]
    assert not repo.panel_notes(core.Repository(tmp_path).snapshot())


def test_article_unicode():
    from pc import core, summarizer
    from random import Random
    rng = Random(57)
    for n in [25, 26, 256, 257, 512, 11999, 12000, 30000]:
        text = "".join(rng.choices("文字😀ab。. \n\r\x1f\u2028", k=n))
        parser = summarizer.ArticleParser()
        parser.parts = ["😀" * n, "\r\n", text, "\n", "末" * 30]
        with patch.object(summarizer, "native", None):
            assert native.article_body("".join(parser.parts)) == parser.text()
        middle = len(text) // 2
        mark = max(text.rfind(m, middle // 2, middle + 1) for m in ("。", "\n", ". "))
        cut = mark + 1 if mark >= 0 else middle
        assert native.split_article(text) == (text[:cut], text[cut:])
        with patch.object(core, "native", None):
            for limit in (-5, 0, 3, 20, 96, 480, 3072):
                assert native.clip_utf8(text, limit) == core.clip_utf8(text, limit)


def test_news_queue(tmp_path):
    from random import Random
    from pc import core
    rng = Random(725)
    for limit in range(32):
        feeds = {name: [dict(id=i, time=rng.randrange(4),
                             url=f"https://www.example.com/{rng.randrange(20)}/?utm_source={name}&p=3")
                        for i in range(25)] for name in ("hn", "gdelt")}
        actual = core.merge_news(feeds, limit)
        with patch.object(core, "native", None):
            assert actual == core.merge_news(feeds, limit)
    repo = core.Repository(tmp_path)
    repo.data.update(news_read_ids=list(range(1, 4097)), news=[{"id": 2}, {"id": 3}])
    incoming = [1, True, None, 0, -1, "5", 4097, 4098, 4099, 4099]
    before = repo.snapshot()
    assert repo._merge_news_read(incoming)
    # ID 1 aged out, while 2 and 3 are protected by the active queue.
    assert repo.data["news_read_ids"][:3] == [2, 3, 4]
    assert not repo._merge_news_read([2, 3, 4097, 4098, 4099])
    actual = repo.snapshot()
    repo.data = before
    with patch.object(core, "native", None):
        assert repo._merge_news_read(incoming)
        assert actual == repo.snapshot()
