"""产物操作：详情、下载、重命名、整理、AI、删除、批量（设计 §8.2）。"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import App, AppTag, Artifact, File, Tag, User
from ..schemas import ArtifactCreate, ArtifactPatch, BatchIn
from ..security import permissions_for
from ..services import ai, organizer, settings_service, storage, trash
from ..services.jobs import enqueue
from .deps import get_current_user, get_session, is_visible, require_perm
from .download import range_response
from .serializers import artifact_out

router = APIRouter(tags=["artifacts"])

def _artifact_or_404(session: Session, user: User, artifact_id: int) -> Artifact:
    artifact = session.get(Artifact, artifact_id)
    if artifact is None or not is_visible(session, user, artifact.app_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="产物不存在")
    return artifact


def _file_of(session: Session, artifact: Artifact) -> File | None:
    return session.get(File, artifact.file_id) if artifact.file_id else None


@router.get("/artifacts/{artifact_id}")
def get_artifact(
    artifact_id: int,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    artifact = _artifact_or_404(session, user, artifact_id)
    return artifact_out(artifact, _file_of(session, artifact))


@router.post("/artifacts", status_code=status.HTTP_201_CREATED)
def create_artifact(
    payload: ArtifactCreate,
    user: User = Depends(require_perm("edit")),
    session: Session = Depends(get_session),
) -> dict:
    if session.get(App, payload.app_id) is None or not is_visible(session, user, payload.app_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="应用不存在")
    artifact = Artifact(
        app_id=payload.app_id,
        entry_type="link",
        category=payload.category,
        platform=payload.platform,
        arch=payload.arch,
        item_name=payload.item_name,
        version_label=payload.version_label,
        note=payload.note,
        source_url=payload.source_url,
        recognized_by="manual",
        confidence=1.0,
        status="active",
        display_name=payload.source_url.rsplit("/", 1)[-1][:200],
    )
    session.add(artifact)
    app = session.get(App, payload.app_id)
    app.artifact_count += 1
    session.commit()
    return artifact_out(artifact)


@router.patch("/artifacts/{artifact_id}")
def patch_artifact(
    artifact_id: int,
    payload: ArtifactPatch,
    user: User = Depends(require_perm("edit")),
    session: Session = Depends(get_session),
) -> dict:
    artifact = _artifact_or_404(session, user, artifact_id)
    data = payload.model_dump(exclude_unset=True)
    metadata = data.pop("metadata", None)
    for key, value in data.items():
        setattr(artifact, key, value)
    if metadata is not None:
        artifact.artifact_metadata = metadata
    artifact.naming_dirty = True
    session.commit()
    return artifact_out(artifact, _file_of(session, artifact))


@router.post("/artifacts/{artifact_id}/naming-preview")
def naming_preview(
    artifact_id: int,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    artifact = _artifact_or_404(session, user, artifact_id)
    app = session.get(App, artifact.app_id)
    file = _file_of(session, artifact)
    naming_settings = settings_service.get_group(session, "naming")
    directory, filename = organizer.plan(
        app,
        artifact,
        file,
        session=session,
        filename_templates=naming_settings.get("filename_templates"),
        dir_templates=naming_settings.get("dir_templates"),
        app_root_template=naming_settings.get("app_root_template"),
    )
    return {
        "directory": directory,
        "filename": filename,
        "display_name": artifact.display_name,
        "naming_dirty": artifact.naming_dirty,
    }


@router.post("/artifacts/{artifact_id}/rename", status_code=status.HTTP_202_ACCEPTED)
def rename_artifact(
    artifact_id: int,
    user: User = Depends(require_perm("rename", "organize")),
    session: Session = Depends(get_session),
) -> dict:
    artifact = _artifact_or_404(session, user, artifact_id)
    if artifact.entry_type != "file" or artifact.file_id is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="外链产物没有文件可重命名")
    if artifact.status == "trashed":
        raise HTTPException(status.HTTP_409_CONFLICT, detail="已在回收站，先恢复再重命名")
    job = enqueue(session, "rename_artifact", {"artifact_id": artifact.id, "actor_id": user.id}, created_by=user.id)
    session.commit()
    return {"job_id": job.id}


@router.post("/artifacts/{artifact_id}/organize", status_code=status.HTTP_202_ACCEPTED)
def organize_artifact(
    artifact_id: int,
    user: User = Depends(require_perm("organize")),
    session: Session = Depends(get_session),
) -> dict:
    artifact = _artifact_or_404(session, user, artifact_id)
    if artifact.entry_type != "file" or artifact.file_id is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="外链产物没有文件可整理")
    if artifact.status == "trashed":
        raise HTTPException(status.HTTP_409_CONFLICT, detail="已在回收站，先恢复再整理")
    if not storage.mount_writable():
        raise HTTPException(status.HTTP_409_CONFLICT, detail="storage_readonly: 挂载目录不可写")
    job = enqueue(session, "organize_artifact", {"artifact_id": artifact.id, "actor_id": user.id}, created_by=user.id)
    session.commit()
    return {"job_id": job.id}


@router.post("/artifacts/{artifact_id}/ai-recognize")
def ai_recognize(
    artifact_id: int,
    user: User = Depends(require_perm("edit")),
    session: Session = Depends(get_session),
) -> dict:
    artifact = _artifact_or_404(session, user, artifact_id)
    config = settings_service.ai_config(session)
    if not config.get("enabled"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="AI 未启用")
    file = _file_of(session, artifact)
    app = session.get(App, artifact.app_id)
    tags: list[str] = []
    if app is not None:
        tags = sorted(
            session.execute(
                select(Tag.name).join(AppTag, AppTag.tag_id == Tag.id).where(AppTag.app_id == app.id)
            ).scalars()
        )
    meta = {
        "app": app.name if app else None,
        "developer": app.developer if app else None,
        "category": app.app_group if app else None,
        "tags": tags,
        "artifact": artifact.display_name,
        "file": file.path if file else None,
    }
    try:
        suggestion = ai.recognize(config, meta)
    except ai.TargetBlocked as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=f"ai_target_blocked: {exc}") from exc
    except ai.AITimeout as exc:
        raise HTTPException(status.HTTP_504_GATEWAY_TIMEOUT, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=f"ai_unreachable: {exc}") from exc
    return {"suggestion": suggestion, "applied": False}


@router.delete("/artifacts/{artifact_id}")
def delete_artifact(
    artifact_id: int,
    user: User = Depends(require_perm("delete")),
    session: Session = Depends(get_session),
) -> dict:
    artifact = _artifact_or_404(session, user, artifact_id)
    if artifact.status == "trashed":
        raise HTTPException(status.HTTP_409_CONFLICT, detail="已在回收站")
    try:
        op = trash.trash_artifact(session, artifact, actor_id=user.id)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    app = session.get(App, artifact.app_id)
    from ..services import scanner

    scanner.recompute_app_aggregates(session, app)
    session.commit()
    return {"ok": True, "operation_id": op.id, "trash_path": op.after["path"]}


@router.get("/artifacts/{artifact_id}/download")
def download_artifact(
    artifact_id: int,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
    range_header: str | None = Header(default=None, alias="Range"),
):
    artifact = _artifact_or_404(session, user, artifact_id)
    if artifact.entry_type != "file" or artifact.file_id is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="外链产物请直接访问 source_url")
    if artifact.status == "trashed":
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="文件在回收站中")
    file = _file_of(session, artifact)
    if file is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="文件记录缺失")
    try:
        path = storage.resolve(file.path)
    except storage.PathEscape as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=f"path_escape: {exc}") from exc
    if not path.exists():
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="文件已不存在")
    return range_response(path, Path(file.path).name, range_header)


@router.post("/apps/batch", status_code=status.HTTP_202_ACCEPTED)
def batch(
    payload: BatchIn,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    if payload.action not in {"rename", "organize", "delete", "tag"}:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="不支持的批量动作")
    if payload.action == "tag" and not payload.tag:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="缺少标签名")

    allowed = {
        "rename": {"rename", "organize"},
        "organize": {"organize"},
        "delete": {"delete"},
        "tag": {"edit"},
    }
    if user.role != "admin" and not (allowed[payload.action] & permissions_for(user)):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="没有权限执行此操作")

    job_ids: list[int] = []
    if payload.action == "tag":
        for artifact in payload.artifact_ids:
            artifact_row = session.get(Artifact, artifact)
            if artifact_row is None or not is_visible(session, user, artifact_row.app_id):
                continue
            tag = session.execute(select(Tag).where(Tag.name == payload.tag)).scalars().first()
            if tag is None:
                tag = Tag(name=payload.tag)
                session.add(tag)
                session.flush()
            exists = session.execute(
                select(AppTag).where(AppTag.app_id == artifact_row.app_id, AppTag.tag_id == tag.id)
            ).scalars().first()
            if exists is None:
                session.add(AppTag(app_id=artifact_row.app_id, tag_id=tag.id))
        session.commit()
        return {"job_ids": [], "tagged": len(payload.artifact_ids)}

    for artifact_id in payload.artifact_ids:
        artifact_row = session.get(Artifact, artifact_id)
        if artifact_row is None or not is_visible(session, user, artifact_row.app_id):
            continue
        if payload.action == "delete":
            try:
                trash.trash_artifact(session, artifact_row, actor_id=user.id)
            except ValueError:
                session.rollback()
            continue
        if artifact_row.status == "trashed":
            continue
        job_type = "organize_artifact" if payload.action == "organize" else "rename_artifact"
        job = enqueue(session, job_type, {"artifact_id": artifact_id, "actor_id": user.id}, created_by=user.id)
        job_ids.append(job.id)
    session.commit()
    return {"job_ids": job_ids, "queued": len(job_ids)}
