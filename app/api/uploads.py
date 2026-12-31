"""分片上传（设计 §8.3 / §12.1）。"""

from __future__ import annotations

import datetime as dt
import hashlib
import math
import re
import secrets
from pathlib import Path

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import UploadChunk, UploadSession, User, utcnow
from ..schemas import UploadCreate
from ..services import storage
from ..services.jobs import enqueue
from .deps import get_current_user, get_session, require_perm

router = APIRouter(tags=["uploads"])

_SAFE = re.compile(r"[^\w.\- ()（）\[\]【】\u4e00-\u9fff]")


def safe_name(name: str) -> str:
    cleaned = _SAFE.sub("_", Path(name).name).strip(" .")
    return cleaned[:200] or "upload.bin"


def _session_or_404(session: Session, upload_id: str, user: User) -> UploadSession:
    row = session.execute(select(UploadSession).where(UploadSession.upload_id == upload_id)).scalars().first()
    if row is None or (row.user_id not in (None, user.id) and user.role != "admin"):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="上传会话不存在")
    return row


def _chunk_path(upload_id: str, index: int) -> Path:
    return get_settings().upload_tmp_dir / upload_id / f"{index}.part"


def _chunk_dir(upload_id: str) -> Path:
    return get_settings().upload_tmp_dir / upload_id


@router.post("/uploads", status_code=status.HTTP_201_CREATED)
def create_upload(
    payload: UploadCreate,
    user: User = Depends(require_perm("upload")),
    session: Session = Depends(get_session),
) -> dict:
    settings = get_settings()
    if payload.size > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="超过上传大小上限")
    if payload.chunk_size <= 0:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="chunk_size 必须为正数")
    total = math.ceil(payload.size / payload.chunk_size)
    upload = UploadSession(
        upload_id=secrets.token_urlsafe(18),
        user_id=user.id,
        file_name=safe_name(payload.file_name),
        size=payload.size,
        chunk_size=payload.chunk_size,
        total_chunks=total,
        expires_at=utcnow() + dt.timedelta(hours=settings.upload_ttl_hours),
    )
    session.add(upload)
    session.commit()
    return {
        "upload_id": upload.upload_id,
        "received_chunks": [],
        "total_chunks": total,
        "chunk_size": payload.chunk_size,
        "expires_at": upload.expires_at,
    }


@router.get("/uploads/{upload_id}")
def upload_status(
    upload_id: str,
    user: User = Depends(require_perm("upload")),
    session: Session = Depends(get_session),
) -> dict:
    row = _session_or_404(session, upload_id, user)
    received = list(
        session.execute(
            select(UploadChunk.idx).where(UploadChunk.upload_id == upload_id).order_by(UploadChunk.idx)
        ).scalars()
    )
    return {
        "upload_id": row.upload_id,
        "status": row.status,
        "received_chunks": received,
        "total_chunks": row.total_chunks,
        "file_name": row.file_name,
        "size": row.size,
    }


@router.put("/uploads/{upload_id}/chunks/{index}")
async def put_chunk(
    upload_id: str,
    index: int,
    request: Request,
    x_chunk_sha256: str | None = Header(default=None, alias="X-Chunk-Sha256"),
    user: User = Depends(require_perm("upload")),
    session: Session = Depends(get_session),
) -> dict:
    row = _session_or_404(session, upload_id, user)
    if row.status not in {"uploading"}:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="上传会话状态不允许写入")
    if not 0 <= index < row.total_chunks:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="分片序号越界")
    # 先看 Content-Length，避免把超大请求体整个读进内存
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > row.chunk_size:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="分片大于 chunk_size")
    body = await request.body()
    if len(body) > row.chunk_size:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="分片大于 chunk_size")
    if len(body) == 0:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="分片为空")

    digest = hashlib.sha256(body).hexdigest()
    if x_chunk_sha256 and x_chunk_sha256.lower() != digest:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="upload_chunk_hash_mismatch: 分片哈希不匹配")

    path = _chunk_path(upload_id, index)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)

    chunk = session.get(UploadChunk, (upload_id, index))
    if chunk is None:
        chunk = UploadChunk(upload_id=upload_id, idx=index, size=len(body), sha256=digest)
        session.add(chunk)
    else:
        chunk.size = len(body)
        chunk.sha256 = digest
    row.updated_at = utcnow()
    session.commit()
    return {"index": index, "received": True, "sha256": digest}


@router.post("/uploads/{upload_id}/complete")
def complete_upload(
    upload_id: str,
    user: User = Depends(require_perm("upload")),
    session: Session = Depends(get_session),
) -> dict:
    settings = get_settings()
    row = _session_or_404(session, upload_id, user)
    if row.status == "done":
        raise HTTPException(status.HTTP_409_CONFLICT, detail="上传已完成")
    received = session.execute(
        select(func.count(UploadChunk.idx)).where(UploadChunk.upload_id == upload_id)
    ).scalar() or 0
    if received < row.total_chunks:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail=f"upload_incomplete: 已收 {received}/{row.total_chunks}",
        )

    directory = _chunk_dir(upload_id)
    assembled = directory / "assembled"
    digest = hashlib.sha256()
    written = 0
    with open(assembled, "wb") as out:
        for index in range(row.total_chunks):
            part = _chunk_path(upload_id, index)
            if not part.exists():
                raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=f"upload_incomplete: 缺少分片 {index}")
            data = part.read_bytes()
            digest.update(data)
            out.write(data)
            written += len(data)
    if written != row.size:
        assembled.unlink(missing_ok=True)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="合并后大小与声明不一致")

    target = storage.unique_target(settings.inbox_dir / row.file_name)
    # 必须允许跨卷：/data/tmp 与 /data/mount 在 Docker 里是两个独立挂载，
    # 同卷 rename 会抛 EXDEV；force_hash=True 时退化为复制+校验+删源。
    storage.move(assembled, target, force_hash=True)
    row.status = "done"
    row.updated_at = utcnow()
    for part in directory.glob("*.part"):
        part.unlink(missing_ok=True)
    enqueue(session, "scan_inbox", {"trigger": "upload"}, created_by=user.id)
    session.commit()
    return {
        "ok": True,
        "path": storage.to_rel(target),
        "size": written,
        "sha256": digest.hexdigest(),
    }


@router.delete("/uploads/{upload_id}")
def cancel_upload(
    upload_id: str,
    user: User = Depends(require_perm("upload")),
    session: Session = Depends(get_session),
) -> dict:
    row = _session_or_404(session, upload_id, user)
    directory = _chunk_dir(upload_id)
    if directory.exists():
        for path in directory.iterdir():
            path.unlink(missing_ok=True)
        directory.rmdir()
    session.query(UploadChunk).filter(UploadChunk.upload_id == upload_id).delete()
    session.delete(row)
    session.commit()
    return {"ok": True}