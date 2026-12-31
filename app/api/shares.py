"""分享链接（设计 §12.3）：ticket Cookie + 首次请求计数。"""

from __future__ import annotations

import datetime as dt
import secrets
from pathlib import Path

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Artifact, File, ShareDownload, ShareLink, ShareTicket, User, utcnow
from ..schemas import ShareCreate, ShareUnlock
from ..security import create_ticket_token, decode_token, hash_password, verify_password
from ..services import storage
from .download import range_response
from .deps import get_current_user, get_session, is_visible, require_perm
from .serializers import iso, share_out

router = APIRouter(tags=["shares"])

TICKET_COOKIE = "appm_ticket"


def _count(session: Session, share_id: int) -> int:
    return session.execute(
        select(func.count(ShareDownload.id)).where(ShareDownload.share_id == share_id)
    ).scalar() or 0


def _share_or_404(session: Session, token: str) -> ShareLink:
    share = session.execute(select(ShareLink).where(ShareLink.token == token)).scalars().first()
    if share is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="分享不存在")
    return share


def _ensure_active(share: ShareLink) -> None:
    if share.revoked_at is not None:
        raise HTTPException(status.HTTP_410_GONE, detail="share_expired: 分享已撤销")
    if share.expires_at and share.expires_at < utcnow():
        raise HTTPException(status.HTTP_410_GONE, detail="share_expired: 分享已过期")


@router.get("/shares")
def my_shares(user: User = Depends(get_current_user), session: Session = Depends(get_session)) -> dict:
    stmt = select(ShareLink)
    if user.role != "admin":
        stmt = stmt.where(ShareLink.created_by == user.id)
    shares = session.execute(stmt.order_by(ShareLink.created_at.desc())).scalars().all()
    return {"items": [share_out(s, _count(session, s.id), f"/share/{s.token}") for s in shares]}


@router.post("/shares", status_code=status.HTTP_201_CREATED)
def create_share(
    payload: ShareCreate,
    user: User = Depends(require_perm("manage_links")),
    session: Session = Depends(get_session),
) -> dict:
    artifact = session.get(Artifact, payload.artifact_id)
    if artifact is None or not is_visible(session, user, artifact.app_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="产物不存在")
    expires_at = None
    if payload.expires_hours:
        expires_at = utcnow() + dt.timedelta(hours=payload.expires_hours)
    share = ShareLink(
        token=secrets.token_urlsafe(24),
        artifact_id=artifact.id,
        password_hash=hash_password(payload.password) if payload.password else None,
        expires_at=expires_at,
        max_downloads=payload.max_downloads,
        created_by=user.id,
    )
    session.add(share)
    session.commit()
    return share_out(share, 0, f"/share/{share.token}")


@router.delete("/shares/{share_id}")
def revoke_share(
    share_id: int,
    user: User = Depends(require_perm("manage_links")),
    session: Session = Depends(get_session),
) -> dict:
    share = session.get(ShareLink, share_id)
    if share is None or (user.role != "admin" and share.created_by != user.id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="分享不存在")
    share.revoked_at = utcnow()
    session.query(ShareTicket).filter(ShareTicket.share_id == share.id).delete()
    session.commit()
    return {"ok": True, "revoked_at": iso(share.revoked_at)}


@router.get("/public/shares/{token}")
def public_info(token: str, session: Session = Depends(get_session)) -> dict:
    share = _share_or_404(session, token)
    _ensure_active(share)
    artifact = session.get(Artifact, share.artifact_id)
    used = _count(session, share.id)
    return {
        "token": token,
        "name": artifact.display_name if artifact else None,
        "requires_password": bool(share.password_hash),
        "expires_at": iso(share.expires_at),
        "max_downloads": share.max_downloads,
        "download_count": used,
        "remaining": None if share.max_downloads is None else max(share.max_downloads - used, 0),
        "size": _size(session, artifact),
    }


def _size(session: Session, artifact: Artifact | None) -> int | None:
    if artifact is None or artifact.file_id is None:
        return None
    file = session.get(File, artifact.file_id)
    return file.size if file else None


@router.post("/public/shares/{token}/unlock")
def unlock(token: str, payload: ShareUnlock, response: Response, session: Session = Depends(get_session)) -> dict:
    share = _share_or_404(session, token)
    _ensure_active(share)
    if share.password_hash and not verify_password(payload.password or "", share.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="口令不正确")
    used = _count(session, share.id)
    if share.max_downloads is not None and used >= share.max_downloads:
        raise HTTPException(status.HTTP_410_GONE, detail="share_limit_reached: 已达下载次数上限")

    jti = secrets.token_urlsafe(16)
    expires = utcnow() + dt.timedelta(minutes=10)
    session.add(ShareTicket(jti=jti, share_id=share.id, expires_at=expires))
    session.commit()

    ticket = create_ticket_token(token, jti)
    response.set_cookie(
        TICKET_COOKIE,
        ticket,
        max_age=600,
        httponly=True,
        samesite="lax",
        secure=get_settings().cookie_secure,
        path=f"/api/public/shares/{token}",
    )
    return {
        "ok": True,
        "expires_at": iso(expires),
        "remaining": None if share.max_downloads is None else max(share.max_downloads - used - 1, 0),
    }


@router.get("/public/shares/{token}/download")
def public_download(
    token: str,
    request: Request,
    response: Response,
    session: Session = Depends(get_session),
    range_header: str | None = Header(default=None, alias="Range"),
):
    share = _share_or_404(session, token)
    _ensure_active(share)

    ticket_token = request.cookies.get(TICKET_COOKIE)
    if not ticket_token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="请先解锁分享")
    try:
        payload = decode_token(ticket_token)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="下载票据无效") from exc
    if payload.get("typ") != "ticket" or payload.get("sub") != token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="下载票据与分享不匹配")

    ticket = session.execute(select(ShareTicket).where(ShareTicket.jti == payload.get("jti"))).scalars().first()
    if ticket is None or ticket.share_id != share.id or ticket.expires_at < utcnow():
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="下载票据已过期")

    used = _count(session, share.id)
    if share.max_downloads is not None and used >= share.max_downloads:
        raise HTTPException(status.HTTP_410_GONE, detail="share_limit_reached: 已达下载次数上限")

    artifact = session.get(Artifact, share.artifact_id)
    if artifact is None or artifact.file_id is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="文件不可用")
    file = session.get(File, artifact.file_id)
    if file is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="文件记录缺失")
    path = storage.resolve(file.path)
    if not path.exists():
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="文件已不存在")

    # 首次请求计数（同一 ticket 多次 Range 请求只算一次）
    existing = session.execute(
        select(ShareDownload).where(ShareDownload.share_id == share.id, ShareDownload.ticket_id == ticket.id)
    ).scalars().first()
    if existing is None:
        session.add(ShareDownload(share_id=share.id, ticket_id=ticket.id))
        ticket.expires_at = utcnow() + dt.timedelta(minutes=30)
        session.commit()

    return range_response(path, Path(file.path).name, range_header)