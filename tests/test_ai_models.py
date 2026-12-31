"""AI 模型列表：成功路径 + 缺 key 的快速失败。"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.security import encrypt_secret
from app.services import ai


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path.rstrip("/").endswith("/models"):
            payload = {"data": [{"id": "gpt-4o-mini"}, {"id": "gpt-4o", "display_name": "GPT-4o"}]}
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_error(404)

    def log_message(self, *args):  # noqa: D102
        return


@pytest.fixture()
def fake_openai(env):
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}/v1"
    server.shutdown()


def test_list_models_from_openai_compatible(fake_openai):
    config = {
        "protocol": "openai",
        "base_url": fake_openai,
        "api_key": encrypt_secret("sk-test"),
        "allow_private_network": True,
        "timeout": 5,
    }
    models = ai.list_models(config)
    assert [m["id"] for m in models] == ["gpt-4o", "gpt-4o-mini"]
    assert models[0]["label"] == "GPT-4o"


def test_list_models_requires_key():
    with pytest.raises(ValueError, match="API Key"):
        ai.list_models({"base_url": "https://api.openai.com/v1", "api_key": None})
