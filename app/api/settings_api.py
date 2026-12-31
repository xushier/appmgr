"""设置与 AI 测试（设计 §8.4 / §10）。"""

from __future__ import annotations

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from ..models import User
from ..schemas import NamingPreviewIn, SettingsIn
from ..services import ai, naming, settings_service
from ..security import encrypt_secret
from .deps import get_current_user, get_session, require_perm

router = APIRouter(tags=["settings"])


@router.get("/settings")
def get_settings_api(
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    # 任何角色都不返回原始/密文 Key，只给掩码（sk-***abc）——之前 admin 拿到的是 fernet 密文
    groups = settings_service.all_groups(session, mask=True)
    if user.role != "admin":
        # 普通用户只看非敏感分组
        groups = {key: value for key, value in groups.items() if key in {"naming", "scan"}}
    return {"groups": groups, "editable": user.role == "admin"}


@router.put("/settings")
def update_settings(
    payload: SettingsIn,
    _: User = Depends(require_perm("manage_settings")),
    session: Session = Depends(get_session),
) -> dict:
    accepted = {"naming", "scan", "trash", "share", "dedup", "ai", "system"}
    for key, values in (payload.values or {}).items():
        if key not in accepted:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=f"未知设置组: {key}")
        if not isinstance(values, dict):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=f"{key} 必须是对象")
        if key == "ai" and values.get("api_key") and not str(values["api_key"]).startswith("fernet:"):
            values = {**values, "api_key": encrypt_secret(str(values["api_key"]))}
        if key == "ai" and "base_url" in values:
            try:
                ai.validate_target(str(values["base_url"]), allow_private=bool(values.get("allow_private_network")))
            except ai.TargetBlocked as exc:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=f"ai_target_blocked: {exc}") from exc
        settings_service.set_group(session, key, values)
    if "naming" in (payload.values or {}):
        from ..models import Artifact
        from sqlalchemy import select

        version = int((payload.values["naming"] or {}).get("template_version") or 1)
        for artifact in session.execute(select(Artifact)).scalars():
            artifact.naming_dirty = True
        settings_service.set_group(session, "naming", {"template_version": version})
    session.commit()
    return {"groups": settings_service.all_groups(session, mask=True)}


@router.post("/ai/test")
def ai_test(
    _: User = Depends(require_perm("manage_settings")),
    session: Session = Depends(get_session),
) -> dict:
    config = settings_service.ai_config(session)
    if not config.get("api_key"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="未配置 API Key")
    try:
        ai.validate_target(config.get("base_url") or "", allow_private=config.get("allow_private_network"))
    except ai.TargetBlocked as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=f"ai_target_blocked: {exc}") from exc
    try:
        result = ai.recognize({**config, "enabled": True}, {"test": True}, None)
    except ai.AITimeout as exc:
        raise HTTPException(status.HTTP_504_GATEWAY_TIMEOUT, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=f"ai_unreachable: {exc}") from exc
    return {"ok": True, "sample": result}


@router.post("/ai/models")
def ai_models(
    payload: dict | None = None,
    _: User = Depends(require_perm("manage_settings")),
    session: Session = Depends(get_session),
) -> dict:
    """读取服务商的模型列表。

    请求体可以覆盖 base_url / protocol / api_key（未保存的临时值），
    未提供的字段回落到已保存的设置。
    """
    config = settings_service.get_group(session, "ai")
    overrides = payload or {}
    for field in ("base_url", "protocol", "model"):
        if overrides.get(field):
            config[field] = overrides[field]
    if overrides.get("allow_private_network") is not None:
        config["allow_private_network"] = bool(overrides["allow_private_network"])
    if overrides.get("api_key"):
        config["api_key"] = encrypt_secret(str(overrides["api_key"]))

    try:
        models = ai.list_models(config)
    except ai.TargetBlocked as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=f"ai_target_blocked: {exc}") from exc
    except ai.AITimeout as exc:
        raise HTTPException(status.HTTP_504_GATEWAY_TIMEOUT, detail=str(exc)) from exc
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            detail=f"ai_unreachable: 服务商返回 {exc.response.status_code}",
        ) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=f"ai_unreachable: {exc}") from exc
    return {"models": models, "count": len(models)}


@router.post("/naming/preview")
def naming_preview(payload: NamingPreviewIn, _: User = Depends(get_current_user)) -> dict:
    """把模板套到示例字段上，返回目录与文件名；前端边输入边调。"""
    context = naming.build_context(
        app_name=payload.app or "示例应用",
        developer=payload.developer or None,
        app_group=payload.app_group or None,
        version=payload.version or None,
        platform=payload.platform or None,
        arch=payload.arch or None,
        item_name=payload.item or None,
        category=payload.category,
        credit=payload.credit or None,
        origin=payload.origin or None,
        variant=payload.variant or None,
        note=payload.note or None,
        ext=payload.ext or None,
    )
    context["year"] = payload.year or ""
    app_root = naming.app_root(
        payload.app or "示例应用",
        payload.app_group or None,
        payload.developer or None,
        set(),
        template=payload.app_root_template or None,
    )
    directory = naming.build_dir(payload.category, app_root, context, template=payload.dir_template or None)
    filename = naming.build_filename(payload.category, context, template=payload.filename_template or None)
    return {
        "directory": directory,
        "filename": filename,
        "path": f"{directory}/{filename}",
        "warnings": naming.lint_template(payload.filename_template or "", payload.dir_template or ""),
    }
