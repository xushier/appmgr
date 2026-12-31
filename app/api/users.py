"""用户管理（设计 §8.5 / §8.7）：软删除、不可越权授予 admin。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import User, utcnow
from ..schemas import UserCreate, UserPatch
from ..security import DEFAULT_PERMISSIONS, hash_password, normalize_permissions
from .deps import get_session, require_admin
from .serializers import user_out

router = APIRouter(tags=["users"])


@router.get("/users")
def list_users(_: User = Depends(require_admin), session: Session = Depends(get_session)) -> dict:
    users = session.execute(select(User).order_by(User.id)).scalars().all()
    return {"items": [user_out(u) for u in users]}


@router.post("/users", status_code=status.HTTP_201_CREATED)
def create_user(
    payload: UserCreate,
    actor: User = Depends(require_admin),
    session: Session = Depends(get_session),
) -> dict:
    if payload.role not in {"admin", "user"}:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="角色只能是 admin 或 user")
    if payload.role == "admin" and actor.role != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="不可授予管理员角色")
    if session.execute(select(User).where(User.username == payload.username)).scalars().first():
        raise HTTPException(status.HTTP_409_CONFLICT, detail="用户名已存在")
    user = User(
        username=payload.username,
        password_hash=hash_password(payload.password),
        role=payload.role,
        permissions=normalize_permissions(payload.permissions),
    )
    session.add(user)
    session.commit()
    return user_out(user)


@router.patch("/users/{user_id}")
def update_user(
    user_id: int,
    payload: UserPatch,
    actor: User = Depends(require_admin),
    session: Session = Depends(get_session),
) -> dict:
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="用户不存在")
    data = payload.model_dump(exclude_unset=True)
    if data.get("role") == "admin" and actor.id != user.id and actor.role != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="不可授予管理员角色")
    if "role" in data and user.id == actor.id and data["role"] != "admin":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="不能降级自己")

    bumped = False
    if "role" in data:
        user.role = data["role"]
        bumped = True
    if "permissions" in data:
        user.permissions = normalize_permissions(data["permissions"])
        bumped = True
    if "password" in data and data["password"]:
        user.password_hash = hash_password(data["password"])
        bumped = True
    if "is_active" in data and data["is_active"] is not None:
        user.is_active = bool(data["is_active"])
        bumped = True
        if not user.is_active:
            user.deleted_at = utcnow()
        else:
            user.deleted_at = None
    if bumped:
        user.token_version += 1
    session.commit()
    return user_out(user)


@router.delete("/users/{user_id}")
def delete_user(
    user_id: int,
    actor: User = Depends(require_admin),
    session: Session = Depends(get_session),
) -> dict:
    """软删除：保留审计引用（设计 §3.2 users）。"""
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="用户不存在")
    if user.id == actor.id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="不能删除自己")
    admins = session.execute(
        select(func.count(User.id)).where(User.role == "admin", User.is_active.is_(True))
    ).scalar() or 0
    if user.role == "admin" and admins <= 1:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="不能删除最后一个管理员")
    user.is_active = False
    user.deleted_at = utcnow()
    user.token_version += 1
    session.commit()
    return {"ok": True, "soft_deleted": True, "user_id": user.id}


_ = DEFAULT_PERMISSIONS