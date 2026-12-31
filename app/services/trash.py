"""回收站（设计 §12.4）：同卷硬链接优先，恢复与彻底删除。"""

from __future__ import annotations

import logging
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Artifact, File, Operation
from . import organizer, storage

log = logging.getLogger(__name__)


def _trash_target(artifact: Artifact, filename: str) -> str:
    settings = get_settings()
    safe = filename.replace("/", "_").replace("\\", "_")
    return storage.to_rel(settings.trash_dir / f"{artifact.id}-{safe}")


def trash_artifact(
    session: Session,
    artifact: Artifact,
    *,
    actor_id: int | None = None,
    job_id: int | None = None,
) -> Operation:
    file = session.get(File, artifact.file_id) if artifact.file_id else None
    if file is None:
        artifact.status = "trashed"
        session.commit()
        raise ValueError("产物没有关联文件，已直接标记 trashed")

    src = storage.resolve(file.path)
    dst_rel = _trash_target(artifact, Path(file.path).name)
    dst = storage.resolve(dst_rel)
    if dst.exists():
        dst = storage.unique_target(dst)
        dst_rel = storage.to_rel(dst)

    before = {"path": file.path, "file_id": file.id, "artifact_id": artifact.id, "size": file.size}
    after = {"path": dst_rel, "file_id": file.id, "artifact_id": artifact.id, "artifact_status": "trashed"}
    op = organizer.stage(
        session,
        action="trash",
        target_type="artifact",
        target_id=artifact.id,
        before=before,
        after=after,
        job_id=job_id,
        actor_id=actor_id,
    )
    organizer.perform(session, op, hardlink=True)
    organizer.complete(session, op)
    _ = src
    return op


def restore_artifact(
    session: Session,
    artifact: Artifact,
    *,
    actor_id: int | None = None,
    job_id: int | None = None,
) -> Operation:
    """按最近的 trash 记录反向恢复；冲突则落到 inbox/。"""
    op = session.execute(
        select(Operation)
        .where(
            Operation.target_type == "artifact",
            Operation.target_id == artifact.id,
            Operation.action == "trash",
            Operation.status.in_(["done", "compensated"]),
        )
        .order_by(Operation.created_at.desc())
    ).scalars().first()
    if op is None:
        raise ValueError("找不到删除记录，无法恢复")

    current_rel = op.after["path"]
    original_rel = op.before["path"]
    current = storage.resolve(current_rel)
    if not current.exists():
        raise FileNotFoundError(f"回收站文件已不存在: {current_rel}")

    target = storage.resolve(original_rel)
    if target.exists():
        settings = get_settings()
        fallback = settings.inbox_dir / Path(original_rel).name
        target = storage.unique_target(fallback)
        original_rel = storage.to_rel(target)

    before = {"path": current_rel, "file_id": op.before.get("file_id"), "artifact_id": artifact.id}
    after = {
        "path": original_rel,
        "file_id": op.before.get("file_id"),
        "artifact_id": artifact.id,
        "artifact_status": "active",
    }
    restore_op = organizer.stage(
        session,
        action="restore",
        target_type="artifact",
        target_id=artifact.id,
        before=before,
        after=after,
        job_id=job_id,
        actor_id=actor_id,
    )
    organizer.perform(session, restore_op, hardlink=True)
    organizer.complete(session, restore_op)
    return restore_op


def purge_artifact(session: Session, artifact: Artifact, *, actor_id: int | None = None) -> None:
    """彻底删除：删硬链接与记录（仅 admin 调用）。"""
    file = session.get(File, artifact.file_id) if artifact.file_id else None
    if file is not None:
        for rel in _candidate_paths(session, artifact, file):
            path = storage.resolve(rel)
            if path.exists():
                path.unlink()
    session.delete(artifact)
    session.commit()


def _candidate_paths(session: Session, artifact: Artifact, file: File) -> list[str]:
    """彻底删除时要删的路径：只认当前文件，以及回收站目录里的历史路径。

    历史记录里的「原始路径」不能用——那个位置现在可能已经是另一个新文件了，
    照单全删会误删无关数据（实测过）。
    """
    trash_prefix = storage.to_rel(get_settings().trash_dir).rstrip("/") + "/"
    rels: list[str] = []
    if file.path:
        rels.append(file.path)
    for op in session.execute(
        select(Operation).where(
            Operation.target_type == "artifact",
            Operation.target_id == artifact.id,
            Operation.action.in_(["trash", "restore"]),
        )
    ).scalars():
        for rel in (op.after.get("path"), op.before.get("path")):
            if rel and rel.startswith(trash_prefix):
                rels.append(rel)
    seen: set[str] = set()
    unique: list[str] = []
    for rel in rels:
        if rel not in seen:
            seen.add(rel)
            unique.append(rel)
    return unique