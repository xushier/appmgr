"""FastAPI 应用（设计 §2）。"""

from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from .api import api_router
from .config import get_settings
from .db import configure, session_scope
from .models import utcnow
from .services import legacy_dirs, logbuffer, storage
from .services.jobs import requeue_stale, run_forever

log = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"


def _start_scheduler(stop: threading.Event) -> object | None:
    try:
        from apscheduler.schedulers.background import BackgroundScheduler

        from .services import fsmonitor, handlers  # noqa: F401 - 注册 handler
        from .services.jobs import enqueue
        from .models import LinkWatch, Source
        from sqlalchemy import select
    except Exception as exc:  # noqa: BLE001 - 调度器是可选项
        log.warning("调度器不可用: %s", exc)
        return None

    settings = get_settings()
    scheduler = BackgroundScheduler(timezone=settings.tz, daemon=True)

    # 每个来源的上次入队时间，用于“按来源间隔”判定。
    # 启动时从库里恢复，否则每次重启都会把全部来源当成“到期”，刷出一串重复扫描。
    from .models import Job

    with session_scope() as _session:
        last_scan_inbox = _session.execute(
            select(Job.finished_at)
            .where(Job.type == "scan_inbox", Job.finished_at.is_not(None))
            .order_by(Job.finished_at.desc())
            .limit(1)
        ).scalar()
        last_inbox = [last_scan_inbox.timestamp() if last_scan_inbox else 0.0]
        last_enqueued: dict[int, float] = {
            row.id: (row.last_scan_at.timestamp() if row.last_scan_at else 0.0)
            for row in _session.execute(select(Source).where(Source.is_active.is_(True))).scalars()
        }

    def scan_tick() -> None:
        """每分钟判定一次：哪些来源/收件箱已经到期，需要入队扫描。"""
        if not settings.worker_enabled:
            return
        import time as _time

        now = _time.time()
        with session_scope() as session:
            sources = session.execute(select(Source).where(Source.is_active.is_(True))).scalars().all()
            for source in sources:
                if not source.auto_scan or not source.is_active:
                    continue
                interval = source.scan_interval_minutes or max(settings.scan_interval_minutes, 1)
                if now - last_enqueued.get(source.id, 0.0) >= interval * 60:
                    if not fsmonitor.has_active_scan(session, source.id):
                        enqueue(session, "scan_source", {"source_id": source.id, "trigger": "schedule"})
                    last_enqueued[source.id] = now
            if now - last_inbox[0] >= max(settings.scan_interval_minutes, 1) * 60:
                enqueue(session, "scan_inbox", {"trigger": "schedule"})
                enqueue(session, "reconcile_library", {"trigger": "schedule"})
                last_inbox[0] = now

    def watch_tick() -> None:
        """每 15 秒做一次稳定检测；只对开启了实时监控的来源生效。"""
        if not settings.worker_enabled:
            return
        try:
            with session_scope() as session:
                fsmonitor.tick(session)
        except Exception as exc:  # noqa: BLE001 - 监控失败不能拖垮服务
            log.warning("实时监控轮询失败: %s", exc)

    def link_tick() -> None:
        """每分钟看一遍链接监控：到期（按各自的 interval_minutes）就入队检查。"""
        if not settings.worker_enabled:
            return
        from .models import LinkWatch

        now = utcnow()
        with session_scope() as session:
            watches = session.execute(
                select(LinkWatch).where(LinkWatch.enabled.is_(True))
            ).scalars().all()
            for watch in watches:
                interval = max(watch.interval_minutes or 60, 1) * 60
                if watch.last_checked_at and (now - watch.last_checked_at).total_seconds() < interval:
                    continue
                from .services.jobs import enqueue

                enqueue(session, "check_link", {"watch_id": watch.id, "trigger": "schedule"})
            session.commit()

    def purge_tick() -> None:
        if not settings.worker_enabled:
            return
        with session_scope() as session:
            enqueue(session, "purge_trash", {"trigger": "schedule"})

    scheduler.add_job(scan_tick, "interval", minutes=1, id="scan")
    scheduler.add_job(watch_tick, "interval", seconds=15, id="watch")
    scheduler.add_job(link_tick, "interval", minutes=1, id="links")
    scheduler.add_job(purge_tick, "cron", hour=4, minute=30, id="purge")
    scheduler.start()
    stop.clear()
    return scheduler


def create_app(*, run_worker: bool | None = None, migrate: bool | None = None) -> FastAPI:
    settings = get_settings()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # 系统日志页读的就是这个内存缓冲；第三方插件的样板输出压到 WARNING
    for noisy in ("alembic.runtime.plugins", "apscheduler.executors.default", "httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    logbuffer.install(logging.INFO)
    configure()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        do_migrate = settings.auto_migrate if migrate is None else migrate
        if do_migrate:
            try:
                from . import migrations_runner

                migrations_runner.upgrade()
            except Exception as exc:  # noqa: BLE001
                log.error("数据库迁移失败: %s", exc)
                app.state.migration_failed = str(exc)
            # alembic 的 fileConfig 会把 root logger 的 handler 清掉、级别压回 WARNING，
            # 迁移完要重新装一次环形缓冲，否则系统日志页收不到后面的日志。
            logbuffer.install(logging.INFO)

        # 旧版默认受管目录名一次性改名（inbox→待整理、Z→软件库）。
        # 必须在 ensure_layout 之前：一旦新目录被建出来，改名就会被跳过。
        try:
            with session_scope() as session:
                legacy_dirs.rename_legacy_dirs(session)
        except Exception as exc:  # noqa: BLE001 - 迁移失败不阻断启动
            log.warning("旧目录名迁移失败: %s", exc)

        storage.ensure_layout()
        storage.probe_hardlink(force=True)
        from .services import handlers  # noqa: F401 - 无论是否启动 worker 都要注册 handler

        with session_scope() as session:
            requeue_stale(session)

        stop = threading.Event()
        thread = None
        should_work = settings.worker_enabled if run_worker is None else run_worker
        if should_work:
            thread = threading.Thread(target=run_forever, args=(stop,), name="worker", daemon=True)
            thread.start()
        scheduler = _start_scheduler(stop) if should_work else None
        app.state.worker_stop = stop
        app.state.scheduler = scheduler
        try:
            yield
        finally:
            stop.set()
            if scheduler is not None:
                scheduler.shutdown(wait=False)
            if thread is not None:
                thread.join(timeout=5)

    app = FastAPI(title="App Manager", version="0.2", lifespan=lifespan)
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_origins),
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )
    app.include_router(api_router, prefix="/api")

    @app.exception_handler(storage.PathEscape)
    async def _path_escape(_: Request, exc: storage.PathEscape):
        return JSONResponse(status_code=400, content={"detail": str(exc), "code": "path_escape"})

    @app.exception_handler(storage.StorageReadOnly)
    async def _read_only(_: Request, exc: storage.StorageReadOnly):
        return JSONResponse(status_code=409, content={"detail": str(exc), "code": "storage_readonly"})

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa(full_path: str):
        if full_path.startswith("api"):
            return JSONResponse(status_code=404, content={"detail": "not found"})
        candidate = STATIC_DIR / full_path
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        index = STATIC_DIR / "index.html"
        if index.exists():
            return HTMLResponse(index.read_text(encoding="utf-8"))
        return JSONResponse(status_code=503, content={"detail": "前端资源未构建"})

    return app
