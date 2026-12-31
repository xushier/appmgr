"""一致性收尾（设计 §7.4）：把“半完成”收敛成 done 或 compensated。"""

from __future__ import annotations

import datetime as dt
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Artifact, File, Operation, utcnow
from . import organizer, storage

log = logging.getLogger(__name__)

THRESHOLDS: dict[str, int] = {
    "move": 300,
    "rename": 300,
    "trash": 300,
    "restore": 300,
    "purge": 1800,
    "mkdir": 120,
}
DEFAULT_THRESHOLD = 600


def _threshold(action: str) -> int:
    return THRESHOLDS.get(action, DEFAULT_THRESHOLD)


def _exists(rel: str | None) -> bool:
    if not rel:
        return False
    try:
        return storage.resolve(rel).exists()
    except Exception:  # noqa: BLE001 - 越界记录视为不存在
        return False


def sweep(session: Session, *, now: dt.datetime | None = None) -> dict[str, int]:
    """扫描滞留的 operations 并收敛。返回各类计数。"""
    now = now or utcnow()
    stats = {"done": 0, "compensated": 0, "failed": 0, "skipped": 0}

    ops = session.execute(
        select(Operation).where(Operation.status == "started").order_by(Operation.created_at)
    ).scalars().all()

    for op in ops:
        age = (now - op.created_at).total_seconds()
        if age < _threshold(op.action):
            stats["skipped"] += 1
            continue

        if op.action == "purge":
            # 彻底删除：目标不该存在
            if not _exists(op.after.get("path")) and not _exists(op.before.get("path")):
                op.status = "done"
                op.finished_at = now
                session.commit()
                stats["done"] += 1
            else:
                op.status = "failed"
                op.message = "purge 目标仍然存在，需人工确认"
                op.finished_at = now
                session.commit()
                stats["failed"] += 1
            continue

        target_ok = _exists(op.after.get("path"))
        source_ok = _exists(op.before.get("path"))

        if target_ok and not source_ok:
            organizer.complete(session, op)
            stats["done"] += 1
        elif source_ok and not target_ok:
            # 未移动或被回退：清理目录残留
            organizer.compensate(session, op, reason="目标缺失，源仍存在：判定未完成，已补偿")
            stats["compensated"] += 1
        elif target_ok and source_ok:
            # 硬链接入回收站属于正常状态（两处都在）
            if op.action == "trash":
                organizer.complete(session, op)
                stats["done"] += 1
            else:
                op.status = "failed"
                op.message = "源与目标同时存在，需人工确认"
                op.finished_at = now
                session.commit()
                stats["failed"] += 1
        else:
            op.status = "failed"
            op.message = "源与目标都不存在"
            op.finished_at = now
            session.commit()
            stats["failed"] += 1

    return stats


def mark_missing(session: Session) -> int:
    """文件记录指向的路径不存在 → missing；产物同步标记。"""
    count = 0
    files = session.execute(select(File).where(File.missing_at.is_(None))).scalars().all()
    for file in files:
        try:
            exists = storage.resolve(file.path).exists()
        except Exception:  # noqa: BLE001
            exists = False
        if exists:
            continue
        file.missing_at = utcnow()
        count += 1
        for artifact in session.execute(
            select(Artifact).where(Artifact.file_id == file.id, Artifact.status == "active")
        ).scalars():
            artifact.status = "missing"
    if count:
        session.commit()
    return count