"""回收站、标签、重复文件、链接监控、系统工具（设计 §8.5 / §8.8）。"""

from __future__ import annotations

import io
import json
import zipfile

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import App, AppTag, Artifact, File, LinkWatch, LinkWatchEvent, Tag, User
from ..schemas import LinkIn, TagIn
from ..services import dedup, logbuffer, settings_service, storage, trash, watcher
from .deps import get_current_user, get_session, require_admin, require_perm
from .serializers import artifact_out, file_out, iso

router = APIRouter()


# ---------- 回收站 ----------


@router.get("/trash")
def list_trash(
    _: User = Depends(require_perm("delete")),
    session: Session = Depends(get_session),
) -> dict:
    settings = get_settings()
    artifacts = session.execute(
        select(Artifact).where(Artifact.status == "trashed").order_by(Artifact.updated_at.desc())
    ).scalars().all()
    rows = []
    from datetime import timedelta

    from ..models import utcnow

    for artifact in artifacts:
        file = session.get(File, artifact.file_id) if artifact.file_id else None
        app = session.get(App, artifact.app_id)
        remaining = None
        if artifact.updated_at:
            # 剩余天数要相对「现在」算，之前写成相对 updated_at，永远显示整 30 天
            deadline = artifact.updated_at + timedelta(days=settings.trash_retention_days)
            remaining = max((deadline - utcnow()).days, 0)
        rows.append({**artifact_out(artifact, file), "app_name": app.name if app else None, "retention_days_left": remaining})
    return {"items": rows, "retention_days": settings.trash_retention_days}


@router.post("/trash/{artifact_id}/restore")
def restore(
    artifact_id: int,
    user: User = Depends(require_perm("delete")),
    session: Session = Depends(get_session),
) -> dict:
    artifact = session.get(Artifact, artifact_id)
    if artifact is None or artifact.status != "trashed":
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="回收站条目不存在")
    try:
        op = trash.restore_artifact(session, artifact, actor_id=user.id)
    except FileNotFoundError as exc:
        raise HTTPException(status.HTTP_410_GONE, detail=str(exc)) from exc
    return {"ok": True, "path": op.after["path"]}


@router.delete("/trash/{artifact_id}")
def purge(
    artifact_id: int,
    user: User = Depends(require_admin),
    session: Session = Depends(get_session),
) -> dict:
    artifact = session.get(Artifact, artifact_id)
    if artifact is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="记录不存在")
    if artifact.status != "trashed":
        # 彻底删除只能作用于回收站里的条目；否则会绕过“先入回收站”的保护
        raise HTTPException(status.HTTP_409_CONFLICT, detail="只能彻底删除回收站中的条目")
    trash.purge_artifact(session, artifact, actor_id=user.id)
    return {"ok": True, "purged": artifact_id}


# ---------- 标签 ----------


@router.get("/tags")
def list_tags(_: User = Depends(get_current_user), session: Session = Depends(get_session)) -> dict:
    """标签列表，带被引用次数——资源库的标签筛选器直接用这个排序。"""
    from sqlalchemy import func

    rows = session.execute(
        select(Tag, func.count(AppTag.app_id))
        .outerjoin(AppTag, AppTag.tag_id == Tag.id)
        .group_by(Tag.id)
        .order_by(func.count(AppTag.app_id).desc(), Tag.name)
    ).all()
    return {
        "items": [
            {"id": tag.id, "name": tag.name, "color": tag.color, "count": count}
            for tag, count in rows
        ]
    }


@router.post("/tags", status_code=status.HTTP_201_CREATED)
def create_tag(
    payload: TagIn,
    _: User = Depends(require_perm("edit")),
    session: Session = Depends(get_session),
) -> dict:
    existing = session.execute(select(Tag).where(Tag.name == payload.name)).scalars().first()
    if existing is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="标签已存在")
    tag = Tag(name=payload.name, color=payload.color)
    session.add(tag)
    session.commit()
    return {"id": tag.id, "name": tag.name, "color": tag.color}


@router.patch("/tags/{tag_id}")
def patch_tag(
    tag_id: int,
    payload: TagIn,
    _: User = Depends(require_perm("edit")),
    session: Session = Depends(get_session),
) -> dict:
    tag = session.get(Tag, tag_id)
    if tag is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="标签不存在")
    tag.name = payload.name
    if payload.color is not None:
        tag.color = payload.color
    session.commit()
    return {"id": tag.id, "name": tag.name, "color": tag.color}


@router.delete("/tags/{tag_id}")
def delete_tag(
    tag_id: int,
    _: User = Depends(require_perm("edit")),
    session: Session = Depends(get_session),
) -> dict:
    tag = session.get(Tag, tag_id)
    if tag is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="标签不存在")
    session.query(AppTag).filter(AppTag.tag_id == tag.id).delete()
    session.delete(tag)
    session.commit()
    return {"ok": True}


# ---------- 重复文件 ----------


@router.get("/files/duplicates")
def list_duplicates(_: User = Depends(require_perm("delete")), session: Session = Depends(get_session)) -> dict:
    groups = dedup.groups(session)
    total = sum(group["wasted"] for group in groups)
    return {"items": groups, "total": len(groups), "wasted": total}


@router.post("/files/dedup/scan", status_code=status.HTTP_202_ACCEPTED)
def start_dedup_scan(user: User = Depends(require_perm("delete")), session: Session = Depends(get_session)) -> dict:
    """入队全量检测：给缺哈希的文件补哈希，再按 sha256 重算重复组。"""
    from ..services.jobs import enqueue

    job = enqueue(session, "dedup_scan", {"trigger": "manual"}, created_by=user.id)
    session.commit()
    return {"job_id": job.id}


@router.post("/files/{file_id}/dedup")
def dedup_action(
    file_id: int,
    action: str,
    _: User = Depends(require_perm("delete")),
    session: Session = Depends(get_session),
) -> dict:
    file = session.get(File, file_id)
    if file is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="文件不存在")
    if action == "keep":
        return file_out(dedup.set_state(session, file, "keep"))
    if action == "quarantine":
        return file_out(dedup.quarantine(session, file))
    if action == "purge":
        try:
            dedup.quarantine(session, file)
        except FileNotFoundError as exc:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        file.dedup_state = "moved"
        session.commit()
        return file_out(file)
    raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="未知动作，可选 keep/quarantine/purge")


# ---------- 链接监控 ----------


@router.get("/links")
def list_links(_: User = Depends(require_perm("manage_links")), session: Session = Depends(get_session)) -> dict:
    watches = session.execute(select(LinkWatch).order_by(LinkWatch.id)).scalars().all()
    return {
        "items": [
            {
                "id": w.id,
                "app_id": w.app_id,
                "name": w.name,
                "url": w.url,
                "mode": w.mode,
                "enabled": w.enabled,
                "interval_minutes": w.interval_minutes,
                "last_checked_at": iso(w.last_checked_at),
                "last_version": w.last_version,
            }
            for w in watches
        ]
    }


@router.post("/links", status_code=status.HTTP_201_CREATED)
def create_link(
    payload: LinkIn,
    _: User = Depends(require_perm("manage_links")),
    session: Session = Depends(get_session),
) -> dict:
    if session.get(App, payload.app_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="应用不存在")
    watch = LinkWatch(**payload.model_dump())
    session.add(watch)
    session.commit()
    return {"id": watch.id, "name": watch.name}


@router.patch("/links/{watch_id}")
def patch_link(
    watch_id: int,
    payload: dict,
    _: User = Depends(require_perm("manage_links")),
    session: Session = Depends(get_session),
) -> dict:
    watch = session.get(LinkWatch, watch_id)
    if watch is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="监控不存在")
    for key in ("name", "url", "mode", "enabled", "interval_minutes", "headers", "json_path_version", "json_path_url"):
        if key in payload:
            setattr(watch, key, payload[key])
    session.commit()
    return {"ok": True}


@router.delete("/links/{watch_id}")
def delete_link(
    watch_id: int,
    _: User = Depends(require_perm("manage_links")),
    session: Session = Depends(get_session),
) -> dict:
    watch = session.get(LinkWatch, watch_id)
    if watch is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="监控不存在")
    session.delete(watch)
    session.commit()
    return {"ok": True}


@router.post("/links/{watch_id}/check")
def check_link(
    watch_id: int,
    force_download: bool = False,
    _: User = Depends(require_perm("manage_links")),
    session: Session = Depends(get_session),
) -> dict:
    watch = session.get(LinkWatch, watch_id)
    if watch is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="监控不存在")
    outcome = watcher.check(session, watch, force_download=force_download)
    return {"result": outcome}


@router.get("/links/{watch_id}/events")
def link_events(
    watch_id: int,
    limit: int = 50,
    _: User = Depends(require_perm("manage_links")),
    session: Session = Depends(get_session),
) -> dict:
    rows = session.execute(
        select(LinkWatchEvent)
        .where(LinkWatchEvent.watch_id == watch_id)
        .order_by(LinkWatchEvent.id.desc())
        .limit(min(limit, 200))
    ).scalars().all()
    return {
        "items": [
            {
                "id": e.id,
                "version": e.version,
                "status": e.status,
                "message": e.message,
                "download_url": e.download_url,
                "created_at": iso(e.created_at),
            }
            for e in rows
        ]
    }


# ---------- 系统 ----------


@router.get("/system/logs")
def system_logs(
    limit: int = Query(default=200, ge=1, le=800),
    level: str | None = Query(default=None),
    after: int | None = Query(default=None, ge=0),
    _: User = Depends(require_admin),
) -> dict:
    """系统日志（进程内环形缓冲，不是磁盘日志文件）。"""
    return {
        "items": logbuffer.recent(limit=limit, level=level, after=after),
        "sequence": logbuffer.sequence(),
    }


@router.get("/system/health")
def health(session: Session = Depends(get_session)) -> dict:
    settings = get_settings()
    from sqlalchemy import text

    try:
        session.execute(text("SELECT 1"))
        db_ok = True
    except Exception:  # noqa: BLE001
        db_ok = False
    return {
        "ok": db_ok,
        "mount_writable": storage.mount_writable(),
        "worker_enabled": settings.worker_enabled,
        "env": settings.env,
    }


@router.get("/system/backup")
def backup(_: User = Depends(require_admin), session: Session = Depends(get_session)):
    """下载备份包：settings.json + 数据库快照 + 图标。

    SQLite 用 sqlite3 的在线备份 API 拿一致性快照——之前直接 archive.write(db 文件)，
    库是 WAL 模式，未 checkpoint 的事务不在 .db 里，拷出来的库可能是坏的。
    """
    import tempfile

    settings = get_settings()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        groups = settings_service.all_groups(session, mask=True)
        archive.writestr("settings.json", json.dumps(groups, ensure_ascii=False, indent=2))
        if settings.db_url.startswith("sqlite"):
            from sqlalchemy.engine import make_url

            db_file = Path(make_url(settings.db_url).database or "")
            if db_file.exists():
                import sqlite3

                with tempfile.TemporaryDirectory() as tmp:
                    snapshot = Path(tmp) / "appmanager.db"
                    src = sqlite3.connect(str(db_file))
                    dst = sqlite3.connect(str(snapshot))
                    try:
                        src.backup(dst)
                    finally:
                        dst.close()
                        src.close()
                    archive.write(snapshot, "appmanager.db")
        icons = settings.icons_dir
        if icons.exists():
            for path in icons.rglob("*"):
                if path.is_file():
                    archive.write(path, f"icons/{path.relative_to(icons).as_posix()}")
    buffer.seek(0)
    return StreamingResponse(
        buffer,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="appmanager-backup.zip"'},
    )