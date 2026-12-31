"""初始化与认证（设计 §8.1）。"""

from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Setting, Source, User, utcnow
from ..security import (
    DEFAULT_PERMISSIONS,
    create_access_token,
    hash_password,
    verify_password,
)
from ..services import settings_service, storage
from ..schemas import LoginIn, PasswordIn, SetupIn
from .deps import get_current_user, get_session
from .serializers import iso, user_out

router = APIRouter(tags=["auth"])


def _schema_revision(session: Session) -> str | None:
    try:
        row = session.execute(text("SELECT version_num FROM alembic_version")).first()
        return row[0] if row else None
    except Exception:  # noqa: BLE001 - 未迁移的库没有该表
        return None


def _set_cookie(response: Response, token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        settings.cookie_name,
        token,
        max_age=int(dt.timedelta(days=7).total_seconds()),
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
    )


@router.get("/setup/status")
def setup_status(session: Session = Depends(get_session)) -> dict:
    settings = get_settings()
    user_count = session.execute(select(func.count(User.id))).scalar() or 0
    return {
        "initialized": user_count > 0,
        "mount_root": str(settings.mount_root),
        "layout": {
            "inbox": str(settings.inbox_dir),
            "library": str(settings.library_dir),
            "internal": str(settings.internal_dir),
        },
        "mount_writable": storage.mount_writable(),
        "schema_revision": _schema_revision(session),
        "sync_scope": storage.sync_scope("."),
        "trash_retention_days": settings.trash_retention_days,
    }


@router.post("/setup", status_code=status.HTTP_201_CREATED)
def setup(payload: SetupIn, response: Response, session: Session = Depends(get_session)) -> dict:
    if (session.execute(select(func.count(User.id))).scalar() or 0) > 0:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="系统已初始化")

    try:
        source_path = storage.validate_source_path(payload.source_path)
    except (ValueError, storage.PathEscape) as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    admin = User(
        username=payload.username,
        password_hash=hash_password(payload.password),
        role="admin",
        permissions=dict(DEFAULT_PERMISSIONS),
        last_login_at=utcnow(),
    )
    session.add(admin)
    session.flush()

    source = Source(name=payload.source_name, path=source_path, is_active=True)
    session.add(source)
    settings_service.set_group(session, "scan", {"interval_minutes": get_settings().scan_interval_minutes})
    session.add(Setting(key="initialized_at", value=utcnow().isoformat()))
    session.commit()

    token = create_access_token(admin)
    _set_cookie(response, token)
    return {"token": token, "user": user_out(admin), "source": {"id": source.id, "path": source.path}}


@router.post("/auth/login")
def login(payload: LoginIn, response: Response, session: Session = Depends(get_session)) -> dict:
    user = session.execute(select(User).where(User.username == payload.username)).scalars().first()
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="用户名或密码错误")
    if not user.is_active or user.is_deleted:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="账号不可用")
    user.last_login_at = utcnow()
    session.commit()
    token = create_access_token(user)
    _set_cookie(response, token)
    return {"token": token, "user": user_out(user)}


@router.post("/auth/logout")
def logout(response: Response, user: User = Depends(get_current_user)) -> dict:
    response.delete_cookie(get_settings().cookie_name, path="/")
    return {"ok": True, "user_id": user.id}


@router.get("/auth/me")
def me(user: User = Depends(get_current_user)) -> dict:
    return user_out(user)


@router.post("/auth/password")
def change_password(
    payload: PasswordIn,
    response: Response,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="当前密码不正确")
    user.password_hash = hash_password(payload.new_password)
    user.token_version += 1
    session.commit()
    # token_version 递增会让所有旧 token 失效——包括当前这个。所以给当前会话
    # 重新签发一个 token（写回 Cookie），否则改完密码自己就被踢出去了。
    token = create_access_token(user)
    _set_cookie(response, token)
    return {
        "ok": True,
        "message": "密码已更新，其它会话已失效",
        "token": token,
        "token_version": user.token_version,
        "at": iso(utcnow()),
    }