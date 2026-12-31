"""任务队列（P0-2）：原子认领、租约回收、退避重试。"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import select

from app.models import Job, utcnow
from app.services import jobs as job_service


def test_enqueue_and_claim_once(session):
    job = job_service.enqueue(session, "reconcile_library", {"x": 1})
    session.commit()

    first = job_service.claim(session, "w1")
    assert first is not None and first.id == job.id
    assert first.status == "running"
    assert first.attempts == 1

    second = job_service.claim(session, "w2")
    assert second is None, "同一任务不能被两个 worker 认领"


def test_claim_respects_available_at(session):
    job = job_service.enqueue(session, "reconcile_library", available_at=utcnow() + dt.timedelta(hours=1))
    session.commit()
    assert job_service.claim(session, "w1") is None

    job.available_at = utcnow() - dt.timedelta(seconds=1)
    session.commit()
    assert job_service.claim(session, "w1") is not None


def test_claim_priority_order(session):
    low = job_service.enqueue(session, "reconcile_library", priority=200)
    high = job_service.enqueue(session, "scan_inbox", priority=1)
    session.commit()
    claimed = job_service.claim(session, "w1")
    assert claimed.id == high.id
    assert low.id != claimed.id


def test_requeue_stale(session):
    job = job_service.enqueue(session, "reconcile_library")
    session.commit()
    claimed = job_service.claim(session, "w1")
    claimed.lease_until = utcnow() - dt.timedelta(minutes=10)
    session.commit()

    recovered = job_service.requeue_stale(session)
    assert recovered == 1
    refreshed = session.get(Job, job.id)
    assert refreshed.status == "pending"
    assert refreshed.claimed_by is None
    assert "requeued after crash" in (refreshed.error or "")


def test_heartbeat_detects_lost_lease(session):
    job = job_service.enqueue(session, "reconcile_library")
    session.commit()
    claimed = job_service.claim(session, "w1")
    assert job_service.heartbeat(session, claimed.id, "w1") is True
    assert job_service.heartbeat(session, claimed.id, "other-worker") is False


def test_success_and_retry_paths(session):
    original = dict(job_service.HANDLERS)
    job_service.HANDLERS["reconcile_library"] = lambda ctx: {"ok": True}

    def boom(ctx):
        raise RuntimeError("handler exploded")

    try:
        job = job_service.enqueue(session, "reconcile_library")
        session.commit()
        assert job_service.run_once("w1") is True
        session.expire_all()
        assert session.get(Job, job.id).status == "success"

        job_service.HANDLERS["scan_inbox"] = boom
        job = job_service.enqueue(session, "scan_inbox")
        session.commit()
        assert job_service.run_once("w1") is True
        session.expire_all()
        failing = session.get(Job, job.id)
        assert failing.status == "pending", "未到上限应重试"
        assert failing.available_at is not None
        assert "handler exploded" in (failing.error or "")

        failing.available_at = None
        failing.attempts = failing.max_attempts
        session.commit()
        job_service.run_once("w1")
        session.expire_all()
        assert session.get(Job, job.id).status == "failed"
    finally:
        job_service.HANDLERS.clear()
        job_service.HANDLERS.update(original)


def test_unknown_type_fails(session):
    job = job_service.enqueue(session, "no_such_job")
    session.commit()
    job_service.run_once("w1")
    session.expire_all()
    row = session.get(Job, job.id)
    assert row.status == "failed"
    assert "未注册" in (row.error or "")


def test_cancel_pending(session):
    job = job_service.enqueue(session, "scan_inbox")
    session.commit()
    assert job_service.cancel_pending(session, job) is True
    session.commit()
    assert job.status == "canceled"
    rows = session.execute(select(Job).where(Job.status == "pending")).scalars().all()
    assert rows == []