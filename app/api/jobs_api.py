"""任务中心（设计 §8.4 / §8.8）：列表、详情、取消、SSE。"""

from __future__ import annotations

import asyncio
import json
from typing import AsyncIterator

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Job, Operation, User
from ..services.jobs import cancel_pending, run_once
from .deps import get_current_user, get_session
from .serializers import iso, job_out

router = APIRouter(tags=["jobs"])


def _scoped(stmt, user: User):
    if user.role == "admin":
        return stmt
    return stmt.where(Job.created_by == user.id)


@router.get("/jobs")
def list_jobs(
    status_: str | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    stmt = _scoped(select(Job), user)
    if status_:
        stmt = stmt.where(Job.status == status_)
    total = session.execute(select(func.count()).select_from(stmt.subquery())).scalar() or 0
    rows = session.execute(
        stmt.order_by(Job.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).scalars().all()

    # 一次取回本页涉及的操作记录，列表里才能显示“整理前 → 整理后”
    op_map: dict[int, list[Operation]] = {}
    if rows:
        ops = session.execute(
            select(Operation).where(Operation.job_id.in_([j.id for j in rows])).order_by(Operation.id)
        ).scalars().all()
        for op in ops:
            op_map.setdefault(op.job_id, []).append(op)

    return {
        "items": [job_out(j, op_map.get(j.id)) for j in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.post("/jobs/clear")
def clear_jobs(
    status_: str | None = Query(default=None, alias="status"),
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    """清除已结束的任务（成功/失败/已取消）。运行中的任务不会被删除。"""
    from sqlalchemy import delete

    stmt = delete(Job).where(Job.status.in_(["success", "failed", "canceled"]))
    if status_ in {"success", "failed", "canceled"}:
        stmt = stmt.where(Job.status == status_)
    if user.role != "admin":
        stmt = stmt.where(Job.created_by == user.id)
    result = session.execute(stmt)
    session.commit()
    return {"removed": result.rowcount or 0}


@router.get("/jobs/{job_id}")
def get_job(
    job_id: int,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    job = session.get(Job, job_id)
    if job is None or (user.role != "admin" and job.created_by != user.id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="任务不存在")
    ops = session.execute(select(Operation).where(Operation.job_id == job.id).order_by(Operation.id)).scalars().all()
    return job_out(job, ops)


@router.post("/jobs/{job_id}/cancel")
def cancel_job(
    job_id: int,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    job = session.get(Job, job_id)
    if job is None or (user.role != "admin" and job.created_by != user.id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="任务不存在")
    if not cancel_pending(session, job):
        raise HTTPException(status.HTTP_409_CONFLICT, detail="任务已结束，无法取消")
    session.commit()
    return {"ok": True, "status": job.status, "cancel_requested": job.cancel_requested}


@router.post("/jobs/{job_id}/run")
def run_job_now(
    job_id: int,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    """开发/测试用：立即同步执行一个 pending 任务。"""
    job = session.get(Job, job_id)
    if job is None or (user.role != "admin" and job.created_by != user.id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="任务不存在")
    if job.status != "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, detail="只有 pending 任务可以立即执行")
    job.available_at = None
    session.commit()
    worked = run_once()
    session.expire_all()
    return {"worked": worked, "job": job_out(session.get(Job, job.id))}


@router.get("/jobs/stream")
async def stream_jobs(
    request: Request,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    async def events() -> AsyncIterator[str]:
        last = 0
        while True:
            if await request.is_disconnected():
                break
            stmt = _scoped(select(Job).where(Job.id > last), user).order_by(Job.id.desc()).limit(20)
            fresh = session.execute(stmt).scalars().all()
            if fresh:
                last = max(job.id for job in fresh)
                payload = json.dumps([job_out(j) for j in fresh], ensure_ascii=False)
                yield f"event: jobs\ndata: {payload}\n\n"
            else:
                yield ": keep-alive\n\n"
            session.expire_all()
            await asyncio.sleep(3)

    return StreamingResponse(events(), media_type="text/event-stream")