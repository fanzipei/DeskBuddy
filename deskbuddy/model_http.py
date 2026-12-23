"""Direct model transport for prevalidated OpenAI endpoints."""
from urllib.parse import urlsplit

from .backend import native
from .models import API_AGENT


class OutputTruncated(ValueError):
    """The model stopped at the generation limit, not a context rejection."""


def available():
    return hasattr(native, "model_http")


def send(url, authorization, timeout, data):
    parts = urlsplit(url)
    if (parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None
            or parts.query or parts.fragment or "\\" in url):
        raise ValueError("模型接口地址无效。")
    secure = parts.scheme == "https"
    port = parts.port if parts.port is not None else (443 if secure else 80)
    host = parts.hostname.encode("idna").decode("ascii")
    return native.model_http((host, port, secure, parts.path), API_AGENT, authorization,
                             max(1, int(timeout * 1000)), data)
