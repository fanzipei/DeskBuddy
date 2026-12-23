"""Fit news requests to the active model window and retry only oversized chunks."""
import json
from deskbuddy.backend import native
from deskbuddy.model_http import OutputTruncated
import logging
import re
import threading
import time
from itertools import zip_longest

from .news_preferences import END, START, model_json

LOG = logging.getLogger(__name__)


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def tokens(text):
    # Conservative estimate for mixed Chinese, Latin text and JSON punctuation.
    if native:
        return native.estimate_tokens(text)
    ascii_count = len(text.encode("ascii", "ignore"))
    return (ascii_count + 2) // 3 + (len(text) - ascii_count) * 4 // 3


def compact_preferences(skill, budget):
    if native:
        return native.compact_preferences(skill, START, END, budget)
    manual, _, learned = skill.partition(START)
    manual = re.sub(r"^---.*?---\s*", "", manual, flags=re.S)
    groups = [manual, learned.partition(END)[0]]
    result = []
    for group, allowance in zip(groups, (budget // 2, budget - budget // 2)):
        lines = [line.strip(" -") for line in group.splitlines()
                 if line.strip() and not line.startswith(("#", "版本 ", "面向本人私人阅读", "尚未积累反馈"))]
        for line in lines:
            if tokens(line) > allowance:
                continue
            result.append(line)
            allowance -= tokens(line) + 1
    return "\n".join(result)


def model_window(record):
    meta = record.get("meta") or {}
    sizes = [source.get(key) for source in (record, meta) if isinstance(source, dict)
             for key in ("n_ctx", "context_length", "max_context_length", "max_model_len",
                         "max_position_embeddings", "context_window")]
    return min((n for n in sizes if type(n) is int and n > 0), default=4096)


class NewsContext:
    def __init__(self, client):
        self.client = client
        self.windows = {}
        self.lock = threading.Lock()

    def window(self, config):
        key = self.client.signature(config)
        with self.lock:
            size, expires = self.windows.get(key, (0, 0))
            if expires <= time.monotonic():
                try:
                    records = self.client.model_records(config)
                    record = next((r for r in records if r["id"] == config["llm_model"]), {})
                    size = model_window(record)
                except (OSError, ValueError):
                    size = 4096
                self.windows[key] = size, time.monotonic() + 900
            return size

    def overflow(self, config, error):
        message = str(error).lower()
        if not re.search(r"context (?:size|length|window|limit)|context_length_exceeded|too many tokens|上下文", message):
            return False
        match = re.search(r"context (?:size|length|window|limit)\D{0,18}([\d,]+)", message)
        if match:
            size = int(match[1].replace(",", ""))
            if size > 0:
                key = self.client.signature(config)
                with self.lock:
                    self.windows[key] = min(size, self.windows.get(key, (size,))[0]), time.monotonic() + 900
        return True

    def _request(self, config, system, complete):
        def send(content, first, retry, can_split):
            for output in dict.fromkeys((first, retry)):
                try:
                    reply = complete({**config, "news_output_tokens": output}, system, content)
                    return reply, self.window(config)
                except ValueError as error:
                    if isinstance(error, OutputTruncated):
                        if output < retry:
                            LOG.info("News output truncated, growing token limit from %d to %d", output, retry)
                            continue
                        # Only split if shorter input can actually free output space.
                        if not can_split or output >= 3072:
                            raise
                    elif not can_split or not self.overflow(config, error):
                        raise
                    return None, self.window(config)
        return send

    def _native_batches(self, config, system, data, complete):
        count = len(data.get("headlines", data.get("feedback", [])))
        reply, batches = native.news_batches(
            system, encode(data), (START, END), config.get("news_limit", count),
            self.window(config), self._request(config, system, complete))
        if batches > 1 and "exploration_ids" in data:
            LOG.info("News selection: %d headlines, %d batches, %d token window",
                     count, batches, self.window(config))
        return reply

    def _bounded(self, config, system, content, minimum, can_split, complete):
        available = self.window(config) - tokens(system) - tokens(content) - 128
        first = min(available, max(1024, minimum))
        retry = min(available, max(3072, minimum))
        reply, _ = self._request(config, system, complete)(content, first, retry, can_split)
        return reply

    def structured(self, config, system, data, complete):
        if hasattr(native, "news_batches"):
            return self._native_batches(config, system, data, complete)
        learning = "feedback" in data
        field = "feedback" if learning else "headlines"
        selecting = "exploration_ids" in data
        translating = not learning and not selecting
        output = "translations" if translating else "selected"
        rows = data[field]
        limit = config.get("news_limit", len(rows))
        base = {k: v for k, v in data.items() if k != field}
        if learning:
            base["skill"] = compact_preferences(base["skill"].partition(START)[0], 768)
        ranked = []

        def process(batch):
            ids = {row["id"] for row in batch}
            payload = {**base, field: batch}
            window = self.window(config)
            if selecting:
                reserved = [key for key in base["exploration_ids"] if key in ids]
                payload.update(exploration_ids=reserved, skill=compact_preferences(base["skill"], min(512, window // 8)))
                payload.pop("exploration_quota", None)
                payload["headlines"] = [[row["id"], row["title"]] for row in batch]
            elif learning:
                fields = ("id", "title", "kind", "topic", "recommendation_lane")
                payload["feedback"] = [{k: row[k] for k in fields if k in row} for row in batch]
            if translating and len(batch) < len(rows):
                payload.pop("previous_response", None)
            content = encode(payload)
            if native:
                fits, output_tokens = native.batch_budget(window, system, content, len(batch), limit,
                                                           learning, selecting)
            else:
                output_tokens = 768 if learning else 192 + 128 * len(batch)
                budget = window - 128 - output_tokens
                if selecting:
                    output_tokens = 192 + 6 * min(limit, len(batch))
                    budget = min(3072, window * 3 // 4, window - 128 - output_tokens)
                fits = tokens(system) + tokens(content) <= budget
            if not fits and len(batch) <= 1:
                raise ValueError("单条新闻和提示超出当前模型可用窗口。")
            if fits:
                reply = self._bounded(config, system, content, output_tokens, len(batch) > 1, complete)
                if reply is not None:
                    if translating and len(batch) == len(rows):
                        # The caller validates translations and supplies correction feedback.
                        return reply
                    value = model_json(reply)
                    if learning:
                        if not isinstance(value, dict) or set(value) != {"prefer", "avoid", "uncertain"}:
                            raise ValueError("分批学习返回了无效的兴趣档案。")
                        base["previous_profile"] = value
                        return
                    choices = value.get(output) if isinstance(value, dict) else None
                    if selecting and isinstance(choices, list):
                        keys = [item.get("id") if isinstance(item, dict) else item for item in choices]
                        valid = dict.fromkeys(key for key in keys if type(key) is int and key in ids)
                        if choices and not valid:
                            raise ValueError("推荐结果中没有本批有效编号。")
                        choices = [{"id": key} for key in valid]
                    if not isinstance(choices, list) or any(not isinstance(item, dict) or
                            type(item.get("id")) is not int or item["id"] not in ids for item in choices):
                        raise ValueError("模型返回了无效的分批新闻列表。")
                    if len({item["id"] for item in choices}) != len(choices):
                        raise ValueError("模型返回了重复的新闻编号。")
                    ranked.append(choices)
                    return
            middle = len(batch) // 2
            process(batch[:middle])
            process(batch[middle:])

        reply = process(rows)
        if learning:
            return encode(base["previous_profile"])
        if translating:
            if reply is not None:
                return reply
            return encode({output: [item for group in ranked for item in group]})
        # Interleave ranks so that early batches cannot take all the slots.
        merged = [item for rank in zip_longest(*ranked) for item in rank if item is not None]
        if len(ranked) > 1:
            LOG.info("News selection: %d headlines, %d batches, %d token window",
                     len(rows), len(ranked), self.window(config))
        return encode({output: merged[:limit]})

    def article(self, config, system, data, complete):
        if hasattr(native, "news_batches"):
            return self._native_batches(config, system, data, complete)

        def summarize(payload, depth=0):
            content = encode(payload)
            if tokens(system) + tokens(content) + 512 <= self.window(config):
                reply = self._bounded(config, system, content, 384, depth < 8, complete)
                if reply is not None:
                    return reply
            if depth >= 8:
                raise ValueError("正文分段次数已达上限，请检查模型窗口。")
            reports = payload.get("related_reports", [])
            body = payload["body"]
            if reports:
                parts = [body] if body else []
                parts.extend(r["title"] + "\n" + r["text"] for r in reports)
            else:
                if len(body) < 256:
                    raise ValueError("模型窗口不足以容纳简讯提示和最短正文。")
                if native:
                    parts = native.split_article(body)
                else:
                    middle = len(body) // 2
                    boundary = max(body.rfind(mark, middle // 2, middle + 1) for mark in ("。", "\n", ". "))
                    split = boundary + 1 if boundary >= 0 else middle
                    parts = [body[:split], body[split:]]
            sections = [summarize({**payload, "body": part, "related_reports": []}, depth + 1)
                        for part in parts]
            combined = "\n".join(sections)
            if len(combined) >= sum(map(len, parts)):
                raise ValueError("分段简讯未能缩短正文，请检查模型窗口。")
            return summarize({**payload, "body": combined, "related_reports": []}, depth + 1)

        return summarize(data)
