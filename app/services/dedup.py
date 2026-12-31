"""重复文件处置（设计 §4.4）。"""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import File
from . import storage


def detect_all(session: Session) -> dict[str, int]:
    """按 sha256 重算重复关系。

    只有「算过哈希」的文件才参与——大文件需要先跑 hash_file 任务。
    已入库且状态为 active 的文件才算候选，回收站/已清理的不再牵连。
    """
    from ..models import Artifact

    rows = session.execute(
        select(File)
        .join(Artifact, Artifact.file_id == File.id)
        .where(File.sha256.is_not(None), Artifact.status == "active")
        .order_by(File.id)
    ).scalars().all()

    first_by_hash: dict[str, File] = {}
    marked = 0
    cleared = 0
    for file in rows:
        keeper = first_by_hash.get(file.sha256 or "")
        if keeper is None:
            first_by_hash[file.sha256 or ""] = file
            if file.dedup_state == "duplicate":
                file.dedup_state = "keep"
                cleared += 1
                session.add(file)
            continue
        if file.duplicate_of_id != keeper.id or file.dedup_state != "duplicate":
            file.dedup_state = "duplicate"
            file.duplicate_of_id = keeper.id
            session.add(file)
            marked += 1
    session.commit()
    return {"groups": len(first_by_hash), "marked": marked, "cleared": cleared}


def groups(session: Session) -> list[dict]:
    files = session.execute(
        select(File).where(File.dedup_state == "duplicate", File.duplicate_of_id.is_not(None))
    ).scalars().all()
    buckets: dict[int, list[File]] = defaultdict(list)
    for file in files:
        buckets[file.duplicate_of_id].append(file)

    result = []
    for keep_id, dupes in buckets.items():
        keeper = session.get(File, keep_id)
        if keeper is None:
            continue
        result.append(
            {
                "keep": _brief(keeper),
                "duplicates": [_brief(d) for d in dupes],
                "size": keeper.size,
                "wasted": keeper.size * len(dupes),
            }
        )
    result.sort(key=lambda item: item["wasted"], reverse=True)
    return result


def _brief(file: File) -> dict:
    return {
        "id": file.id,
        "path": file.path,
        "size": file.size,
        "sha256": file.sha256,
        "dedup_state": file.dedup_state,
    }


def set_state(session: Session, file: File, state: str) -> File:
    if state not in {"none", "duplicate", "keep", "moved"}:
        raise ValueError(f"未知状态: {state}")
    file.dedup_state = state
    session.commit()
    return file


def quarantine(session: Session, file: File) -> File:
    settings = get_settings()
    source = storage.resolve(file.path)
    if not source.exists():
        raise FileNotFoundError(file.path)
    target = settings.dupes_dir / f"{file.id}-{source.name}"
    target.parent.mkdir(parents=True, exist_ok=True)
    storage.move(source, target, force_hash=True)
    file.path = storage.to_rel(target)
    file.dedup_state = "moved"
    session.commit()
    return file


def quarantine_duplicates(session: Session, limit: int = 500) -> int:
    files = session.execute(
        select(File).where(File.dedup_state == "duplicate").limit(limit)
    ).scalars().all()
    moved = 0
    for file in files:
        try:
            quarantine(session, file)
            moved += 1
        except Exception:  # noqa: BLE001 - 单个失败不影响其它
            session.rollback()
    return moved