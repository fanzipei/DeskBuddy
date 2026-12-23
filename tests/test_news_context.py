import json
from unittest.mock import Mock

import pytest

from deskbuddy.model_http import OutputTruncated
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


def test_truncated_selection_gets_more_output_without_losing_candidates():
    model = context(4096)
    config = {"llm_model": "test", "news_limit": 30}
    data = {"headlines": [{"id": 1, "title": "标题"}], "skill": "", "exploration_ids": []}
    request = Mock(side_effect=[OutputTruncated("模型输出被截断，请重试。"), '{"selected":[1]}'])
    result = model.structured(config, "筛选", data, request)
    assert json.loads(result) == {"selected": [{"id": 1}]}
    first, second = [call.args for call in request.call_args_list]
    assert first[1:] == second[1:]
    assert first[0]["news_output_tokens"] < second[0]["news_output_tokens"] <= 3072
    assert model.window(config) == 4096
    assert "news_output_tokens" not in config


def test_persistent_truncation_stops_without_retrying_every_title():
    model = context(4096)
    config = {"llm_model": "test"}
    data = {"headlines": [{"id": n, "title": "新闻"} for n in range(20)],
            "skill": "", "exploration_ids": []}
    request = Mock(side_effect=OutputTruncated("模型输出被截断，请重试。"))
    with pytest.raises(ValueError, match="截断"):
        model.structured(config, "筛选", data, request)
    assert request.call_count == 2


def test_translation_split_keeps_ids_and_omits_long_failed_attempt():
    model = context(2048)
    config = {"llm_model": "test"}
    rows = [{"id": n, "title": "标题" * 30} for n in range(6)]
    seen = []

    def translate(config, system, content):
        assert tokens(content) + tokens(system) + config["news_output_tokens"] + 128 <= 2048
        payload = json.loads(content)
        assert "previous_response" not in payload
        seen.append(payload)
        return json.dumps({"translations": payload["headlines"]}, ensure_ascii=False)

    reply = model.structured(config, "翻译", {"headlines": rows, "previous_response": "错" * 2048}, translate)
    assert len(seen) > 1
    assert json.loads(reply)["translations"] == rows


def test_single_item_too_large_never_sent():
    request = Mock()
    with pytest.raises(ValueError, match="窗口"):
        context(512).structured({"llm_model": "test"}, "筛选", {
            "headlines": [{"id": 1, "title": "新闻" * 1024}], "skill": "", "exploration_ids": []
        }, request)
    request.assert_not_called()
