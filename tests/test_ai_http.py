"""AI 请求层：只发文本、超时错误、提示词、DNS 缓存。"""

from __future__ import annotations

import httpx
import pytest

from app.services import ai


class _FakeResponse:
    status_code = 200

    def __init__(self, content: str = '{"app_name": "X"}') -> None:
        self._content = content

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return {"choices": [{"message": {"content": self._content}}]}


def _capture_client(monkeypatch, captured: list, content: str = '{"app_name": "X"}'):
    class FakeClient:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, headers=None, json=None, **k):
            captured.append({"url": url, "payload": json})
            return _FakeResponse(content)

    monkeypatch.setattr(ai.httpx, "Client", FakeClient)
    monkeypatch.setattr(ai, "validate_target", lambda *a, **k: "https://api.example.com/v1")


def test_recognize_sends_text_only_no_image(monkeypatch):
    """识别请求只带文字：不再发 base64 图标（曾把 2.5MB 的图塞进请求里）。"""
    captured: list = []
    _capture_client(monkeypatch, captured)
    config = {
        "enabled": True,
        "protocol": "openai",
        "base_url": "https://api.example.com/v1",
        "api_key": "sk-test-1234567890",
        "model": "gpt-x",
    }
    result = ai.recognize(config, {"app": "7-Zip", "developer": "Igor Pavlov"})
    assert result["app_name"] == "X"

    payload = captured[0]["payload"]
    message = payload["messages"][0]
    assert isinstance(message["content"], str), "content 应是纯文本，不是 text+image_url 数组"
    assert "data:image" not in message["content"]
    assert "7-Zip" in message["content"]


def test_recognize_anthropic_sends_text_only(monkeypatch):
    captured: list = []
    monkeypatch.setattr(ai, "validate_target", lambda *a, **k: "https://api.example.com/v1")
    monkeypatch.setattr(
        ai,
        "_post_json",
        lambda url, headers, payload, timeout, label: (
            captured.append({"url": url, "payload": payload}) or _AnthropicResponse()
        ),
    )
    config = {
        "enabled": True,
        "protocol": "anthropic",
        "base_url": "https://api.example.com/v1",
        "api_key": "sk-test-1234567890",
        "model": "claude-x",
    }
    assert ai.recognize(config, {"app": "7-Zip"})["app_name"] == "X"
    content = captured[0]["payload"]["messages"][0]["content"]
    assert isinstance(content, list) and content[0]["type"] == "text"
    assert all(block["type"] != "image" for block in content)


class _AnthropicResponse:
    status_code = 200

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return {"content": [{"text": '{"app_name": "X"}'}]}


def test_classify_sends_text_only(monkeypatch):
    captured: list = []
    _capture_client(monkeypatch, captured, content='{"category": "系统工具", "tags": ["卸载器"]}')
    config = {
        "enabled": True,
        "protocol": "openai",
        "base_url": "https://api.example.com/v1",
        "api_key": "sk-test-1234567890",
        "model": "gpt-x",
    }
    result = ai.classify(
        config,
        {"name": "HiBit Uninstaller", "developer": "HiBitSoftware", "existing_tags": []},
        categories=["系统工具"],
        tags=["卸载器"],
    )
    assert result["category"] == "系统工具"
    assert isinstance(captured[0]["payload"]["messages"][0]["content"], str)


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
