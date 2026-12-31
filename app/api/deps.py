"""FastAPI 依赖：会话、认证、权限、可见性。"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Callable

from fastapi import Depends, HTTPException, Request, status
from fastapi.security.utils import get_authorization_scheme_param
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import session_factory
from ..models import App, AppVisibility, User
from ..security import decode_token, permissions_for


def get_session() -> Iterator[Session]:
    session = session_factory()()
    try:
        yield session
    finally:
        session.close()


def _token_from_request(request: Request) -> str | None:
    header = request.headers.get("Authorization")
    if header:
        scheme, param = get_authorization_scheme_param(header)
        if scheme.lower() == "bearer" and param:
            return param
    cookie_name = get_settings().cookie_name
    return request.cookies.get(cookie_name)


def _load_user(session: Session, token: str) -> User:
    try:
        payload = decode_token(token)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="登录状态无效") from exc
    if payload.get("typ") != "session":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="凭证类型错误")
    user = session.get(User, int(payload.get("sub", 0)))
    if user is None or not user.is_active or user.is_deleted:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="账号不可用")
    if int(payload.get("ver", -1)) != user.token_version:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="登录已失效，请重新登录")
    return user


def get_current_user(request: Request, session: Session = Depends(get_session)) -> User:
    token = _token_from_request(request)
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="需要登录")
    return _load_user(session, token)


def get_optional_user(request: Request, session: Session = Depends(get_session)) -> User | None:
    token = _token_from_request(request)
    if not token:
        return None
    try:
        return _load_user(session, token)
    except HTTPException:
        return None


def require_perm(*perms: str) -> Callable:
    """要求任一权限（admin 直接放行）。"""

    def dependency(user: User = Depends(get_current_user)) -> User:
        if user.role == "admin":
            return user
        owned = permissions_for(user)
        if not set(perms) & owned:
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail="没有权限执行此操作")
        return user

    return dependency


def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="需要管理员权限")
    return user


def hidden_app_ids(session: Session, user: User) -> set[int]:
    if user.role == "admin":
        return set()
    rows = session.execute(
        select(AppVisibility.app_id).where(AppVisibility.user_id == user.id, AppVisibility.hidden.is_(True))
    ).scalars()
    return set(rows)


def is_visible(session: Session, user: User, app_id: int) -> bool:
    if user.role == "admin":
        return True
    row = session.execute(
        select(AppVisibility).where(AppVisibility.app_id == app_id, AppVisibility.user_id == user.id)
    ).scalars().first()
    return not (row and row.hidden)


def visible_app_or_404(session: Session, user: User, app_id: int) -> App:
    app = session.get(App, app_id)
    if app is None or not is_visible(session, user, app_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="应用不存在")
    return app


def not_found(detail: str = "资源不存在") -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=detail)