"""响应序列化。"""

from __future__ import annotations

from typing import Any

from ..models import App, Artifact, File, Job, Operation, ShareLink, Source, User
from ..security import normalize_permissions, permissions_for


CATEGORY_LABELS = {
    "official_installer": "官方安装包",
    "official_portable": "官方绿色版",
    "third_party_portable": "第三方绿色版",
    "cracked": "破解版",
    "plugin": "插件",
    "skin": "皮肤",
    "auxiliary": "辅助工具",
    "other": "其他",
}


def iso(value) -> str | None:
    return value.isoformat() + "Z" if value else None


def user_out(user: User) -> dict[str, Any]:
    return {
        "id": user.id,
        "username": user.username,
        "role": user.role,
        "permissions": normalize_permissions(user.permissions),
        "effective_permissions": sorted(permissions_for(user)),
        "is_active": user.is_active,
        "created_at": iso(user.created_at),
        "last_login_at": iso(user.last_login_at),
    }


def source_out(source: Source, scope: dict[str, bool] | None = None) -> dict[str, Any]:
    return {
        "id": source.id,
        "name": source.name,
        "path": source.path,
        "is_active": source.is_active,
        "auto_rename": source.auto_rename,
        "auto_organize": source.auto_organize,
        "confidence_threshold": source.confidence_threshold,
        "category_filters": source.category_filters or [],
        "auto_scan": source.auto_scan,
        "scan_interval_minutes": source.scan_interval_minutes,
        "watch_enabled": source.watch_enabled,
        "stability_seconds": source.stability_seconds,
        "z_imported_at": iso(source.z_imported_at),
        "last_scan_at": iso(source.last_scan_at),
        "last_watch_at": iso(source.last_watch_at),
        "sync_scope": scope or {},
    }


def file_out(file: File) -> dict[str, Any]:
    return {
        "id": file.id,
        "path": file.path,
        "original_name": file.original_name,
        "ext": file.ext,
        "size": file.size,
        "mtime": file.mtime,
        "sha256": file.sha256,
        "parse_status": file.parse_status,
        "dedup_state": file.dedup_state,
        "missing": bool(file.missing_at),
    }


def artifact_out(artifact: Artifact, file: File | None = None) -> dict[str, Any]:
    return {
        "id": artifact.id,
        "app_id": artifact.app_id,
        "version_id": artifact.version_id,
        "category": artifact.category,
        "category_label": CATEGORY_LABELS.get(artifact.category, artifact.category),
        "platform": artifact.platform,
        "arch": artifact.arch,
        "item_name": artifact.item_name,
        "credit": artifact.credit,
        "origin": artifact.origin,
        "variant": artifact.variant,
        "version_label": artifact.version_label,
        "note": artifact.note,
        "source_url": artifact.source_url,
        "metadata": artifact.artifact_metadata or {},
        "confidence": artifact.confidence,
        "recognized_by": artifact.recognized_by,
        "status": artifact.status,
        "naming_dirty": artifact.naming_dirty,
        "from_inbox": artifact.from_inbox,
        "display_name": artifact.display_name,
        "entry_type": artifact.entry_type,
        "file": file_out(file) if file is not None else None,
        "created_at": iso(artifact.created_at),
        "updated_at": iso(artifact.updated_at),
    }


def app_out(app: App, *, artifacts: list[Artifact] | None = None, tags: list[str] | None = None) -> dict[str, Any]:
    data = {
        "id": app.id,
        "name": app.name,
        "sort_name": app.sort_name,
        "developer": app.developer,
        "app_group": app.app_group,
        "description": app.description,
        "note": app.note,
        "icon_path": app.icon_path,
        "latest_version_label": app.latest_version_label,
        "artifact_count": app.artifact_count,
        "total_size": app.total_size,
        "target_dir": app.target_dir,
        "tags": tags or [],
        "created_at": iso(app.created_at),
        "updated_at": iso(app.updated_at),
    }
    if artifacts is not None:
        data["artifacts"] = artifacts
    return data


def job_out(job: Job, operations: list[Operation] | None = None) -> dict[str, Any]:
    result = dict(job.result or {})
    ops = [operation_out(op) for op in (operations or [])]
    # 整理/重命名：把"之前 → 之后"提到顶层，前端不必逐层找
    before = result.get("before") or (ops[0]["before"].get("path") if ops else None)
    after = result.get("after") or (ops[0]["after"].get("path") if ops else None)
    duration_ms = None
    if job.started_at and job.finished_at:
        duration_ms = int((job.finished_at - job.started_at).total_seconds() * 1000)
    return {
        "id": job.id,
        "type": job.type,
        "status": job.status,
        "priority": job.priority,
        "progress": job.progress,
        "total": job.total,
        "error": job.error,
        "attempts": job.attempts,
        "max_attempts": job.max_attempts,
        "available_at": iso(job.available_at),
        "claimed_by": job.claimed_by,
        "payload": job.payload,
        "result": result,
        "before": before,
        "after": after,
        "operations": ops,
        "duration_ms": duration_ms,
        "created_by": job.created_by,
        "created_at": iso(job.created_at),
        "started_at": iso(job.started_at),
        "finished_at": iso(job.finished_at),
    }


def operation_out(op: Operation) -> dict[str, Any]:
    return {
        "id": op.id,
        "action": op.action,
        "target_type": op.target_type,
        "target_id": op.target_id,
        "status": op.status,
        "message": op.message,
        "before": op.before,
        "after": op.after,
        "created_at": iso(op.created_at),
        "finished_at": iso(op.finished_at),
    }


def share_out(share: ShareLink, downloaded: int = 0, url: str | None = None) -> dict[str, Any]:
    return {
        "id": share.id,
        "token": share.token,
        "artifact_id": share.artifact_id,
        "has_password": bool(share.password_hash),
        "expires_at": iso(share.expires_at),
        "max_downloads": share.max_downloads,
        "download_count": downloaded,
        "revoked_at": iso(share.revoked_at),
        "url": url,
        "created_at": iso(share.created_at),
    }