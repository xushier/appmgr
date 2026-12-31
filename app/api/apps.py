"""应用与产物列表（设计 §8.2）。"""

from __future__ import annotations

import base64

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import App, AppTag, AppVisibility, Artifact, File, Tag, User, Version
from ..schemas import AppPatch, VisibilityIn
from ..services import ai, naming, settings_service, storage
from ..services.parsers import archive
from .deps import (
    get_current_user,
    get_session,
    hidden_app_ids,
    require_admin,
    require_perm,
    visible_app_or_404,
)
from .serializers import app_out, artifact_out, file_out, iso

router = APIRouter(tags=["apps"])


def _tags_of(session: Session, app_id: int) -> list[str]:
    return list(
        session.execute(
            select(Tag.name).join(AppTag, AppTag.tag_id == Tag.id).where(AppTag.app_id == app_id)
        ).scalars()
    )


@router.get("/apps")
def list_apps(
    q: str | None = None,
    app_group: str | None = None,
    artifact_category: str | None = None,
    platform: str | None = None,
    tag: str | None = None,
    source: int | None = None,
    status_: str | None = Query(default=None, alias="status"),
    sort: str = "name",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    stmt = select(App)
    hidden = hidden_app_ids(session, user)
    if hidden:
        stmt = stmt.where(App.id.not_in(hidden))

    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(App.name.ilike(like), App.developer.ilike(like), App.description.ilike(like)))
    if app_group:
        stmt = stmt.where(App.app_group == app_group)
    if tag:
        stmt = stmt.where(
            App.id.in_(select(AppTag.app_id).join(Tag, Tag.id == AppTag.tag_id).where(Tag.name == tag))
        )
    if artifact_category or platform or source or status_:
        sub = select(Artifact.app_id)
        if artifact_category:
            sub = sub.where(Artifact.category == artifact_category)
        if platform:
            sub = sub.where(Artifact.platform == platform)
        if source:
            sub = sub.where(Artifact.source_id == source)
        if status_ == "low_confidence":
            # 「待确认」不是 Artifact.status，而是低置信度
            sub = sub.where(Artifact.status != "trashed", Artifact.confidence < 0.6)
        elif status_:
            sub = sub.where(Artifact.status == status_)
        else:
            sub = sub.where(Artifact.status != "trashed")
        stmt = stmt.where(App.id.in_(sub))

    total = session.execute(select(func.count()).select_from(stmt.subquery())).scalar() or 0

    order_map = {
        "name": App.sort_name.asc(),
        "updated": App.updated_at.desc(),
        "size": App.total_size.desc(),
        "artifacts": App.artifact_count.desc(),
    }
    stmt = stmt.order_by(order_map.get(sort, App.sort_name.asc()), App.id.asc())
    stmt = stmt.offset((page - 1) * page_size).limit(page_size)
    apps = session.execute(stmt).scalars().all()

    tag_map: dict[int, list[str]] = {}
    platforms_map: dict[int, list[str]] = {}
    categories_map: dict[int, list[str]] = {}
    flags_map: dict[int, dict[str, int]] = {}
    if apps:
        ids = [a.id for a in apps]
        rows = session.execute(
            select(AppTag.app_id, Tag.name)
            .join(Tag, Tag.id == AppTag.tag_id)
            .where(AppTag.app_id.in_(ids))
        ).all()
        for app_id, name in rows:
            tag_map.setdefault(app_id, []).append(name)

        # 列表视图需要“平台/类别/状态”这些事实，一次聚合取回
        rows = session.execute(
            select(
                Artifact.app_id,
                Artifact.platform,
                Artifact.category,
                Artifact.status,
                Artifact.naming_dirty,
                Artifact.confidence,
            )
            .where(Artifact.app_id.in_(ids), Artifact.status != "trashed")
        ).all()
        for app_id, platform, category, artifact_status, dirty, confidence in rows:
            if platform:
                bucket = platforms_map.setdefault(app_id, [])
                if platform not in bucket:
                    bucket.append(platform)
            if category:
                bucket = categories_map.setdefault(app_id, [])
                if category not in bucket:
                    bucket.append(category)
            flags = flags_map.setdefault(app_id, {"dirty": 0, "missing": 0, "low_confidence": 0})
            if dirty:
                flags["dirty"] += 1
            if artifact_status == "missing":
                flags["missing"] += 1
            # 「待确认」= 自动识别置信度低（< 0.6），与顶部统计卡同口径
            if confidence is not None and confidence < 0.6:
                flags["low_confidence"] += 1

    items = []
    for app in apps:
        data = app_out(app, tags=tag_map.get(app.id, []))
        data["platforms"] = platforms_map.get(app.id, [])
        data["categories"] = categories_map.get(app.id, [])
        flags = flags_map.get(app.id, {"dirty": 0, "missing": 0, "low_confidence": 0})
        data["dirty_count"] = flags["dirty"]
        data["missing_count"] = flags["missing"]
        data["low_confidence_count"] = flags["low_confidence"]
        items.append(data)

    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.get("/apps/facets")
def app_facets(
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    """左侧索引 + 顶部筛选需要的聚合数据。

    索引按「分类（App.app_group）」或「标签」切换，不再用安装包类型
    （official_installer/cracked 这些是文件类别，不是软件的分类）。
    """
    hidden = hidden_app_ids(session, user)

    total_stmt = select(func.count()).select_from(App)
    if hidden:
        total_stmt = total_stmt.where(App.id.not_in(hidden))
    total = session.execute(total_stmt).scalar() or 0

    group_stmt = (
        select(App.app_group, func.count(App.id))
        .where(App.app_group.is_not(None), App.app_group != "")
        .group_by(App.app_group)
        .order_by(func.count(App.id).desc(), App.app_group.asc())
    )
    if hidden:
        group_stmt = group_stmt.where(App.id.not_in(hidden))
    group_rows = session.execute(group_stmt).all()

    tag_stmt = select(Tag.name, func.count(func.distinct(AppTag.app_id))).join(
        AppTag, AppTag.tag_id == Tag.id
    ).join(App, App.id == AppTag.app_id)
    if hidden:
        tag_stmt = tag_stmt.where(App.id.not_in(hidden))
    tag_stmt = tag_stmt.group_by(Tag.name).order_by(func.count(func.distinct(AppTag.app_id)).desc(), Tag.name.asc())
    tag_rows = session.execute(tag_stmt).all()

    # 保留旧字段（安装包类型），兼容已有调用方
    cat_stmt = select(Artifact.category, func.count(func.distinct(App.id))).join(
        App, App.id == Artifact.app_id
    ).where(Artifact.status != "trashed")
    if hidden:
        cat_stmt = cat_stmt.where(App.id.not_in(hidden))
    cat_rows = session.execute(
        cat_stmt.group_by(Artifact.category).order_by(func.count().desc())
    ).all()
    labels = {
        "official_installer": "官方安装包",
        "official_portable": "官方绿色版",
        "third_party_portable": "第三方绿色版",
        "cracked": "破解版",
        "plugin": "插件",
        "skin": "皮肤",
        "auxiliary": "辅助工具",
        "other": "其他",
    }

    return {
        "total": total,
        "groups": [{"value": value, "label": value, "count": count} for value, count in group_rows if value],
        "tags": [{"value": value, "label": value, "count": count} for value, count in tag_rows if value],
        "categories": [
            {"value": category, "label": labels.get(category, category), "count": count}
            for category, count in cat_rows
            if category
        ],
    }


@router.get("/apps/stats")
def app_stats(
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    """资源库顶部统计卡片。"""
    hidden = hidden_app_ids(session, user)
    app_stmt = select(func.count()).select_from(App)
    size_stmt = select(func.coalesce(func.sum(App.total_size), 0)).select_from(App)
    art_stmt = select(func.count()).select_from(Artifact).where(Artifact.status != "trashed")
    if hidden:
        app_stmt = app_stmt.where(App.id.not_in(hidden))
        size_stmt = size_stmt.where(App.id.not_in(hidden))
        art_stmt = art_stmt.where(Artifact.app_id.not_in(hidden))

    apps_total = session.execute(app_stmt).scalar() or 0
    total_size = session.execute(size_stmt).scalar() or 0
    artifacts_total = session.execute(art_stmt).scalar() or 0

    flag_stmt = select(
        func.coalesce(func.sum(Artifact.naming_dirty), 0),
        func.coalesce(func.sum(_as_int(Artifact.status == "missing")), 0),
    ).where(Artifact.status != "trashed")
    if hidden:
        flag_stmt = flag_stmt.where(Artifact.app_id.not_in(hidden))
    dirty, missing = session.execute(flag_stmt).one()

    group_rows = session.execute(
        select(App.app_group, func.count())
        .where(App.app_group.is_not(None), App.app_group != "")
        .group_by(App.app_group)
        .order_by(func.count().desc())
        .limit(8)
    ).all()
    platform_rows = session.execute(
        select(Artifact.platform, func.count()).where(Artifact.status != "trashed").group_by(Artifact.platform)
    ).all()

    # 置信度低的产物（< 0.6）算「待确认」，和 F 盘统计口径一致
    low_stmt = select(func.count()).select_from(Artifact).where(
        Artifact.status != "trashed", Artifact.confidence < 0.6
    )
    if hidden:
        low_stmt = low_stmt.where(Artifact.app_id.not_in(hidden))
    low_confidence = session.execute(low_stmt).scalar() or 0

    from ..models import Job

    pending_jobs = session.execute(
        select(func.count()).select_from(Job).where(Job.status.in_(["pending", "running"]))
    ).scalar() or 0

    return {
        "apps": apps_total,
        "artifacts": artifacts_total,
        "total_size": int(total_size),
        "dirty": int(dirty),
        "missing": int(missing),
        "low_confidence": int(low_confidence),
        "pending_jobs": int(pending_jobs),
        "groups": [{"name": name, "count": count} for name, count in group_rows],
        "platforms": [{"name": name, "count": count} for name, count in platform_rows if name],
    }


def _as_int(expr):
    from sqlalchemy import case

    return case((expr, 1), else_=0)


@router.get("/apps/{app_id}")
def get_app(
    app_id: int,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    app = visible_app_or_404(session, user, app_id)
    artifacts = session.execute(
        select(Artifact).where(Artifact.app_id == app.id, Artifact.status != "trashed").order_by(Artifact.id)
    ).scalars().all()
    files = {
        f.id: f
        for f in session.execute(
            select(File).where(File.id.in_([a.file_id for a in artifacts if a.file_id]))
        ).scalars()
    }
    versions = session.execute(
        select(Version).where(Version.app_id == app.id).order_by(Version.sort_key.desc())
    ).scalars().all()
    payload = app_out(
        app,
        artifacts=[artifact_out(a, files.get(a.file_id)) for a in artifacts],
        tags=_tags_of(session, app.id),
    )
    # 列表接口会带的聚合计数，详情页同样需要（待确认徽章等）
    payload["dirty_count"] = sum(1 for a in artifacts if a.naming_dirty)
    payload["missing_count"] = sum(1 for a in artifacts if a.status == "missing")
    payload["low_confidence_count"] = sum(1 for a in artifacts if (a.confidence or 0) < 0.6)
    payload["versions"] = [
        {
            "id": v.id,
            "label": v.label,
            "channel": v.channel,
            "is_latest": v.is_latest,
            "release_date": iso(v.release_date),
        }
        for v in versions
    ]
    return payload


@router.patch("/apps/{app_id}")
def patch_app(
    app_id: int,
    payload: AppPatch,
    user: User = Depends(require_perm("edit")),
    session: Session = Depends(get_session),
) -> dict:
    app = visible_app_or_404(session, user, app_id)
    if payload.name is not None:
        app.name = naming.sanitize_component(payload.name, fallback=app.name)
        app.sort_name = naming.normalize_name(app.name)
        for artifact in session.execute(select(Artifact).where(Artifact.app_id == app.id)).scalars():
            artifact.naming_dirty = True
    if payload.developer is not None:
        app.developer = payload.developer or None
    if payload.app_group is not None:
        app.app_group = payload.app_group or None
        app.target_dir = None
        for artifact in session.execute(select(Artifact).where(Artifact.app_id == app.id)).scalars():
            artifact.naming_dirty = True
    if payload.description is not None:
        app.description = payload.description
    if payload.note is not None:
        app.note = payload.note or None
    if payload.tags is not None:
        session.query(AppTag).filter(AppTag.app_id == app.id).delete()
        for name in payload.tags:
            tag = session.execute(select(Tag).where(Tag.name == name)).scalars().first()
            if tag is None:
                tag = Tag(name=name)
                session.add(tag)
                session.flush()
            session.add(AppTag(app_id=app.id, tag_id=tag.id))
    session.commit()
    return app_out(app, tags=_tags_of(session, app.id))


@router.get("/apps/{app_id}/related")
def related_apps(
    app_id: int,
    limit: int = Query(default=8, ge=1, le=24),
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    """相关推荐：同标签 + 同分组 + 名称相近，三者加权。

    不引入向量库——标签和分组已经是人工/AI 判定的高质量信号，
    名称相似度用 difflib，够用且完全可解释。
    """
    import difflib

    app = visible_app_or_404(session, user, app_id)
    tags = set(_tags_of(session, app.id))

    hidden = hidden_app_ids(session, user)
    candidates = session.execute(
        select(App).where(App.id != app.id).limit(600)
    ).scalars().all()
    candidate_ids = [item.id for item in candidates if item.id not in hidden]
    # 一次取回全部候选的标签，避免 600 × 2 次查询（N+1）
    tags_by_app: dict[int, set[str]] = {}
    if candidate_ids:
        for candidate_id, name in session.execute(
            select(AppTag.app_id, Tag.name)
            .join(Tag, Tag.id == AppTag.tag_id)
            .where(AppTag.app_id.in_(candidate_ids))
        ).all():
            tags_by_app.setdefault(candidate_id, set()).add(name)

    scored: list[tuple[float, App, str]] = []
    for other in candidates:
        if other.id in hidden:
            continue
        other_tags = tags_by_app.get(other.id, set())
        score = 0.0
        reason = ""
        shared = tags & other_tags
        if shared:
            score += 3.0 * len(shared)
            reason = "同类型：" + "、".join(sorted(shared)[:2])
        if app.app_group and other.app_group and app.app_group == other.app_group:
            score += 1.2
            reason = reason or f"同分组：{app.app_group}"
        if app.developer and other.developer and app.developer.lower() == other.developer.lower():
            score += 1.5
            reason = reason or f"同一发布者：{app.developer}"
        ratio = difflib.SequenceMatcher(None, app.sort_name, other.sort_name).ratio()
        if ratio > 0.72:
            score += 2.0 * ratio
            reason = reason or "名称相近"
        if score <= 0:
            continue
        scored.append((score, other, reason))

    scored.sort(key=lambda item: (-item[0], item[1].sort_name))
    picks = scored[:limit]

    platforms: dict[int, list[str]] = {}
    if picks:
        rows = session.execute(
            select(Artifact.app_id, Artifact.platform).where(
                Artifact.app_id.in_([item[1].id for item in picks]),
                Artifact.platform.is_not(None),
            )
        ).all()
        for item_app_id, platform in rows:
            bucket = platforms.setdefault(item_app_id, [])
            if platform and platform not in bucket:
                bucket.append(platform)

    return {
        "items": [
            {**app_out(other, tags=sorted(_tags_of(session, other.id))), "reason": reason,
             "score": round(score, 2), "platforms": platforms.get(other.id, [])}
            for score, other, reason in picks
        ]
    }


@router.post("/apps/{app_id}/ai-classify")
def ai_classify(
    app_id: int,
    user: User = Depends(require_perm("edit")),
    session: Session = Depends(get_session),
) -> dict:
    """让 AI 建议「分类 + 标签」；只返回建议，落库由用户在编辑里确认。"""
    from ..services import taxonomy

    app = visible_app_or_404(session, user, app_id)
    config = settings_service.ai_config(session)
    if not config.get("enabled"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="AI 未启用")

    meta = build_app_meta(session, app)
    icon_b64 = None
    if app.icon_path and config.get("use_icon"):
        path = get_settings().icons_dir / app.icon_path
        if path.exists():
            icon_b64 = base64.b64encode(path.read_bytes()).decode()
    try:
        result = ai.classify(
            config,
            meta,
            icon_b64,
            categories=taxonomy.known_categories(session),
            tags=taxonomy.known_tags(session),
        )
    except ai.TargetBlocked as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=f"ai_target_blocked: {exc}") from exc
    except ai.AITimeout as exc:
        raise HTTPException(status.HTTP_504_GATEWAY_TIMEOUT, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=f"ai_unreachable: {exc}") from exc
    return {
        "category": result.get("category"),
        "tags": result.get("tags") or [],
        "existing": {"category": app.app_group, "tags": _tags_of(session, app.id)},
    }


def build_app_meta(session: Session, app: App) -> dict:
    """给 AI 的分类上下文：名字、开发商、版本、平台、现有标签与分类提示。"""
    rows = session.execute(
        select(Artifact.platform, Artifact.version_label).where(
            Artifact.app_id == app.id, Artifact.status != "trashed"
        )
    ).all()
    platforms = sorted({row[0] for row in rows if row[0]})
    versions = sorted({row[1] for row in rows if row[1]})
    return {
        "name": app.name,
        "developer": app.developer,
        "version": versions[-1] if versions else None,
        "platforms": platforms,
        "description": app.description,
        "current_category": app.app_group,
    }


@router.get("/apps/{app_id}/icon")
def get_icon(app_id: int, user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    app = visible_app_or_404(session, user, app_id)
    if not app.icon_path:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="没有图标")
    path = get_settings().icons_dir / app.icon_path
    if not path.exists():
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="图标文件缺失")
    return FileResponse(path)


@router.get("/apps/{app_id}/visibility")
def get_visibility(
    app_id: int,
    _: User = Depends(require_admin),
    session: Session = Depends(get_session),
) -> dict:
    app = session.get(App, app_id)
    if app is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="应用不存在")
    rows = session.execute(
        select(AppVisibility, User.username)
        .join(User, User.id == AppVisibility.user_id)
        .where(AppVisibility.app_id == app_id)
    ).all()
    return {"app_id": app_id, "hidden_for": [{"user_id": r[0].user_id, "username": r[1]} for r in rows if r[0].hidden]}


@router.put("/apps/{app_id}/visibility/{user_id}")
def set_visibility(
    app_id: int,
    user_id: int,
    payload: VisibilityIn,
    _: User = Depends(require_admin),
    session: Session = Depends(get_session),
) -> dict:
    if session.get(App, app_id) is None or session.get(User, user_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="应用或用户不存在")
    row = session.get(AppVisibility, (app_id, user_id))
    if row is None:
        row = AppVisibility(app_id=app_id, user_id=user_id, hidden=payload.hidden)
        session.add(row)
    else:
        row.hidden = payload.hidden
    session.commit()
    return {"app_id": app_id, "user_id": user_id, "hidden": payload.hidden}


@router.get("/meta/options")
def meta_options(
    _: User = Depends(get_current_user), session: Session = Depends(get_session)
) -> dict:
    from ..services import settings_service

    def _custom(field: str) -> dict[str, str]:
        value = settings_service.get_value(session, "naming", field, {}) or {}
        return {k: v for k, v in value.items() if isinstance(v, str) and v.strip()}

    def _custom_value(field: str, default: str) -> str:
        value = settings_service.get_value(session, "naming", field, default)
        return value if isinstance(value, str) and value.strip() else default

    settings = get_settings()
    return {
        "categories": list(naming.DEFAULT_FILENAME_TEMPLATES),
        "platforms": ["windows", "macos", "linux", "android", "ios", "universal"],
        "archs": ["x64", "x86", "arm64", "armv7", "universal"],
        "channels": ["stable", "beta", "other"],
        "placeholders": [
            "{library}", "{app}", "{developer}", "{app_group}", "{version}", "{platform}", "{arch}",
            "{item}", "{category}", "{credit}", "{origin}", "{variant}", "{note}",
            "{ext}", "{ext_dot}", "{year}",
        ],
        "filename_templates": {**naming.DEFAULT_FILENAME_TEMPLATES, **_custom("filename_templates")},
        "dir_templates": {**naming.DEFAULT_DIR_TEMPLATES, **_custom("dir_templates")},
        "app_root_template": _custom_value("app_root_template", naming.APP_ROOT_TEMPLATE),
        "template_defaults": {
            "filename_templates": naming.DEFAULT_FILENAME_TEMPLATES,
            "dir_templates": naming.DEFAULT_DIR_TEMPLATES,
            "app_root_template": naming.APP_ROOT_TEMPLATE,
        },
        "error_codes": [
            "auth_failed", "forbidden", "not_found", "validation_error", "source_path_invalid",
            "path_escape", "job_conflict", "upload_incomplete", "upload_chunk_hash_mismatch",
            "share_expired", "share_limit_reached", "ai_unreachable", "ai_target_blocked",
            "migration_failed", "storage_readonly",
        ],
        "trash_mode": "hardlink" if storage.probe_hardlink() else "move",
        "parse": {
            "timeout_seconds": settings.parse_timeout_seconds,
            "7z": archive.binary(),
        },
        "max_upload_mb": settings.max_upload_mb,
        "page": {"default_size": 50, "max_size": 200},
    }


@router.get("/meta/taxonomy")
def meta_taxonomy(
    _: User = Depends(get_current_user), session: Session = Depends(get_session)
) -> dict:
    """编辑资料下拉用的选项：分类 / 标签 / 开发商（词表 + 库里已用的）。"""
    from ..services import taxonomy

    counts: dict[str, int] = {name: 0 for name in taxonomy.known_tags(session)}
    for name, count in session.execute(
        select(Tag.name, func.count(AppTag.app_id)).join(AppTag, AppTag.tag_id == Tag.id).group_by(Tag.name)
    ).all():
        counts[name] = int(count)
    return {
        "categories": taxonomy.known_categories(session),
        "tags": [
            {"value": name, "count": counts.get(name, 0)}
            for name in taxonomy.known_tags(session)
        ],
        "developers": taxonomy.known_developers(session),
    }
