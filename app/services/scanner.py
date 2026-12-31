"""扫描与入库（设计 §4.2）。"""

from __future__ import annotations

import hashlib
import logging
import os
import re
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import App, AppTag, Artifact, File, Job, Source, Version, utcnow
from . import naming, parsers, storage

log = logging.getLogger(__name__)

# "xxx (1).exe" 这类副本排在后面，保证正本先入库成为 canonical
_COPY_SUFFIX = re.compile(r"\(\d+\)\s*$")


def _order_key(name: str) -> tuple[bool, str]:
    return (bool(_COPY_SUFFIX.search(Path(name).stem)), name.lower())


def _iter_files(base: Path, excludes: list[Path]) -> Any:
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        current = Path(dirpath)
        dirnames[:] = [
            d
            for d in dirnames
            if not d.startswith(".")
            and not (current / d).is_symlink()
            and (current / d) not in excludes
        ]
        for name in sorted(filenames, key=_order_key):
            if name.startswith(".") or name.endswith(".tmp"):
                continue
            path = current / name
            if path.is_symlink():
                continue
            if not parsers.supports(path.suffix.lstrip(".").lower()):
                continue
            yield path


def _existing(session: Session, rel: str) -> File | None:
    return session.execute(select(File).where(File.path == rel)).scalars().first()


def _normalize_icon(icon: bytes, ext: str) -> tuple[bytes, str]:
    """把 ico 转成最大尺寸的 PNG（前端渲染/取色更稳定）。没有 Pillow 就原样存。"""
    if ext.lower() not in {"ico", "icon"}:
        return icon, ext
    try:
        import io

        from PIL import Image

        with Image.open(io.BytesIO(icon)) as image:
            sizes = list(getattr(image, "info", {}).get("sizes") or [image.size])
            best = max(sizes, key=lambda item: item[0] * item[1])
            image.size = best
            buffer = io.BytesIO()
            image.convert("RGBA").save(buffer, format="PNG")
        return buffer.getvalue(), "png"
    except Exception:  # noqa: BLE001 - 转换失败就用原始 ico
        return icon, ext


MAX_ICON_BYTES = 256 * 1024
ICON_MAX_SIDE = 256


def _shrink_icon(icon: bytes, ext: str) -> tuple[bytes, str]:
    """图标只用来显示，超过 256KB 就缩到 256px——不然库里会堆满几 MB 的图。"""
    if ext.lower() != "png" or len(icon) <= MAX_ICON_BYTES:
        return icon, ext
    try:
        import io

        from PIL import Image

        with Image.open(io.BytesIO(icon)) as image:
            image = image.convert("RGBA")
            image.thumbnail((ICON_MAX_SIDE, ICON_MAX_SIDE))
            buffer = io.BytesIO()
            image.save(buffer, format="PNG", optimize=True)
        return buffer.getvalue(), "png"
    except Exception:  # noqa: BLE001
        return icon, ext


def _save_icon(icon: bytes, app_id: int, ext: str) -> str:
    icon, ext = _normalize_icon(icon, ext)
    icon, ext = _shrink_icon(icon, ext)
    settings = get_settings()
    directory = settings.icons_dir / str(app_id)
    directory.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha1(icon).hexdigest()[:16]
    suffix = ext.lstrip(".") or "ico"
    path = directory / f"{digest}.{suffix}"
    if not path.exists():
        path.write_bytes(icon)
    return path.relative_to(settings.icons_dir).as_posix()


def find_or_create_app(session: Session, name: str, developer: str | None, group: str | None) -> App:
    sort_name = naming.normalize_name(name)
    app = session.execute(select(App).where(App.sort_name == sort_name)).scalars().first()
    if app is None and developer:
        app = session.execute(
            select(App).where(func.lower(App.name) == name.lower(), App.developer == developer)
        ).scalars().first()
    if app is not None:
        # 先入库的版本可能没带厂商（比如 dmg 读不到），后来 exe 读到了就补上
        if developer and not app.developer:
            app.developer = developer
        return app
    app = App(
        name=naming.sanitize_component(name, fallback="未命名应用"),
        sort_name=sort_name,
        developer=developer,
        app_group=group,
    )
    session.add(app)
    session.flush()
    return app


def get_or_create_version(session: Session, app: App, label: str | None, channel: str = "stable") -> Version | None:
    if not label:
        return None
    label = str(label)[:64]
    version = session.execute(
        select(Version).where(Version.app_id == app.id, Version.label == label)
    ).scalars().first()
    if version is not None:
        return version
    version = Version(
        app_id=app.id,
        label=label,
        sort_key=naming.version_sort_key(label),
        channel=channel,
    )
    session.add(version)
    session.flush()
    return version


def recompute_app_aggregates(session: Session, app: App) -> None:
    rows = session.execute(
        select(func.count(Artifact.id), func.coalesce(func.sum(File.size), 0))
        .select_from(Artifact)
        .join(File, File.id == Artifact.file_id, isouter=True)
        .where(Artifact.app_id == app.id, Artifact.status != "trashed")
    ).one()
    app.artifact_count = int(rows[0] or 0)
    app.total_size = int(rows[1] or 0)

    versions = session.execute(select(Version).where(Version.app_id == app.id)).scalars().all()
    if versions:
        stable = [v for v in versions if v.channel != "beta"] or versions
        latest = max(stable, key=lambda v: v.sort_key)
        for version in versions:
            version.is_latest = version.id == latest.id
        app.latest_version_label = latest.label
    else:
        app.latest_version_label = None


def heal_missing(session: Session, file: File) -> int:
    """文件重新出现：清 missing_at 并把 missing 的产物恢复成 active。"""
    if file.missing_at is None:
        return 0
    file.missing_at = None
    restored = 0
    for artifact in session.execute(
        select(Artifact).where(Artifact.file_id == file.id, Artifact.status == "missing")
    ).scalars():
        artifact.status = "active"
        restored += 1
    session.commit()
    return restored


def ingest_file(
    session: Session,
    abs_path: Path,
    *,
    source_id: int | None = None,
    from_inbox: bool = False,
    source: Source | None = None,
) -> dict[str, Any]:
    """解析单个文件并入库；返回动作摘要。"""
    settings = get_settings()
    rel = storage.to_rel(abs_path)
    stat_result = abs_path.stat()
    existing = _existing(session, rel)

    if existing and existing.parse_status == "parsed" and existing.size == stat_result.st_size and abs(
        existing.mtime - stat_result.st_mtime
    ) < 1e-6:
        # 之前标记过 missing 的文件又出现了（size/mtime 没变）也要恢复状态，
        # 否则“文件缺失”会永远挂着。
        healed = heal_missing(session, existing)
        return {"action": "skipped", "path": rel, "healed": healed}

    file = existing or File(path=rel, original_name=abs_path.name)
    file.original_name = file.original_name or abs_path.name
    file.ext = abs_path.suffix.lstrip(".").lower()
    file.size = stat_result.st_size
    file.mtime = stat_result.st_mtime
    if source_id:
        file.source_id = source_id
    session.add(file)
    session.flush()

    limit = settings.sync_hash_limit_mb * 1024 * 1024
    file.sha256 = storage.file_sha256(abs_path, limit_bytes=limit)

    result = parsers.parse(abs_path, file.ext)
    file.parse_status = "parsed" if result.confidence > 0 else "skipped"
    file.parse_error = "; ".join(result.warnings)[:2000] if result.warnings else None
    file.file_metadata = {
        "product_name": result.product_name,
        "company": result.company,
        "version": result.version,
        "platform": result.platform,
        "arch": result.arch,
        "confidence": result.confidence,
        "category_hint": result.category_hint,
        "source": result.extra.get("source"),
        "warnings": result.warnings,
    }
    file.parsed_at = utcnow()
    file.missing_at = None
    session.flush()

    # 去重：仅当哈希可用时判定
    duplicate = None
    if file.sha256:
        duplicate = session.execute(
            select(File)
            .join(Artifact, Artifact.file_id == File.id)
            .where(
                File.sha256 == file.sha256,
                File.id != file.id,
                Artifact.status == "active",
            )
        ).scalars().first()
    if duplicate is not None:
        file.dedup_state = "duplicate"
        file.duplicate_of_id = duplicate.id
        session.commit()
        return {"action": "duplicate", "path": rel, "of": duplicate.path}

    name = result.product_name or naming.sanitize_component(abs_path.stem)
    app = find_or_create_app(session, name, result.company, None)
    version = get_or_create_version(session, app, result.version)

    if result.icon_bytes and not app.icon_path:
        app.icon_path = _save_icon(result.icon_bytes, app.id, result.icon_ext)

    category = result.category_hint or "other"
    artifact = session.execute(
        select(Artifact).where(Artifact.file_id == file.id).order_by(Artifact.id)
    ).scalars().first()
    previous_app_id = artifact.app_id if artifact is not None else None
    if artifact is None:
        artifact = Artifact(
            app_id=app.id,
            version_id=version.id if version else None,
            file_id=file.id,
            entry_type="file",
            category=category,
            platform=result.platform,
            arch=result.arch,
            version_label=result.version,
            confidence=result.confidence,
            recognized_by="auto",
            status="active",
            naming_dirty=result.confidence < 0.9,
            from_inbox=from_inbox,
            source_id=source_id,
            display_name=abs_path.name,
        )
        session.add(artifact)
    else:
        # 同一个文件重新解析：更新元数据、把 missing 恢复成 active，而不是新建一条
        artifact.app_id = app.id
        artifact.version_id = version.id if version else None
        artifact.category = category
        artifact.platform = result.platform
        artifact.arch = result.arch
        artifact.version_label = result.version
        artifact.confidence = result.confidence
        artifact.status = "active"
        artifact.naming_dirty = result.confidence < 0.9
        artifact.source_id = source_id or artifact.source_id
        file.missing_at = None
    session.flush()
    recompute_app_aggregates(session, app)
    if previous_app_id is not None and previous_app_id != app.id:
        previous_app = session.get(App, previous_app_id)
        if previous_app is not None:
            recompute_app_aggregates(session, previous_app)
    session.commit()

    queued = _apply_source_policy(session, source, artifact, result.confidence, category)
    outcome = {"action": "created", "path": rel, "artifact_id": artifact.id, "app_id": app.id}
    if queued:
        outcome["queued"] = queued
    ai_job = maybe_enqueue_ai_classify(session, app)
    if ai_job:
        outcome["ai_job"] = ai_job
    return outcome


def maybe_enqueue_ai_classify(session: Session, app: App) -> int | None:
    """AI 开着、且这个应用还没有分类或标签时，排一个自动分类任务。

    - 只在「空着」的时候自动补，绝不覆盖人工已经填好的分类/标签；
    - 同一个应用已经有排队中/运行中的 ai_classify 任务时不重复入队。
    """
    from . import settings_service
    from .jobs import enqueue

    config = settings_service.ai_config(session)
    if not config.get("enabled") or not config.get("auto_classify", True):
        return None
    has_tags = (
        session.execute(
            select(func.count()).select_from(AppTag).where(AppTag.app_id == app.id)
        ).scalar()
        or 0
    ) > 0
    if app.app_group and has_tags:
        return None
    pending = session.execute(
        select(Job).where(Job.type == "ai_classify", Job.status.in_(["pending", "running"]))
    ).scalars().all()
    if any((job.payload or {}).get("app_id") == app.id for job in pending):
        return None
    job = enqueue(session, "ai_classify", {"app_id": app.id, "trigger": "auto"})
    session.commit()
    return job.id


def _apply_source_policy(
    session: Session,
    source: Source | None,
    artifact: Artifact,
    confidence: float,
    category: str,
) -> str | None:
    """按来源设置决定是否自动改名/整理。

    规则（见来源卡片）：
    - 置信度低于阈值、或类别被过滤掉 → 不动
    - auto_organize 优先：整理本身包含重命名
    - 否则若 auto_rename → 原地改名
    收件箱/上传/下载进来的文件没有 source，一律等用户手动处理。
    """
    if source is None:
        return None
    if confidence < (source.confidence_threshold or 0.0):
        return None
    filters = source.category_filters or []
    if filters and category not in filters:
        return None

    from .jobs import enqueue

    if source.auto_organize:
        enqueue(session, "organize_artifact", {"artifact_id": artifact.id, "trigger": "auto"})
        session.commit()
        return "organize_artifact"
    if source.auto_rename:
        enqueue(session, "rename_artifact", {"artifact_id": artifact.id, "trigger": "auto"})
        session.commit()
        return "rename_artifact"
    return None


def scan_directory(
    session: Session,
    directory: Path,
    *,
    source_id: int | None = None,
    from_inbox: bool = False,
    source: Source | None = None,
    excludes: list[Path] | None = None,
    progress_cb=None,
) -> dict[str, Any]:
    stats = {"created": 0, "skipped": 0, "duplicate": 0, "failed": 0, "total": 0}
    for path in _iter_files(directory, excludes or []):
        stats["total"] += 1
        if progress_cb:
            progress_cb(stats["total"])
        try:
            outcome = ingest_file(
                session, path, source_id=source_id, from_inbox=from_inbox, source=source
            )
            stats[outcome["action"]] = stats.get(outcome["action"], 0) + 1
        except Exception as exc:  # noqa: BLE001 - 单文件失败不中断扫描
            session.rollback()
            log.exception("扫描失败: %s", path)
            stats["failed"] += 1
            stats.setdefault("errors", []).append(f"{path}: {exc}")
    return stats


def scan_source(session: Session, source: Source, progress_cb=None) -> dict[str, Any]:
    settings = get_settings()
    base = storage.resolve(source.path)
    excludes = storage.scan_excludes(source.path)
    stats = {"created": 0, "skipped": 0, "duplicate": 0, "failed": 0, "total": 0}
    for path in _iter_files(base, excludes):
        stats["total"] += 1
        if progress_cb:
            progress_cb(stats["total"])
        try:
            outcome = ingest_file(session, path, source_id=source.id, from_inbox=False, source=source)
            stats[outcome["action"]] = stats.get(outcome["action"], 0) + 1
        except Exception as exc:  # noqa: BLE001
            session.rollback()
            log.exception("扫描失败: %s", path)
            stats["failed"] += 1
    source.last_scan_at = utcnow()
    session.commit()
    _ = settings
    return stats


def scan_inbox(session: Session, progress_cb=None) -> dict[str, Any]:
    settings = get_settings()
    return scan_directory(session, settings.inbox_dir, from_inbox=True, progress_cb=progress_cb)