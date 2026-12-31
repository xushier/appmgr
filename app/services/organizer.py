"""整理/重命名的两阶段实现（设计 §6.3）。

不依赖运行时回滚：先把意图写进 operations 并提交，磁盘动作完成后再落库；
任何中断点都由 `reconcile.sweep()` 收敛成 done 或 compensated。
"""

from __future__ import annotations

import datetime as dt
import logging
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import App, Artifact, File, Operation, utcnow
from . import naming, storage

log = logging.getLogger(__name__)


def _rel(path: Path) -> str:
    return storage.to_rel(path)


def plan(
    app: App,
    artifact: Artifact,
    file: File | None,
    *,
    ext: str | None = None,
    session: Session | None = None,
    filename_templates: dict[str, str] | None = None,
    dir_templates: dict[str, str] | None = None,
    app_root_template: str | None = None,
) -> tuple[str, str]:
    """计算 (目标目录, 目标文件名)，不触碰磁盘。

    模板优先取设置里的值，缺省回落到代码内置默认值。
    """
    version_label = artifact.version_label
    context = naming.build_context(
        app_name=app.name,
        developer=app.developer,
        app_group=app.app_group,
        version=version_label,
        platform=artifact.platform,
        arch=artifact.arch,
        item_name=artifact.item_name,
        category=artifact.category,
        credit=artifact.credit,
        origin=artifact.origin,
        variant=artifact.variant,
        note=artifact.note,
        ext=ext if ext is not None else (file.ext if file else ""),
    )
    taken = {
        row[0]
        for row in session.execute(select(App.target_dir).where(App.target_dir.is_not(None)))
    } if session is not None else set()
    app_root = app.target_dir or naming.app_root(
        app.name,
        app.app_group,
        app.developer,
        taken,
        template=app_root_template,
    )
    directory = naming.build_dir(
        artifact.category,
        app_root,
        context,
        template=(dir_templates or {}).get(artifact.category),
    )
    filename = naming.build_filename(
        artifact.category,
        context,
        template=(filename_templates or {}).get(artifact.category),
    )
    return directory, filename


def stage(
    session: Session,
    *,
    action: str,
    target_type: str,
    target_id: int | None,
    before: dict[str, Any],
    after: dict[str, Any],
    job_id: int | None = None,
    actor_id: int | None = None,
) -> Operation:
    """阶段 1：记账并提交。"""
    op = Operation(
        action=action,
        target_type=target_type,
        target_id=target_id,
        before=before,
        after=after,
        status="started",
        job_id=job_id,
        actor_id=actor_id,
    )
    session.add(op)
    session.commit()
    return op


def perform(session: Session, op: Operation, *, hardlink: bool = False) -> str:
    """阶段 2：磁盘动作。失败则标记 failed 并抛出。"""
    src = storage.resolve(op.before.get("path", ""))
    dst = storage.resolve(op.after.get("path", ""))
    try:
        if hardlink:
            mode = storage.link_or_move(src, dst)
        else:
            info = storage.move(src, dst, force_hash=True)
            mode = info["mode"]
            if info.get("sha256"):
                op.before["sha256"] = info["sha256"]
        op.message = f"mode={mode}"
        session.commit()
        return mode
    except Exception as exc:  # noqa: BLE001
        op.status = "failed"
        op.message = f"{type(exc).__name__}: {exc}"
        op.finished_at = utcnow()
        session.commit()
        raise


def complete(session: Session, op: Operation) -> None:
    """阶段 3：落库并提交（幂等，reconcile 也会调用）。"""
    after = op.after or {}
    file_id = after.get("file_id")
    if file_id:
        file = session.get(File, file_id)
        if file is not None:
            file.path = after["path"]
            file.missing_at = None
    artifact_id = after.get("artifact_id")
    if artifact_id:
        artifact = session.get(Artifact, artifact_id)
        if artifact is not None:
            artifact.display_name = Path(after["path"]).name
            artifact.naming_dirty = False
            if after.get("artifact_status"):
                artifact.status = after["artifact_status"]
    op.status = "done"
    op.finished_at = utcnow()
    session.commit()


def compensate(session: Session, op: Operation, reason: str = "") -> None:
    """补偿：目标不存在而源存在时视为未移动，仅清理残留。"""
    try:
        after_path = storage.resolve(op.after.get("path", ""))
        if after_path.exists():
            after_path.unlink()
    except Exception:  # noqa: BLE001 - 补偿失败保留 started 给人工
        pass
    op.status = "compensated"
    op.message = reason or "compensated"
    op.finished_at = utcnow()
    session.commit()


def apply(
    session: Session,
    *,
    artifact: Artifact,
    app: App,
    file: File | None,
    action: str,
    job_id: int | None = None,
    actor_id: int | None = None,
    organize: bool = False,
    hardlink: bool = False,
    force_target: str | None = None,
    templates: dict[str, Any] | None = None,
) -> Operation:
    """执行一次重命名/整理，返回已完成（或已失败）的 operation。"""
    if file is None:
        raise ValueError("该产物没有关联文件")
    src_rel = file.path
    src_abs = storage.resolve(src_rel)
    if organize:
        directory, filename = plan(
            app,
            artifact,
            file,
            session=session,
            filename_templates=(templates or {}).get("filename_templates"),
            dir_templates=(templates or {}).get("dir_templates"),
            app_root_template=(templates or {}).get("app_root_template"),
        )
        target_dir = storage.resolve(directory)
        if not target_dir.exists():
            target_dir.mkdir(parents=True, exist_ok=True)
        target_abs = target_dir / filename
        # 已经就在目标位置（重复点「整理」）时不能走 unique_target，
        # 否则会把文件名改成 "xxx (2).exe"，每点一次多一个副本。
        if _rel(target_abs) == src_rel:
            target_abs = src_abs
        else:
            if target_abs.exists():
                target_abs = storage.unique_target(target_abs)
        dst_rel = _rel(target_abs)
    elif force_target:
        dst_rel = force_target
    else:
        extension = f".{file.ext.lstrip('.')}" if file.ext else ""
        directory, filename = plan(
            app,
            artifact,
            file,
            ext=file.ext,
            session=session,
            filename_templates=(templates or {}).get("filename_templates"),
            dir_templates=(templates or {}).get("dir_templates"),
            app_root_template=(templates or {}).get("app_root_template"),
        )
        parent = storage.resolve(Path(src_rel).parent.as_posix())
        target_abs = parent / filename
        if _rel(target_abs) == src_rel:
            target_abs = src_abs
        elif target_abs.exists():
            target_abs = storage.unique_target(target_abs)
        dst_rel = _rel(target_abs)
        _ = extension

    before = {
        "path": src_rel,
        "file_id": file.id,
        "artifact_id": artifact.id,
        "size": file.size,
        "sha256": file.sha256,
    }
    after = {
        "path": dst_rel,
        "file_id": file.id,
        "artifact_id": artifact.id,
    }
    op = stage(
        session,
        action=action,
        target_type="artifact",
        target_id=artifact.id,
        before=before,
        after=after,
        job_id=job_id,
        actor_id=actor_id,
    )
    if dst_rel == src_rel:
        # 原地不动：只把命名标记清掉，别做无谓的“移动”
        op.status = "done"
        op.message = "noop: 已经在目标位置"
        op.finished_at = utcnow()
        session.commit()
        complete(session, op)
        return op
    perform(session, op, hardlink=hardlink)
    complete(session, op)
    return op


def elapsed(op: Operation) -> dt.timedelta:
    end = op.finished_at or utcnow()
    return end - op.created_at