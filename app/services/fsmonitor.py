"""实时监控（设计 §4.2 的补充）：轮询目录 + 文件稳定检测。

不依赖 watchdog：定时 walk 目录，只有「大小与修改时间在 stability_seconds
内都没有变化」的文件才会入队扫描。这样正在同步/正在写入的文件不会被半截解析。
"""

from __future__ import annotations

import datetime as dt
import logging
import os
import threading
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import File, Job, Source, utcnow
from . import storage
from .jobs import enqueue
from .parsers import SUPPORTED_EXTENSIONS

log = logging.getLogger(__name__)

# 候选文件：key -> (size, mtime, first_seen_ts)
_pending: dict[str, tuple[int, float, float]] = {}
_lock = threading.Lock()

MAX_ENTRIES = 50_000
MAX_AGE_SECONDS = 3600


def _walk(base: Path, excludes: list[Path], limit: int) -> list[tuple[Path, os.stat_result]]:
    found: list[tuple[Path, os.stat_result]] = []
    for root, dirnames, filenames in os.walk(base, followlinks=False):
        root_path = Path(root)
        dirnames[:] = sorted(
            d
            for d in dirnames
            if not d.startswith(".")
            and (root_path / d).resolve() not in excludes
            and not (root_path / d).is_symlink()
        )
        for name in sorted(filenames):
            if name.startswith("."):
                continue
            ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
            if ext not in SUPPORTED_EXTENSIONS:
                continue
            path = root_path / name
            try:
                stat = path.lstat()
            except OSError:
                continue
            if path.is_symlink() or not (stat.st_mode & 0o100000):
                continue
            found.append((path, stat))
            if len(found) >= limit:
                return found
    return found


def has_active_scan(session: Session, source_id: int) -> bool:
    rows = session.execute(
        select(Job.id).where(
            Job.type == "scan_source",
            Job.status.in_(["pending", "running"]),
        )
    ).scalars().all()
    if not rows:
        return False
    for job in session.execute(
        select(Job).where(Job.id.in_(rows), Job.status.in_(["pending", "running"]))
    ).scalars():
        if (job.payload or {}).get("source_id") == source_id:
            return True
    return False


def tick(session: Session, *, now_ts: float | None = None) -> dict:
    """一次监控轮询。返回触发扫描的来源与候选统计。"""
    now_ts = now_ts if now_ts is not None else utcnow().timestamp()
    sources = session.execute(
        select(Source).where(Source.is_active.is_(True), Source.watch_enabled.is_(True))
    ).scalars().all()

    triggered: list[dict] = []
    stats = {"sources": len(sources), "candidates": 0, "ready": 0, "triggered": 0}

    for source in sources:
        try:
            base = storage.resolve(source.path)
        except Exception as exc:  # noqa: BLE001
            log.warning("监控跳过无效来源 %s: %s", source.id, exc)
            continue
        if not base.is_dir():
            continue

        excludes = storage.scan_excludes(source.path)
        existing = {
            row.path: (row.size, row.mtime)
            for row in session.execute(select(File).where(File.source_id == source.id)).scalars()
        }
        entries = _walk(base, excludes, MAX_ENTRIES)

        ready_count = 0
        with _lock:
            for path, stat in entries:
                rel = storage.to_rel(path)
                key = f"{source.id}:{rel}"
                size, mtime = stat.st_size, stat.st_mtime
                stats["candidates"] += 1

                known = existing.get(rel)
                if known and known[0] == size and abs(known[1] - mtime) < 1e-6:
                    _pending.pop(key, None)
                    continue

                previous = _pending.get(key)
                if previous is None or previous[0] != size or abs(previous[1] - mtime) > 1e-6:
                    _pending[key] = (size, mtime, now_ts)
                    continue

                stable_for = now_ts - previous[2]
                if stable_for >= max(source.stability_seconds, 0):
                    ready_count += 1
                    _pending.pop(key, None)

            # 清理长时间未再出现的候选（文件被删/改名）
            for key, (_, _, first_seen) in list(_pending.items()):
                if now_ts - first_seen > MAX_AGE_SECONDS:
                    _pending.pop(key, None)

        stats["ready"] += ready_count
        if ready_count and not has_active_scan(session, source.id):
            enqueue(session, "scan_source", {"source_id": source.id, "trigger": "watch"})
            source.last_watch_at = utcnow()
            session.commit()
            triggered.append({"source_id": source.id, "files": ready_count})
            stats["triggered"] += 1
            log.info("实时监控触发扫描: source=%s files=%s", source.id, ready_count)
        elif ready_count:
            # 已有扫描在排队，候选先保留，下一轮再触发
            source.last_watch_at = utcnow()
            session.commit()

    return {**stats, "items": triggered}


def pending_by_source() -> dict[int, int]:
    """每个来源当前有多少文件在等“写稳”。"""
    counts: dict[int, int] = {}
    with _lock:
        for key in _pending:
            source_id = key.split(":", 1)[0]
            if source_id.isdigit():
                counts[int(source_id)] = counts.get(int(source_id), 0) + 1
    return counts


def pending_count() -> int:
    with _lock:
        return len(_pending)


def reset() -> None:
    with _lock:
        _pending.clear()


def watch_age(source: Source) -> str | None:
    if source.last_watch_at is None:
        return None
    delta = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) - source.last_watch_at
    return f"{int(delta.total_seconds())}s"