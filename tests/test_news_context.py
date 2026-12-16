import json
from unittest.mock import Mock

import pytest

from pc.news_context import NewsContext, tokens
from pc.summarizer import ApiResponseError


def context(size):
    client = Mock()
    client.signature.return_value = "profile"
    client.model_records.return_value = [
        {"id": "test", "context_length": 262144, "meta": {"n_ctx": size}}]
    return NewsContext(client)


def test_rank_batches_bound_input_and_cover_every_title():
    model = context(4096)
    config = {"llm_model": "test", "news_limit": 30}
    rows = [{"id": i, "title": "新闻标题" * 18} for i in range(1, 129)]
    sent = []

    def select(config, system, content):
        assert tokens(system) + tokens(content) <= 3072
        payload = json.loads(content)
        keys = [key for key, _ in payload["headlines"]]
        sent.extend(keys)
        assert set(payload["exploration_ids"]) <= set(keys)
        return json.dumps({"selected": keys + keys[:1]})

    data = {"headlines": rows, "skill": "偏好科技\n" * 1500, "exploration_ids": [1, 128]}
    ranked = json.loads(model.structured(config, "筛选标题", data, select))["selected"]
    assert sent == list(range(1, 129))
    assert len({row["id"] for row in ranked}) == 30
    assert any(row["id"] > 100 for row in ranked)
    model.client.model_records.assert_called_once()


def test_context_error_reduces_window_and_only_retries_oversized_batches():
    model = context(8192)
    config = {"llm_model": "test"}
    data = {"headlines": [{"id": n, "title": "国际新闻"} for n in range(4)],
            "skill": "", "exploration_ids": []}
    request = Mock(side_effect=[
        ApiResponseError(400, "request (12271 tokens) exceeds the available context size (4096 tokens)"),
        '{"selected":[0,1]}', '{"selected":[2,3]}'])
    reply = model.structured(config, "筛选", data, request)
    assert [row["id"] for row in json.loads(reply)["selected"]] == [0, 2, 1, 3]
    assert model.window(config) == 4096
    invalid = Mock(side_effect=ApiResponseError(400, "invalid model"))
    with pytest.raises(ApiResponseError):
        model.structured(config, "筛选", data, invalid)
    invalid.assert_called_once()


def test_long_article_combines_all_sections():
    model = context(2048)
    seen = []

    def summarize(config, system, content):
        assert tokens(content) + tokens(system) + 512 <= 2048
        body = json.loads(content)["body"]
        seen.append(body)
        return "分段事实"

    body = "文章开头" + "内容。" * 2400 + "文章结尾"
    model.article({"llm_model": "test"}, "简讯", {"body": body}, summarize)
    assert seen[0].startswith("文章开头")
    assert any(part.endswith("文章结尾") for part in seen)
    assert seen[-1].count("分段事实") >= 2


def test_learning_carries_each_partial_profile_to_the_next_batch():
    model = context(2048)
    seen = []

    def learn(config, system, content):
        payload = json.loads(content)
        assert tokens(content) + tokens(system) + 768 <= 2048
        if seen:
            assert payload["previous_profile"]["prefer"] == [str(seen[-1])]
        seen.extend(row["id"] for row in payload["feedback"])
        return json.dumps({"prefer": [str(seen[-1])], "avoid": [], "uncertain": []})

    rows = [{"id": i, "title": "国际新闻" * 12, "kind": "opened"} for i in range(48)]
    data = {"skill": "国际新闻", "previous_profile": {}, "feedback": rows}
    profile = model.structured({"llm_model": "test"}, "学习", data, learn)
    assert seen == list(range(48))
    assert json.loads(profile)["prefer"] == ["47"]
