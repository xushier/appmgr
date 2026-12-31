"""DB 队列（设计 §7.1）：乐观锁认领、租约心跳、失败退避、僵尸回收。"""

from __future__ import annotations

import datetime as dt
import logging
import os
import socket
import threading
from collections.abc import Callable
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import session_scope
from ..models import Job, utcnow

log = logging.getLogger(__name__)

HANDLERS: dict[str, Callable[["JobContext"], Any]] = {}

BACKOFF_BASE = 30
BACKOFF_MAX = 600


class Canceled(Exception):
    pass


def register(job_type: str):
    def wrapper(func: Callable[["JobContext"], Any]):
        HANDLERS[job_type] = func
        return func

    return wrapper


def worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{threading.get_ident()}"


def enqueue(
    session: Session,
    job_type: str,
    payload: dict[str, Any] | None = None,
    *,
    priority: int = 100,
    created_by: int | None = None,
    available_at: dt.datetime | None = None,
) -> Job:
    job = Job(
        type=job_type,
        payload=payload or {},
        priority=priority,
        created_by=created_by,
        available_at=available_at,
    )
    session.add(job)
    session.flush()
    return job


_CLAIM_SQL = text(
    """
    UPDATE jobs
       SET status = 'running',
           started_at = :now,
           attempts = attempts + 1,
           claimed_by = :worker,
           lease_until = :lease
     WHERE id = :id
       AND status = 'pending'
    """
)

_SELECT_NEXT = text(
    """
    SELECT id FROM jobs
     WHERE status = 'pending'
       AND (available_at IS NULL OR available_at <= :now)
     ORDER BY priority, created_at
     LIMIT 1
    """
)


def claim(session: Session, claimed_by: str | None = None) -> Job | None:
    """认领一个任务。

    两步但原子：先取候选 id，再用 `WHERE id=:id AND status='pending'` 更新；
    `rowcount=0` 说明被别的执行者抢先，属于正常竞争。SQLite 的 UPDATE 本身
    持写锁，PG 下同样安全（无 FOR UPDATE 也够，因为条件重判）。
    """
    settings = get_settings()
    now = utcnow()
    worker = claimed_by or worker_id()
    lease = now + dt.timedelta(seconds=settings.job_lease_seconds)

    candidate = session.execute(_SELECT_NEXT, {"now": now}).scalar_one_or_none()
    if candidate is None:
        session.rollback()
        return None

    result = session.execute(
        _CLAIM_SQL, {"id": candidate, "now": now, "worker": worker, "lease": lease}
    )
    if result.rowcount != 1:
        session.rollback()
        return None
    session.commit()
    session.expire_all()  # UPDATE 绕过了 ORM，必须让身份映射失效
    return session.get(Job, candidate)


def heartbeat(session: Session, job_id: int, claimed_by: str) -> bool:
    settings = get_settings()
    result = session.execute(
        text(
            "UPDATE jobs SET lease_until = :lease WHERE id = :id AND claimed_by = :worker AND status = 'running'"
        ),
        {"lease": utcnow() + dt.timedelta(seconds=settings.job_lease_seconds), "id": job_id, "worker": claimed_by},
    )
    session.commit()
    return result.rowcount == 1


def requeue_stale(session: Session) -> int:
    """回收租约过期的 running 任务（进程崩溃/被杀）。"""
    result = session.execute(
        text(
            """
            UPDATE jobs
               SET status = 'pending',
                   available_at = :now,
                   claimed_by = NULL,
                   lease_until = NULL,
                   error = COALESCE(error, '') || '[requeued after crash]'
             WHERE status = 'running'
               AND (lease_until IS NULL OR lease_until < :now)
            """
        ),
        {"now": utcnow()},
    )
    session.commit()
    session.expire_all()
    return result.rowcount


def cancel_pending(session: Session, job: Job) -> bool:
    if job.status == "pending":
        job.status = "canceled"
        job.finished_at = utcnow()
        return True
    if job.status == "running":
        job.cancel_requested = True
        return True
    return False


def finish(
    session: Session,
    job: Job,
    *,
    status: str,
    result: dict[str, Any] | None = None,
    error: str | None = None,
) -> None:
    job.status = status
    job.finished_at = utcnow()
    job.result = result
    if error:
        job.error = error[:8000]
    if status in {"success", "failed", "canceled"}:
        job.claimed_by = None
        job.lease_until = None


def _retry_or_fail(session: Session, job: Job, exc: Exception) -> None:
    message = f"{type(exc).__name__}: {exc}"
    if job.attempts < job.max_attempts:
        delay = min(BACKOFF_BASE * (2 ** max(job.attempts - 1, 0)), BACKOFF_MAX)
        job.status = "pending"
        job.available_at = utcnow() + dt.timedelta(seconds=delay)
        job.claimed_by = None
        job.lease_until = None
        job.error = message[:8000]
        log.warning("任务 %s 第 %s 次失败，%ss 后重试: %s", job.id, job.attempts, delay, message)
    else:
        finish(session, job, status="failed", error=message)
        log.error("任务 %s 最终失败: %s", job.id, message)


class JobContext:
    """传给 handler 的上下文：进度上报、取消检查、心跳。"""

    def __init__(self, session: Session, job: Job) -> None:
        self.session = session
        self.job = job
        self.claimed_by = job.claimed_by or worker_id()
        self._last_beat = utcnow()

    @property
    def payload(self) -> dict[str, Any]:
        return dict(self.job.payload or {})

    @property
    def canceled(self) -> bool:
        self.session.refresh(self.job, ["cancel_requested"])
        return bool(self.job.cancel_requested)

    def check_cancel(self) -> None:
        if self.canceled:
            raise Canceled()

    def set_total(self, total: int) -> None:
        self.job.total = total
        self.session.commit()

    def progress(self, current: int, total: int | None = None) -> None:
        self.job.progress = current
        if total is not None:
            self.job.total = total
        self.session.commit()
        self.beat()

    def beat(self) -> None:
        now = utcnow()
        if (now - self._last_beat).total_seconds() < max(get_settings().job_lease_seconds / 3, 5):
            return
        if not heartbeat(self.session, self.job.id, self.claimed_by):
            raise Canceled("任务租约已丢失")
        self._last_beat = now


def run_once(claimed_by: str | None = None) -> bool:
    """认领并执行一个任务；无任务可做返回 False。"""
    with session_scope() as session:
        job = claim(session, claimed_by)
        if job is None:
            return False
    with session_scope() as session:
        job = session.get(Job, job.id)
        if job is None:
            return True
        handler = HANDLERS.get(job.type)
        ctx = JobContext(session, job)
        if handler is None:
            finish(session, job, status="failed", error=f"未注册的任务类型: {job.type}")
            session.commit()
            return True
        try:
            result = handler(ctx) or {}
            session.refresh(job)
            if job.cancel_requested:
                finish(session, job, status="canceled", result=result)
                log.info("任务取消 #%s %s", job.id, job.type)
            else:
                finish(session, job, status="success", result=result)
                elapsed = ""
                if job.started_at and job.finished_at:
                    elapsed = f" 用时 {int((job.finished_at - job.started_at).total_seconds() * 1000)}ms"
                log.info("任务完成 #%s %s%s", job.id, job.type, elapsed)
            session.commit()
        except Canceled:
            session.rollback()
            session.refresh(job)
            finish(session, job, status="canceled")
            session.commit()
        except Exception as exc:  # noqa: BLE001 - 任务失败必须落库
            session.rollback()
            session.refresh(job)
            _retry_or_fail(session, job, exc)
            log.warning("任务失败 #%s %s: %s", job.id, job.type, exc)
            session.commit()
    return True


def run_forever(stop_event: threading.Event, idle_sleep: float = 1.0) -> None:
    me = worker_id()
    while not stop_event.is_set():
        try:
            worked = run_once(me)
        except Exception:  # pragma: no cover - 保护循环
            log.exception("worker 循环异常")
            worked = False
        if not worked:
            stop_event.wait(idle_sleep)