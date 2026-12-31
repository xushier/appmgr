"""官方链接监控（设计 §11）。

v1 只做 direct（条件请求）与 json（提取 version/url）两种模式；首次检查只记录
基线，不下载历史文件。
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import LinkWatch, LinkWatchEvent, utcnow
from . import ai, storage

log = logging.getLogger(__name__)


def _remote_name(url: str, watch_id: int) -> str:
    """下载文件名：尽量保留 URL 里的扩展名。

    之前用 `watch-{id}-{ts}`，没有扩展名 → 扫描器只认支持的后缀，文件永远不入库。
    """
    from urllib.parse import unquote, urlparse

    raw = Path(unquote(urlparse(url).path or "")).name
    cleaned = re.sub(r"[^\w.\- ()（）\[\]一-鿿]", "_", raw).strip(" .")
    if not cleaned or "." not in cleaned:
        cleaned = f"watch-{watch_id}-{int(utcnow().timestamp())}"
        cleaned += ".bin"
    return cleaned[:200]


def _extract(data: Any, path: str | None) -> Any:
    if not path:
        return None
    current = data
    for part in path.split("."):
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, list) and part.isdigit():
            current = current[int(part)]
        else:
            return None
    return current


def _download(url: str, target: Path, headers: dict[str, str]) -> int:
    settings = get_settings()
    limit = settings.max_download_mb * 1024 * 1024
    written = 0
    with httpx.stream("GET", url, headers=headers, timeout=60, follow_redirects=True) as resp:
        resp.raise_for_status()
        with open(target, "wb") as fh:
            for block in resp.iter_bytes(1024 * 256):
                written += len(block)
                if written > limit:
                    raise ValueError("下载超过大小上限")
                fh.write(block)
    return written


def check(session: Session, watch: LinkWatch, *, force_download: bool = False) -> dict[str, Any]:
    settings = get_settings()
    event = LinkWatchEvent(watch_id=watch.id, status="skipped")
    headers = dict(watch.headers or {})
    try:
        ai.validate_target(watch.url, allow_private=True)
        if watch.mode == "json":
            resp = httpx.get(watch.url, headers=headers, timeout=30, follow_redirects=False)
            resp.raise_for_status()
            payload = resp.json()
            version = _extract(payload, watch.json_path_version)
            download_url = _extract(payload, watch.json_path_url)
            event.version = str(version) if version else None
            if watch.last_version is None and not force_download:
                watch.last_version = event.version
                event.status = "baseline"
                event.message = "首次检查仅记录版本基线"
            elif download_url and (event.version != watch.last_version or force_download):
                name = _remote_name(download_url, watch.id)
                target = settings.tmp_dir / f"watch-{watch.id}-{int(utcnow().timestamp())}-{name}"
                size = _download(download_url, target, headers)
                dest = _unique_inbox(name)
                # 跨卷（/data/tmp → /data/mount/inbox）必须允许复制
                storage.move(target, dest, force_hash=True)
                event.status = "downloaded"
                event.download_url = download_url
                event.message = f"{size} bytes"
                watch.last_version = event.version
            else:
                event.status = "noop"
                event.message = "版本未变化"
        else:
            conditional = {}
            if watch.last_etag:
                conditional["If-None-Match"] = watch.last_etag
            if watch.last_modified:
                conditional["If-Modified-Since"] = watch.last_modified
            resp = httpx.get(watch.url, headers={**headers, **conditional}, timeout=30, follow_redirects=False)
            if resp.status_code == 304:
                event.status = "noop"
                event.message = "304 未修改"
            else:
                resp.raise_for_status()
                etag = resp.headers.get("etag")
                last_modified = resp.headers.get("last-modified")
                if watch.last_etag is None and not force_download:
                    watch.last_etag = etag
                    watch.last_modified = last_modified
                    event.status = "baseline"
                    event.message = "首次检查仅记录 ETag/Last-Modified"
                else:
                    name = _remote_name(watch.url, watch.id)
                    target = settings.tmp_dir / f"watch-{watch.id}-{int(utcnow().timestamp())}-{name}"
                    size = _download(watch.url, target, {**headers, **conditional})
                    dest = _unique_inbox(name)
                    storage.move(target, dest, force_hash=True)
                    watch.last_etag = etag
                    watch.last_modified = last_modified
                    event.status = "downloaded"
                    event.download_url = watch.url
                    event.message = f"{size} bytes"
    except Exception as exc:  # noqa: BLE001 - 监控失败只记录
        event.status = "failed"
        event.message = f"{type(exc).__name__}: {exc}"
        log.info("链接监控失败 watch=%s: %s", watch.id, exc)

    watch.last_checked_at = utcnow()
    session.add(event)
    session.commit()
    if event.status == "downloaded":
        # 新文件已落到待整理，必须入队扫描，否则它只是躺在目录里
        from .jobs import enqueue

        enqueue(session, "scan_inbox", {"trigger": "watch_download"})
        session.commit()
    return {
        "watch_id": watch.id,
        "status": event.status,
        "message": event.message,
        "version": event.version,
        "at": dt.datetime.now(dt.timezone.utc).isoformat(),
    }


def _unique_inbox(name: str) -> Path:
    settings = get_settings()
    target = settings.inbox_dir / name
    return storage.unique_target(target)