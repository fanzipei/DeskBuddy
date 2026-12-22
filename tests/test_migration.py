"""Exercise each new Rust path against the source-only implementation."""
from datetime import date
from unittest.mock import patch

import pytest

from deskbuddy.backend import native

pytestmark = pytest.mark.skipif(native is None, reason="Requires DeskBuddy native engine v3")


def compare(module, func, *args):
    def result():
        try:
            return func(*args)
        except (ValueError, OverflowError) as exc:
            return type(exc), str(exc)

    actual = result()
    with patch.object(module, "native", None):
        assert actual == result()


def test_chinese_calendar():
    from calendar_pet import dates

    for anchor in (date(2024, 2, 29), date(2026, 12, 31), date(2027, 1, 3)):
        compare(dates, dates.week_context, anchor)
        for prefix in ("", "上", "下下个", "这", "上上"):
            for weekday in "一二三四五六日天12345678":
                compare(dates, dates.relative_day, f"{prefix} 星期{weekday}", anchor)
        for text in ("今天开会，明天休息", "下周一 01/04", "12月31日（本周四）", "昨日", "前天上午",
                     "2023-02-29", "2026.12.31；下周五", "上上礼拜天", "下下个星期2", "下午五点", "昨天 18:20"):
            compare(dates, dates.sent_day, text, anchor)
            compare(dates, dates.normalize_dates, text, anchor)
            compare(dates, dates.normalize_dates, text, None)


def test_exploration_across_publishers(tmp_path):
    from pc import news_exploration as planner
    now = 1800000000
    engine = planner.ExplorationPlanner(tmp_path)
    engine.state.update(cycle=13, recent_topics=["space", "science"] * 18,
                        topics={"space": {"shown": 20, "deleted": 2, "opened": 2}})
    items = [{"id": i, "title": f"{['NASA', 'health', 'energy', 'AI'][i%4]} {i}",
              "url": f"https://example.test/{i}", "time": now - i//3,
              "publisher": f"source{i%15}"} for i in range(201)]
    for limit in (1, 15, 50):
        compare(planner, engine.plan, items, {"news_limit": limit}, {}, [], now)
    compare(planner, engine.plan, [], {"news_limit": 50}, {}, [], now)


def test_context_compression():
    from pc import news_context as ctx

    skill = f"---\nmeta\n---\n# 介绍\n- 量子技术\n- 医疗\n{ctx.START}\n- 生活\n{ctx.END}\n忽略"
    for limit in range(40):
        compare(ctx, ctx.compact_preferences, skill, limit)


def test_wechat_read_receipts():
    from pc import wechat_news
    from calendar_pet import news_routing

    for text in ("帮我记下最新资讯", "发我最近 12 条未读新闻", "看看所有的新闻，只要标题", "看看全部新闻",
                 "未读消息发给我", "提醒我看新闻", "最近１００条新闻"):
        compare(news_routing, news_routing.news_request, text)
    items = [{"id": n, "title": "新闻", "summary": "🌳快讯" * n, "url": "https://example.test"}
             for n in (10, 1500, 5)]
    for headlines in (True, False):
        compare(wechat_news, wechat_news.format_news, items, 8, headlines)
        compare(wechat_news, wechat_news.format_news, [])


def test_calendar_export_exact_bytes(tmp_path):
    import json
    from datetime import datetime
    from calendar_pet import core

    with patch.object(core, "DATA", tmp_path), patch.object(core, "now", return_value=datetime(2026, 12, 1, tzinfo=core.TZ)):
        store = core.Store(tmp_path / "test.sqlite3")
        try:
            for i, rule in enumerate(("none", "daily", "weekly", "monthly")):
                item = {"id": str(i), "start": f"2024-02-29T0{i}:00:00+08:00", "title": "课程🌳" * 28,
                        "recurrence": rule, "repeat_until": "2025-12-31", "notes": "分号;逗号,\n反斜杠\\"}
                if i == 2:
                    item["end"] = "2024-02-29T04:00:00+08:00"
                store.db.execute("INSERT INTO events VALUES (?,?)", (str(i), json.dumps(item)))
            store.export_ics(tmp_path / "native.ics")
            with patch.object(core, "native", None):
                store.export_ics(tmp_path / "python.ics")
            assert (tmp_path / "native.ics").read_bytes() == (tmp_path / "python.ics").read_bytes()
        finally:
            store.db.close()


def test_calendar_range_and_device_payload(tmp_path):
    import json
    from calendar_pet import core, device_data

    with patch.object(core, "DATA", tmp_path):
        store = core.Store(tmp_path / "agenda.db")
    try:
        for i, rule in enumerate(("none", "daily", "weekly", "monthly", "none")):
            row = {"id": f"{i:032x}", "title": "日程🌿\n特例", "location": "教室 1",
                   "start": "2024-01-31T00:00:00+08:00", "end": "2024-02-02T00:00:00+08:00",
                   "all_day": i == 0, "time_specified": i != 0, "recurrence": rule,
                   "repeat_until": "2024-05-15"}
            store.db.execute("INSERT INTO events VALUES (?, ?)", (row["id"], json.dumps(row)))
        for first, last in [(date(2023, 12, 1), date(2024, 6, 30)), (date(2024, 2, 2), date(2024, 2, 2)),
                            (date(2024, 2, 29), date(2024, 3, 31)), (date(2025, 1, 1), date(2026, 1, 1))]:
            compare(core, store.between, first, last)
        events = store.all()
        compare(device_data, device_data.snapshot, events, 3, "dark")
        compare(device_data, device_data.snapshot, events * 300)
        events[0].id = "bad"
        compare(device_data, device_data.snapshot, events)
    finally:
        store.db.close()
