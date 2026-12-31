"""AI 识别客户端（设计 §10），含目标地址守卫（§10.4）。"""

from __future__ import annotations

import base64
import io
import ipaddress
import json
import logging
import re
import socket
import threading
import time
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

# 发图给模型前把图标压到 ≤128px 的 PNG：原始图标最大 1024px（.icns 1.8MB → base64 2.5MB），
# 视觉模型的预处理还慢，等于把一次 2~3 秒的请求拖成几十秒。
ICON_MAX_SIDE = 128

_dns_cache: dict[str, tuple[float, list[str]]] = {}
_DNS_TTL = 300.0


class TargetBlocked(ValueError):
    pass


class AITimeout(RuntimeError):
    """AI 请求超时（连接不上 / 等待响应超时）。"""


def _resolve(hostname: str, port: int) -> list[str]:
    """带缓存的解析，并给 DNS 一个上限。

    socket.getaddrinfo 本身没有超时：NAS 容器里 DNS 不通时，glibc 会重试好几次，
    一次调用可能卡十几秒。这里放到守护线程里等最多 5 秒，超时就报「域名解析超时」。
    """
    key = f"{hostname}:{port}"
    now = time.monotonic()
    hit = _dns_cache.get(key)
    if hit and now - hit[0] < _DNS_TTL:
        return hit[1]

    outcome: dict[str, Any] = {}

    def lookup() -> None:
        try:
            outcome["infos"] = socket.getaddrinfo(hostname, port)
        except Exception as exc:  # noqa: BLE001
            outcome["error"] = exc

    worker = threading.Thread(target=lookup, name="ai-dns", daemon=True)
    worker.start()
    worker.join(timeout=5.0)
    if worker.is_alive():
        raise socket.gaierror(f"DNS 解析超时（5 秒）: {hostname}")
    if "error" in outcome:
        raise outcome["error"]
    infos = outcome.get("infos") or []
    addresses = [info[4][0] for info in infos]
    _dns_cache[key] = (now, addresses)
    return addresses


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
        addresses = _resolve(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as exc:
        raise TargetBlocked(f"域名解析失败: {exc}") from exc
    if allow:
        return url
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if _is_blocked(ip):
            raise TargetBlocked(f"目标地址位于私有/保留网段: {address}")
    return url


def shrink_icon(icon_b64: str, limit: int = ICON_MAX_SIDE) -> str:
    """把 base64 图标压成 ≤limit px 的 PNG。

    图标可能是 1024px 的 .icns / .ico / .webp，原样 base64 内联有 1~2.5MB，
    请求体和视觉模型预处理都会很慢；压到 128px 只有几 KB，分类/识别用不到更大。
    没有 Pillow 或解码失败就原样返回，不影响主流程。
    """
    if not icon_b64:
        return icon_b64
    try:
        from PIL import Image

        raw = base64.b64decode(icon_b64)
        with Image.open(io.BytesIO(raw)) as image:
            image.load()
            frame = image.convert("RGBA")
            frame.thumbnail((limit, limit), Image.LANCZOS)
            out = io.BytesIO()
            frame.save(out, format="PNG", optimize=True)
        return base64.b64encode(out.getvalue()).decode()
    except Exception:  # noqa: BLE001 - 压缩失败就用原图
        return icon_b64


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


_RECOGNIZE_PROMPT = (
    "你是软件安装包识别助手。根据给出的一条文件名与解析结果，推断这个安装包的软件信息。\n"
    "只输出一个 JSON 对象，不要解释、不要 Markdown 代码块。字段：\n"
    '- "app_name": 软件名（如 "7-Zip"、"Visual Studio Code"）\n'
    '- "developer": 开发商 / 公司名\n'
    '- "version": 版本号（仅数字与点，如 "24.09"）\n'
    '- "platform": windows | macos | linux | android | ios 之一\n'
    '- "arch": x64 | x86 | arm64 | armv7 | universal 之一\n'
    '- "category": official_installer | official_portable | third_party_portable | cracked | '
    "plugin | skin | auxiliary | other 之一\n"
    '- "item_name": 插件/皮肤/辅助的名称（其它类别填 null）\n'
    '- "credit": 破解者 / 修改者；"origin": 第三方来源；"variant": 变体；"note": 一句话备注\n'
    '- "confidence": 0~1，对本次判断的把握\n'
    "没有把握的字段填 null；不确定的不要编造。\n"
)


def build_prompt(meta: dict[str, Any]) -> str:
    return f"{_RECOGNIZE_PROMPT}待识别信息：{json.dumps(meta, ensure_ascii=False)}"


def _post_json(url: str, headers: dict[str, str], payload: dict[str, Any], timeout: float, label: str) -> httpx.Response:
    """统一的 POST：连接超时单独收紧（最多 10s），超时给出能看懂的中文错误。"""
    limits = httpx.Timeout(timeout, connect=min(timeout, 10.0))
    started = time.monotonic()
    try:
        with httpx.Client(timeout=limits, follow_redirects=False) as client:
            response = client.post(url, headers=headers, json=payload)
    except httpx.ConnectTimeout as exc:
        raise AITimeout(
            f"连接 {urlparse(url).hostname} 超时：10 秒内没连上（网络不可达，或该地址需要代理）"
        ) from exc
    except httpx.TimeoutException as exc:
        raise AITimeout(f"{label}：等待响应超过 {timeout:.0f} 秒仍未返回（模型可能太慢，可在设置里调大超时）") from exc
    except httpx.HTTPError as exc:
        raise RuntimeError(f"请求 {urlparse(url).hostname} 失败: {exc}") from exc
    elapsed = time.monotonic() - started
    log.info("%s：HTTP %s，用时 %.2fs（%s）", label, response.status_code, elapsed, urlparse(url).hostname)
    return response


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
    if icon_b64 and config.get("use_icon"):
        icon_b64 = shrink_icon(icon_b64)

    if protocol == "anthropic":
        content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        if icon_b64:
            content.append(
                {
                    "type": "image",
                    "source": {"type": "base64", "media_type": "image/png", "data": icon_b64},
                }
            )
        resp = _post_json(
            f"{base_url}/v1/messages",
            headers={
                "x-api-key": key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            payload={"model": model, "max_tokens": 512, "messages": [{"role": "user", "content": content}]},
            timeout=timeout,
            label=f"AI 识别（{model}）",
        )
        resp.raise_for_status()
        text = resp.json()["content"][0]["text"]
    else:
        message: dict[str, Any] = {"role": "user", "content": prompt}
        if icon_b64:
            message = {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{icon_b64}"}},
                ],
            }
        resp = _post_json(
            f"{base_url}/chat/completions",
            headers={"Authorization": f"Bearer {key}", "content-type": "application/json"},
            payload={
                "model": model,
                "messages": [message],
                "response_format": {"type": "json_object"},
                "temperature": 0.1,
            },
            timeout=timeout,
            label=f"AI 识别（{model}）",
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

    limits = httpx.Timeout(timeout, connect=min(timeout, 10.0))
    try:
        with httpx.Client(timeout=limits, follow_redirects=False) as client:
            resp = client.get(url, headers=headers)
    except httpx.ConnectTimeout as exc:
        raise AITimeout("连接服务商超时：10 秒内没连上（网络不可达，或该地址需要代理）") from exc
    except httpx.TimeoutException as exc:
        raise AITimeout(f"读取模型列表超时（{timeout:.0f}s）") from exc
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
        "3. 只输出 JSON，不要解释、不要思考过程、不要代码块，格式："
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
