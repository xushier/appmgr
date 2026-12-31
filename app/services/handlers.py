"""内置任务处理器：把服务层接到队列上。"""

from __future__ import annotations

import datetime as dt
import logging
from pathlib import Path

from sqlalchemy import select

from ..config import get_settings
from ..models import App, Artifact, File, LinkWatch, Setting, Source, utcnow
from . import naming, organizer, parsers, reconcile, scanner, settings_service, storage, trash
from .jobs import JobContext, register

log = logging.getLogger(__name__)


@register("scan_inbox")
def handle_scan_inbox(ctx: JobContext) -> dict:
    stats = scanner.scan_inbox(ctx.session, progress_cb=lambda n: ctx.progress(n))
    if stats.get("created") or stats.get("failed"):
        log.info(
            "扫描待整理完成：新增 %s / 跳过 %s / 重复 %s / 失败 %s",
            stats.get("created"),
            stats.get("skipped"),
            stats.get("duplicate"),
            stats.get("failed"),
        )
    return {"stats": stats}


@register("scan_source")
def handle_scan_source(ctx: JobContext) -> dict:
    source_id = ctx.payload.get("source_id")
    source = ctx.session.get(Source, source_id) if source_id else None
    if source is None:
        raise ValueError(f"来源不存在: {source_id}")
    if not storage.mount_writable():
        raise storage.StorageReadOnly("挂载目录不可写，扫描已拒绝")
    stats = scanner.scan_source(ctx.session, source, progress_cb=lambda n: ctx.progress(n))
    log.info(
        "扫描来源「%s」完成：新增 %s / 跳过 %s / 重复 %s / 失败 %s",
        source.name,
        stats.get("created"),
        stats.get("skipped"),
        stats.get("duplicate"),
        stats.get("failed"),
    )
    return {"stats": stats, "source_id": source.id}


@register("reconcile_library")
def handle_reconcile(ctx: JobContext) -> dict:
    stats = reconcile.sweep(ctx.session)
    missing = reconcile.mark_missing(ctx.session)
    return {"operations": stats, "missing": missing}


@register("rename_artifact")
def handle_rename(ctx: JobContext) -> dict:
    artifact_id = ctx.payload["artifact_id"]
    artifact = ctx.session.get(Artifact, artifact_id)
    if artifact is None:
        raise ValueError(f"产物不存在: {artifact_id}")
    app = ctx.session.get(App, artifact.app_id)
    file = ctx.session.get(File, artifact.file_id) if artifact.file_id else None
    op = organizer.apply(
        ctx.session,
        artifact=artifact,
        app=app,
        file=file,
        action="rename",
        templates=settings_service.get_group(ctx.session, "naming"),
        job_id=ctx.job.id,
        actor_id=ctx.payload.get("actor_id"),
        organize=False,
    )
    return {
        "operation_id": op.id,
        "path": op.after["path"],
        "before": op.before.get("path"),
        "after": op.after.get("path"),
        "changed": op.before.get("path") != op.after.get("path"),
    }


@register("organize_artifact")
def handle_organize(ctx: JobContext) -> dict:
    artifact_id = ctx.payload["artifact_id"]
    artifact = ctx.session.get(Artifact, artifact_id)
    if artifact is None:
        raise ValueError(f"产物不存在: {artifact_id}")
    app = ctx.session.get(App, artifact.app_id)
    file = ctx.session.get(File, artifact.file_id) if artifact.file_id else None
    if not storage.mount_writable():
        raise storage.StorageReadOnly("挂载目录不可写，整理已拒绝")

    if not app.target_dir:
        taken = {
            row[0]
            for row in ctx.session.execute(select(App.target_dir).where(App.target_dir.is_not(None)))
        }
        app.target_dir = naming.app_root(app.name, app.app_group, app.developer, taken)

    op = organizer.apply(
        ctx.session,
        artifact=artifact,
        app=app,
        file=file,
        action="organize",
        templates=settings_service.get_group(ctx.session, "naming"),
        job_id=ctx.job.id,
        actor_id=ctx.payload.get("actor_id"),
        organize=True,
    )
    ctx.session.refresh(app)
    scanner.recompute_app_aggregates(ctx.session, app)
    ctx.session.commit()
    return {
        "operation_id": op.id,
        "path": op.after["path"],
        "dir": str(Path(op.after["path"]).parent),
        "before": op.before.get("path"),
        "after": op.after.get("path"),
        "moved": op.before.get("path") != op.after.get("path"),
    }


@register("purge_trash")
def handle_purge_trash(ctx: JobContext) -> dict:
    settings = get_settings()
    cutoff = utcnow() - dt.timedelta(days=settings.trash_retention_days)
    artifacts = ctx.session.execute(
        select(Artifact).where(Artifact.status == "trashed", Artifact.updated_at < cutoff)
    ).scalars().all()
    removed = 0
    for artifact in artifacts:
        try:
            trash.purge_artifact(ctx.session, artifact)
            removed += 1
        except Exception as exc:  # noqa: BLE001
            log.warning("清理回收站失败 artifact=%s: %s", artifact.id, exc)
            ctx.session.rollback()
    return {"purged": removed, "candidates": len(artifacts)}


@register("hash_file")
def handle_hash_file(ctx: JobContext) -> dict:
    """只算哈希：大文件默认不哈希，跑这个补上，然后重算重复关系。"""
    from ..models import File
    from . import dedup

    file_id = ctx.payload.get("file_id")
    file = ctx.session.get(File, file_id) if file_id else None
    if file is None:
        raise ValueError(f"文件不存在: {file_id}")
    path = storage.resolve(file.path)
    if not path.exists():
        return {"skipped": True, "reason": "文件已不存在"}

    digest = storage.file_sha256(path, limit_bytes=None)
    file.sha256 = digest
    file.size = path.stat().st_size
    ctx.session.commit()
    stats = dedup.detect_all(ctx.session)
    log.info("计算哈希完成：%s", file.path)
    return {"path": file.path, "sha256": digest, "dedup": stats}


@register("dedup_scan")
def handle_dedup_scan(ctx: JobContext) -> dict:
    """全量重复检测：先给缺哈希的文件补哈希，再重算重复关系。"""
    from sqlalchemy import select

    from ..models import Artifact, File
    from . import dedup

    rows = ctx.session.execute(
        select(File)
        .join(Artifact, Artifact.file_id == File.id)
        .where(File.sha256.is_(None), Artifact.status == "active")
    ).scalars().all()

    hashed = 0
    skipped = 0
    ctx.set_total(len(rows))
    for index, file in enumerate(rows, start=1):
        ctx.progress(index)
        if ctx.canceled:
            break
        path = storage.resolve(file.path)
        if not path.exists():
            skipped += 1
            continue
        try:
            file.sha256 = storage.file_sha256(path, limit_bytes=None)
            hashed += 1
        except OSError as exc:  # noqa: BLE001 - 单文件失败不中断
            log.warning("计算哈希失败 %s: %s", file.path, exc)
            skipped += 1
        if index % 20 == 0:
            ctx.session.commit()

    ctx.session.commit()
    stats = dedup.detect_all(ctx.session)
    log.info("重复检测完成：补哈希 %s 个，发现重复组 %s", hashed, stats["groups"])
    return {"hashed": hashed, "skipped": skipped, **stats}


@register("dedup_cleanup")
def handle_dedup_cleanup(ctx: JobContext) -> dict:
    """默认关闭；settings.dedup.auto_cleanup=true 时才把重复文件移入 dupes/。"""
    from .dedup import quarantine_duplicates

    settings_row = ctx.session.execute(select(Setting).where(Setting.key == "dedup")).scalars().first()
    enabled = bool(settings_row and (settings_row.value or {}).get("auto_cleanup"))
    if not enabled:
        return {"skipped": True, "reason": "dedup.auto_cleanup 未开启（默认关闭）"}
    moved = quarantine_duplicates(ctx.session)
    return {"moved": moved}


@register("import_library")
def handle_import_library(ctx: JobContext) -> dict:
    settings = get_settings()
    source = ctx.session.get(Source, ctx.payload.get("source_id"))
    if source is None:
        raise ValueError("来源不存在")
    force = bool(ctx.payload.get("force"))
    if source.z_imported_at and not force:
        raise ValueError("已经执行过 Z 导入；如需补录请使用 force=true")
    library = settings.library_dir
    stats = scanner.scan_directory(
        ctx.session,
        library,
        source_id=source.id,
        excludes=[settings.internal_dir],
        progress_cb=lambda n: ctx.progress(n),
    )
    source.z_imported_at = utcnow()
    ctx.session.commit()
    return {"stats": stats, "force": force}


@register("parse_file")
def handle_parse_file(ctx: JobContext) -> dict:
    file_id = ctx.payload.get("file_id")
    file = ctx.session.get(File, file_id)
    if file is None:
        raise ValueError(f"文件不存在: {file_id}")
    path = storage.resolve(file.path)
    result = parsers.parse(path, file.ext)
    file.file_metadata = {
        "product_name": result.product_name,
        "company": result.company,
        "version": result.version,
        "platform": result.platform,
        "arch": result.arch,
        "confidence": result.confidence,
        "source": result.extra.get("source"),
        "warnings": result.warnings,
    }
    file.parse_status = "parsed" if result.confidence > 0 else "failed"
    file.parsed_at = utcnow()
    ctx.session.commit()
    return {"file_id": file.id, "confidence": result.confidence}


@register("check_link")
def handle_check_link(ctx: JobContext) -> dict:
    """链接监控：按观察到的间隔入队，检查一次。"""
    from . import watcher

    watch_id = ctx.payload.get("watch_id")
    watch = ctx.session.get(LinkWatch, watch_id) if watch_id else None
    if watch is None:
        return {"skipped": True, "reason": "watch missing"}
    return watcher.check(ctx.session, watch)


@register("ai_classify")
def handle_ai_classify(ctx: JobContext) -> dict:
    """AI 自动分类：只在分类/标签空着时写，不覆盖人工已填的内容。"""
    from ..models import AppTag, Tag
    from . import ai, settings_service, taxonomy

    app_id = ctx.payload.get("app_id")
    app = ctx.session.get(App, app_id) if app_id else None
    if app is None:
        return {"skipped": True, "reason": "app missing"}
    config = settings_service.ai_config(ctx.session)
    if not config.get("enabled"):
        return {"skipped": True, "reason": "ai disabled"}

    existing = ctx.session.execute(
        select(Tag.name).join(AppTag, AppTag.tag_id == Tag.id).where(AppTag.app_id == app.id)
    ).scalars().all()
    platforms = sorted(
        {
            row[0]
            for row in ctx.session.execute(
                select(Artifact.platform).where(
                    Artifact.app_id == app.id, Artifact.status != "trashed"
                )
            ).all()
            if row[0]
        }
    )
    meta = {
        "name": app.name,
        "developer": app.developer,
        "version": app.latest_version_label,
        "platforms": platforms,
        "current_category": app.app_group,
        "existing_tags": list(existing),
    }
    try:
        result = ai.classify(
            config,
            meta,
            categories=taxonomy.known_categories(ctx.session),
            tags=taxonomy.known_tags(ctx.session),
        )
    except Exception as exc:  # noqa: BLE001 - AI 失败不影响其他任务
        raise ValueError(f"AI 分类失败: {exc}") from exc

    category = (result.get("category") or "").strip() or None
    tags = [name for name in (result.get("tags") or []) if name][:3]
    applied: list[str] = []

    # 只补空位：人工填过的分类 / 标签一律不动
    if not app.app_group and category:
        app.app_group = category
        applied.append("category")
    if not existing and tags:
        for name in tags:
            tag = ctx.session.execute(select(Tag).where(Tag.name == name)).scalars().first()
            if tag is None:
                tag = Tag(name=name)
                ctx.session.add(tag)
                ctx.session.flush()
            ctx.session.add(AppTag(app_id=app.id, tag_id=tag.id))
        applied.append("tags")
    ctx.session.commit()
    return {"app_id": app.id, "category": category, "tags": tags, "applied": applied}
