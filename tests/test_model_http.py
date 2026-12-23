"""Exercise both transports without external services or stored credentials."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread

import pytest

from calendar_pet.core import Settings
from calendar_pet.llm import Ollama
from deskbuddy import model_http
from deskbuddy.backend import native
from pc.ai import AiClient
from pc.summarizer import ApiResponseError


@pytest.fixture
def server():
    calls = []
    stop = Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            content = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            calls.append((self.command, self.path, self.headers.get("Authorization"),
                          self.headers.get("User-Agent"), json.loads(content) if content else None))
            status = 200
            if self.path.startswith("/redirect/"):
                status, payload = 307, {}
            elif self.path.startswith("/denied/"):
                status, payload = 403, {"error": {"message": "rejected test-token"}}
            elif self.path.startswith("/large/"):
                payload = {"data": ["a" * (1024 * 1024)]}
            elif self.path.startswith("/slow/"):
                stop.wait(10)  # Keep headers pending until the client times out.
                return
            elif self.path.startswith("/strict/") and "chat_template_kwargs" in calls[-1][-1]:
                status, payload = 422, {"error": {"message": "unknown field chat_template_kwargs"}}
            elif self.path.startswith("/qwen/"):
                payload = {"choices": [{"message": {"content": "<think>推理</think>结果"}}]}
            elif self.path.startswith("/news/") and content:
                short = calls[-1][-1]["max_tokens"] < 1500
                payload = {"choices": [{"finish_reason": "length" if short else "stop",
                                        "message": {"content": '{"selected":' if short else '{"selected":[1]}'}}]}
            elif self.command == "GET":
                payload = {"data": [{"id": "本机", "meta": {"n_ctx": 4096}}]}
            else:
                payload = {"choices": [{"finish_reason": "stop", "message": {"content": "成功"}}]}
            raw = json.dumps(payload, ensure_ascii=False).encode()
            self.send_response(status)
            if status == 307:
                self.send_header("Location", "/leak")
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            try:
                self.wfile.write(raw)
            except OSError:
                pass

        do_POST = do_GET

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http:
        thread = Thread(target=http.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{http.server_port}", calls
        finally:
            stop.set()
            http.shutdown()
            thread.join()


def test_direct_models_text_vision_and_calendar(server, tmp_path, monkeypatch):
    url, calls = server
    if native and native.API_VERSION >= 7:
        assert model_http.available()
        monkeypatch.setattr(AiClient, "opener", lambda *_: pytest.fail("expected direct WinHTTP"))
        monkeypatch.setattr("calendar_pet.llm.httpx.Client", lambda **_: pytest.fail("expected WinHTTP"))
    config = dict(llm_base_url=url + "/v1", llm_model="本机", news_output_tokens=700)
    client = AiClient(None, tmp_path, api_key="test-token")
    assert client.models(config) == ("本机",)
    vision = [{"type": "text", "text": "图文"}, {"type": "image_url", "image_url": {"url": "data:,"}}]
    assert client.complete(config, "系统", vision) == "成功"
    assert calls[1][4]["messages"][1]["content"] == vision
    assert calls[1][4]["max_tokens"] == 700
    calendar = Ollama(Settings(provider="myllm", shared_api_url=url + "/v1", myllm_model="本机"),
                      api_key="test-token")
    assert calendar.models()[0]["name"] == "本机"
    assert calendar.chat([{"role": "user", "content": "日程"}], {})["message"]["content"] == "成功"
    assert calls[3][4]["response_format"]["type"] == "json_schema"
    assert [(c[0], c[1]) for c in calls] == [("GET", "/v1/models"), ("POST", "/v1/chat/completions")] * 2
    assert all(c[2] == "Bearer test-token" and c[3].startswith("DeskBuddy/") for c in calls)


def test_redirects_errors_timeout_and_limits(server, tmp_path):
    url, calls = server
    client = AiClient(None, tmp_path, api_key="test-token")
    config = dict(llm_base_url=url + "/redirect", llm_model="test")
    with pytest.raises(ValueError, match="重定向"):
        client.complete(config, "system", "text")
    with pytest.raises(ValueError, match="重定向"):
        client.models(config)
    assert len(calls) == 2
    with pytest.raises(ApiResponseError, match="403") as error:
        client.complete(dict(config, llm_base_url=url + "/denied"), "system", "text")
    assert "test-token" not in str(error.value)
    with pytest.raises(ValueError, match="过大"):
        client.models(dict(config, llm_base_url=url + "/large"))
    client.timeout = 1
    with pytest.raises(TimeoutError):
        client.complete(dict(config, llm_base_url=url + "/slow"), "system", "text")


def test_news_truncation_retries_same_batch_over_http(server, tmp_path):
    from pc.news_model import NewsModelClient

    url, calls = server
    client = NewsModelClient(None, tmp_path)
    config = dict(llm_base_url=url + "/news", llm_model="本机", llm_key_ref="", model_api_id="test")
    data = {"headlines": [{"id": 1, "title": "测试"}], "skill": "", "exploration_ids": []}
    assert json.loads(client.complete(config, "筛选", json.dumps(data))) == {"selected": [{"id": 1}]}
    assert [c[0] for c in calls] == ["GET", "POST", "POST"]
    assert all(c[2] is None for c in calls)
    assert [c[-1]["max_tokens"] for c in calls[1:]] == [1024, 3072]
    assert calls[1][-1]["messages"] == calls[2][-1]["messages"]


def test_news_template_compatibility_and_reasoning_filter(server, tmp_path):
    url, calls = server
    client = AiClient(None, tmp_path, api_key="")
    config = dict(llm_base_url=url + "/qwen", llm_model="Qwen-Test", news_output_tokens=1024)
    assert client.complete(config, "系统", "标题") == "结果"
    assert calls[-1][-1]["chat_template_kwargs"] == {"enable_thinking": False}
    assert client.complete(dict(config, llm_model="other"), "系统", "标题") == "结果"
    assert "chat_template_kwargs" not in calls[-1][-1]
    config["llm_base_url"] = url + "/strict"
    for _ in range(2):
        assert client.complete(config, "系统", "标题") == "成功"
    assert ["chat_template_kwargs" in c[-1] for c in calls[2:]] == [True, False, False]
    del config["news_output_tokens"]
    config["llm_base_url"] = url + "/qwen"
    assert client.complete(config, "系统", "普通任务") == "<think>推理</think>结果"
    assert "chat_template_kwargs" not in calls[-1][-1]
