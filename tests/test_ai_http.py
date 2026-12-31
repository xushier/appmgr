"""AI 请求层：图标压缩、超时错误、提示词。"""

from __future__ import annotations

import base64
import io

import httpx
import pytest

from app.services import ai


def _png_b64(size: int) -> str:
    from PIL import Image

    image = Image.new("RGBA", (size, size), (40, 120, 220, 255))
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def test_shrink_icon_reduces_payload_sharply():
    """1024px 的图标进模型前压到 128px：base64 体积要小一个数量级。"""
    big = _png_b64(1024)
    small = ai.shrink_icon(big)
    assert len(small) < len(big) / 5

    from PIL import Image

    decoded = Image.open(io.BytesIO(base64.b64decode(small)))
    assert max(decoded.size) <= ai.ICON_MAX_SIDE
    assert decoded.format == "PNG"


def test_shrink_icon_keeps_garbage_as_is():
    assert ai.shrink_icon("not-base64!!") == "not-base64!!"
    assert ai.shrink_icon("") == ""


def test_connect_timeout_becomes_readable_error(monkeypatch):
    class FakeClient:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, *a, **k):
            raise httpx.ConnectTimeout("timed out")

    monkeypatch.setattr(ai.httpx, "Client", FakeClient)
    with pytest.raises(ai.AITimeout) as excinfo:
        ai._post_json("https://api.example.com/v1/chat/completions", {}, {}, 30, "AI 识别")
    assert "连接" in str(excinfo.value) and "10 秒" in str(excinfo.value)


def test_read_timeout_becomes_readable_error(monkeypatch):
    class FakeClient:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, *a, **k):
            raise httpx.ReadTimeout("timed out")

    monkeypatch.setattr(ai.httpx, "Client", FakeClient)
    with pytest.raises(ai.AITimeout) as excinfo:
        ai._post_json("https://api.example.com/v1/chat/completions", {}, {}, 45, "AI 识别")
    assert "45 秒" in str(excinfo.value)


def test_recognize_prompt_lists_output_fields():
    prompt = ai.build_prompt({"name": "7-Zip", "version": "24.09"})
    for field in ("app_name", "developer", "version", "platform", "category", "confidence"):
        assert field in prompt
    assert "7-Zip" in prompt


def test_dns_result_is_cached(monkeypatch):
    calls = []

    def fake_getaddrinfo(host, port, *a, **k):
        calls.append(host)
        return [(2, 1, 6, "", ("93.184.216.34", port))]

    ai._dns_cache.clear()
    monkeypatch.setattr(ai.socket, "getaddrinfo", fake_getaddrinfo)
    ai.validate_target("https://example.com/v1")
    ai.validate_target("https://example.com/v1")
    assert calls == ["example.com"], "第二次应命中缓存"
    ai._dns_cache.clear()
