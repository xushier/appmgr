"""独立 worker 入口：python -m app.worker"""

from __future__ import annotations

import logging
import signal
import threading

from .config import get_settings
from .db import configure, session_scope
from .services import handlers  # noqa: F401 - 注册内置 handler
from .services.jobs import requeue_stale, run_forever


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    log = logging.getLogger("worker")
    settings = get_settings()
    if not settings.worker_enabled:
        log.warning("APP_WORKER_ENABLED=false，worker 不启动")
        return 0
    configure()
    with session_scope() as session:
        recovered = requeue_stale(session)
    if recovered:
        log.info("回收僵尸任务 %s 个", recovered)

    stop = threading.Event()

    def _handle(*_args):
        log.info("收到退出信号，停止 worker")
        stop.set()

    signal.signal(signal.SIGINT, _handle)
    signal.signal(signal.SIGTERM, _handle)
    log.info("worker 启动")
    run_forever(stop)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())