"""AI 识别客户端（设计 §10），含目标地址守卫（§10.4）。"""

from __future__ import annotations

import ipaddress
import json
import re
import logging
import socket
from typing import Any
from urllib.parse import urlparse

import httpx

from ..config import get_settings

log = logging.getLogger(__name__)

ALLOWED_FIELDS = {
    "app_name",
    "developer",
    "version",
    "platform",
    "arch",
    "category",
    "item_name",
    "credit",
    "origin",
    "variant",
    "note",
    "confidence",
    "tags",
}

PRIVATE_NETS = [
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
]


class TargetBlocked(ValueError):
    pass


def _is_blocked(ip: ipaddress._BaseAddress) -> bool:
    if ip.is_multicast or ip.is_reserved or ip.is_unspecified:
        return True
    return any(ip in net for net in PRIVATE_NETS if net.version == ip.version)


def validate_target(url: str, *, allow_private: bool | None = None) -> str:
    """校验 AI / 下载目标地址，拒绝私网与 link-local（SSRF 防护）。"""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise TargetBlocked("只允许 http/https")
    if not parsed.hostname:
        raise TargetBlocked("缺少主机名")
    allow = get_settings().ai_allow_private if allow_private is None else allow_private
    try:
        infos = socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as exc:
        raise TargetBlocked(f"域名解析失败: {exc}") from exc
    if allow:
        return url
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if _is_blocked(ip):
            raise TargetBlocked(f"目标地址位于私有/保留网段: {info[4][0]}")
    return url


def _clean_payload(raw: str) -> dict[str, Any]:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        start, end = raw.find("{"), raw.rfind("}")
        if start < 0 or end <= start:
            raise ValueError("AI 返回不是 JSON")
        data = json.loads(raw[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("AI 返回不是对象")
    cleaned: dict[str, Any] = {}
    for key in ALLOWED_FIELDS:
        if key in data and data[key] is not None:
            cleaned[key] = data[key]
    if "tags" in cleaned:
        raw_tags = cleaned["tags"]
        if isinstance(raw_tags, str):
            raw_tags = re.split(r"[,，、\s]+", raw_tags)
        if isinstance(raw_tags, list):
            tags: list[str] = []
            for item in raw_tags:
                if not isinstance(item, str):
                    continue
                name = item.strip()[:16]
                if name and name not in tags:
                    tags.append(name)
            cleaned["tags"] = tags[:3]
        else:
            cleaned.pop("tags", None)
    if "confidence" in cleaned:
        try:
            cleaned["confidence"] = max(0.0, min(1.0, float(cleaned["confidence"])))
        except (TypeError, ValueError):
            cleaned["confidence"] = 0.0
    return cleaned


def build_prompt(meta: dict[str, Any]) -> str:
    return (
        "你是软件安装包识别助手。根据下列信息推断软件元数据，只输出 JSON，不要解释。\n"
        f"文件名与解析结果：{json.dumps(meta, ensure_ascii=False)}"
    )


def recognize(
    config: dict[str, Any],
    meta: dict[str, Any],
    icon_b64: str | None = None,
    prompt_override: str | None = None,
) -> dict[str, Any]:
    """调用 OpenAI/Anthropic 兼容接口，返回白名单字段。"""
    if not config.get("enabled"):
        raise ValueError("AI 未启用")
    base_url = (config.get("base_url") or "").rstrip("/")
    api_key = config.get("api_key")
    if not api_key:
        raise ValueError("缺少 API Key")
    validate_target(base_url, allow_private=config.get("allow_private_network") or None)

    from ..security import decrypt_secret

    key = decrypt_secret(api_key) or ""
    model = config.get("model") or "gpt-4o-mini"
    timeout = float(config.get("timeout") or 60)
    prompt = prompt_override or config.get("prompt") or build_prompt(meta)
    protocol = config.get("protocol") or "openai"

    with httpx.Client(timeout=timeout, follow_redirects=False) as client:
        if protocol == "anthropic":
            content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
            if icon_b64 and config.get("use_icon"):
                content.append(
                    {
                        "type": "image",
                        "source": {"type": "base64", "media_type": "image/png", "data": icon_b64},
                    }
                )
            resp = client.post(
                f"{base_url}/v1/messages",
                headers={
                    "x-api-key": key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json={"model": model, "max_tokens": 512, "messages": [{"role": "user", "content": content}]},
            )
            resp.raise_for_status()
            text = resp.json()["content"][0]["text"]
        else:
            message: dict[str, Any] = {"role": "user", "content": prompt}
            if icon_b64 and config.get("use_icon"):
                message = {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{icon_b64}"}},
                    ],
                }
            resp = client.post(
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {key}", "content-type": "application/json"},
                json={
                    "model": model,
                    "messages": [message],
                    "response_format": {"type": "json_object"},
                    "temperature": 0.1,
                },
            )
            resp.raise_for_status()
            text = resp.json()["choices"][0]["message"]["content"]

    return _clean_payload(text)


def list_models(config: dict[str, Any]) -> list[dict[str, Any]]:
    """读取服务商可用模型列表。

    OpenAI 兼容：GET {base_url}/models
    Anthropic：GET {base_url}/v1/models（需要 x-api-key）
    返回 [{"id": "...", "label": "..."}]，按 id 排序。
    """
    base_url = (config.get("base_url") or "").rstrip("/")
    api_key = config.get("api_key")
    if not base_url:
        raise ValueError("缺少 Base URL")
    if not api_key:
        raise ValueError("缺少 API Key")
    validate_target(base_url, allow_private=config.get("allow_private_network") or None)

    from ..security import decrypt_secret

    key = decrypt_secret(api_key) or ""
    protocol = config.get("protocol") or "openai"
    timeout = float(config.get("timeout") or 60)

    if protocol == "anthropic":
        url = f"{base_url}/v1/models"
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
    else:
        url = f"{base_url}/models"
        headers = {"Authorization": f"Bearer {key}"}

    with httpx.Client(timeout=timeout, follow_redirects=False) as client:
        resp = client.get(url, headers=headers)
        resp.raise_for_status()
        payload = resp.json()

    rows = payload.get("data") or payload.get("models") or []
    models: list[dict[str, Any]] = []
    for item in rows:
        if isinstance(item, str):
            models.append({"id": item, "label": item})
            continue
        if not isinstance(item, dict):
            continue
        model_id = item.get("id") or item.get("name") or item.get("model")
        if not model_id:
            continue
        models.append({"id": str(model_id), "label": str(item.get("display_name") or model_id)})

    models.sort(key=lambda entry: entry["id"])
    return models


def build_classify_prompt(
    meta: dict[str, Any],
    categories: list[str],
    tags: list[str],
) -> str:
    """「分类 + 标签」提示词。

    分类互斥只选一个，标签描述功能类型、最多 3 个。给词表是为了让模型
    尽量收敛到同一套说法，同时允许它给出词表之外更贴切的词。
    """
    info = json.dumps(meta, ensure_ascii=False)
    cat_line = "、".join(categories)
    tag_line = "、".join(tags)
    return (
        "你是软件分类助手。根据下列软件信息，判断它属于哪个分类、有哪些功能标签。\n"
        f"软件信息：{info}\n"
        f"可选分类（互斥，只能选一个）：{cat_line}\n"
        f"参考标签（描述软件功能类型，可多选）：{tag_line}\n\n"
        "规则：\n"
        "1. category 只输出一个最契合的分类名；实在判断不了就输出「其他」。\n"
        "2. tags 输出 1 到 3 个中文短词，描述软件用途或功能（例如：下载器、卸载器、相册、录屏）；"
        "不要重复，不要和分类同名；优先使用参考标签里的词，没有合适的再自己概括（每个不超过 8 个字）。\n"
        "3. 只输出 JSON，不要解释、不要代码块，格式："
        '{"category": "分类名", "tags": ["标签1", "标签2"]}'
    )


def classify(
    config: dict[str, Any],
    meta: dict[str, Any],
    icon_b64: str | None = None,
    *,
    categories: list[str] | None = None,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    """返回 {"category": str|None, "tags": [str]}（已清洗，不落库）。"""
    if not config.get("enabled"):
        raise ValueError("AI 未启用")
    payload = recognize(
        config,
        meta,
        icon_b64,
        prompt_override=build_classify_prompt(meta, categories or [], tags or []),
    )
    raw_category = payload.get("category")
    category = None
    if isinstance(raw_category, str):
        category = " ".join(raw_category.split())[:16].strip() or None

    raw_tags = payload.get("tags")
    if isinstance(raw_tags, str):
        raw_tags = re.split(r"[,，、\s]+", raw_tags)
    cleaned: list[str] = []
    if isinstance(raw_tags, list):
        for item in raw_tags:
            if not isinstance(item, str):
                continue
            name = " ".join(item.split())[:16].strip()
            if name and name not in cleaned and name != category:
                cleaned.append(name)
            if len(cleaned) >= 3:
                break
    return {"category": category, "tags": cleaned}
