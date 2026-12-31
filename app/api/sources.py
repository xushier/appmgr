"""来源、存储状态与扫描触发（设计 §8.4）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Source, User, utcnow
from ..schemas import ScanIn, SourceIn, SourcePatch
from ..services import fsmonitor, storage
from ..services.jobs import enqueue
from .deps import get_current_user, get_session, require_perm
from .serializers import source_out

router = APIRouter(tags=["sources"])


@router.get("/sources")
def list_sources(
    _: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    sources = session.execute(select(Source).order_by(Source.id)).scalars().all()
    pending = fsmonitor.pending_by_source()
    items = []
    for source in sources:
        data = source_out(source, storage.sync_scope(source.path))
        data["pending_candidates"] = pending.get(source.id, 0)
        items.append(data)
    return {
        "items": items,
        "mount_root": str(get_settings().mount_root),
        "trash_in_sync_scope": storage.sync_scope(".").get("Z", False) and storage.sync_scope(".").get("inbox", False),
    }


@router.post("/sources", status_code=status.HTTP_201_CREATED)
def create_source(
    payload: SourceIn,
    _: User = Depends(require_perm("organize", "manage_settings")),
    session: Session = Depends(get_session),
) -> dict:
    try:
        path = storage.validate_source_path(payload.path)
    except (ValueError, storage.PathEscape) as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=f"source_path_invalid: {exc}") from exc

    source = Source(
        name=payload.name,
        path=path,
        auto_rename=payload.auto_rename,
        auto_organize=payload.auto_organize,
        confidence_threshold=payload.confidence_threshold,
        category_filters=payload.category_filters,
        auto_scan=payload.auto_scan,
        scan_interval_minutes=payload.scan_interval_minutes,
        watch_enabled=payload.watch_enabled,
        stability_seconds=payload.stability_seconds,
        is_active=True,
    )
    session.add(source)
    session.flush()
    for other in session.execute(select(Source).where(Source.id != source.id)).scalars():
        other.is_active = False
    session.commit()
    return source_out(source, storage.sync_scope(source.path))


@router.patch("/sources/{source_id}")
def patch_source(
    source_id: int,
    payload: SourcePatch,
    _: User = Depends(require_perm("organize", "manage_settings")),
    session: Session = Depends(get_session),
) -> dict:
    source = session.get(Source, source_id)
    if source is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="来源不存在")
    data = payload.model_dump(exclude_unset=True)
    if "path" in data and data["path"] is not None:
        try:
            data["path"] = storage.validate_source_path(data["path"])
        except (ValueError, storage.PathEscape) as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=f"source_path_invalid: {exc}") from exc
    if data.get("is_active"):
        for other in session.execute(select(Source).where(Source.id != source.id)).scalars():
            other.is_active = False
    for key, value in data.items():
        setattr(source, key, value)
    session.commit()
    return source_out(source, storage.sync_scope(source.path))


@router.delete("/sources/{source_id}")
def delete_source(
    source_id: int,
    _: User = Depends(require_perm("manage_settings")),
    session: Session = Depends(get_session),
) -> dict:
    source = session.get(Source, source_id)
    if source is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="来源不存在")
    session.delete(source)
    session.commit()
    return {"ok": True}


@router.post("/sources/import-library", status_code=status.HTTP_202_ACCEPTED)
def import_library(
    force: bool = False,
    _: User = Depends(require_perm("manage_settings")),
    session: Session = Depends(get_session),
):
    source = session.execute(select(Source).where(Source.is_active.is_(True))).scalars().first()
    if source is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="没有启用的来源")
    if source.z_imported_at and not force:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="已执行过 Z 导入；如需补录追加 ?force=true")
    job = enqueue(session, "import_library", {"source_id": source.id, "force": force})
    session.commit()
    return {"job_id": job.id, "force": force}


@router.get("/storage/status")
def storage_status(
    _: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    settings = get_settings()
    from .auth import _schema_revision

    return {
        "mount_root": str(settings.mount_root),
        "layout": {
            "inbox": str(settings.inbox_dir),
            "library": str(settings.library_dir),
            "internal": str(settings.internal_dir),
            "db": str(settings.db_dir),
            "tmp": str(settings.tmp_dir),
            "icons": str(settings.icons_dir),
            "meta": str(settings.meta_dir),
        },
        "writable": storage.writable(),
        "mount_writable": storage.mount_writable(),
        "disk": storage.disk_usage(),
        "sync_scope": storage.sync_scope("."),
        "trash_mode": "hardlink" if storage.probe_hardlink() else "move",
        "schema_revision": _schema_revision(session),
    }


@router.post("/scan", status_code=status.HTTP_202_ACCEPTED)
def trigger_scan(
    payload: ScanIn,
    user: User = Depends(require_perm("organize", "manage_settings")),
    session: Session = Depends(get_session),
):
    if payload.target == "inbox":
        job = enqueue(session, "scan_inbox", {"trigger": "manual"}, created_by=user.id)
    elif payload.target == "library":
        job = enqueue(session, "reconcile_library", {"trigger": "manual"}, created_by=user.id)
    elif payload.target in {"source", "source_id"}:
        source_id = payload.source_id
        if source_id is None:
            active = session.execute(select(Source).where(Source.is_active.is_(True))).scalars().first()
            source_id = active.id if active else None
        if source_id is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="没有可用来源")
        job = enqueue(session, "scan_source", {"source_id": source_id}, created_by=user.id)
    else:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="未知 target")
    session.commit()
    return {"job_id": job.id, "queued_at": utcnow()}