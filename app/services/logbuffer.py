"""系统日志环形缓冲：把 logging 记录留在内存里给前端「系统日志」看。

只保留最近 N 条、单条消息截断，避免占内存；进程内单实例即可。
"""

from __future__ import annotations

import collections
import datetime as dt
import logging
import threading

MAX_RECORDS = 800
MAX_MESSAGE = 4000

_lock = threading.Lock()
_records: collections.deque[dict] = collections.deque(maxlen=MAX_RECORDS)
_sequence = 0


class RingBufferHandler(logging.Handler):
    def __init__(self, level: int = logging.INFO) -> None:
        super().__init__(level)

    def emit(self, record: logging.LogRecord) -> None:
        global _sequence
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001 - 格式化失败不能让日志系统炸掉
            message = str(record.msg)
        if record.exc_info:
            try:
                message = f"{message}\n{logging.Formatter().formatException(record.exc_info)}"
            except Exception:  # noqa: BLE001
                pass
        entry = {
            "time": dt.datetime.fromtimestamp(record.created, dt.timezone.utc)
            .replace(tzinfo=None)
            .isoformat()
            + "Z",
            "level": record.levelname,
            "logger": record.name,
            "message": message[:MAX_MESSAGE],
            "thread": record.threadName,
        }
        with _lock:
            _sequence += 1
            entry["seq"] = _sequence
            _records.append(entry)


def install(level: int = logging.INFO) -> RingBufferHandler:
    """挂上环形缓冲（幂等）。

    注意：alembic 的 env.py 里 `fileConfig()` 会把 root logger 的 handler 清掉、
    级别改回 WARNING —— 所以迁移执行完之后要再调一次本函数，
    否则「系统日志」页就再也收不到日志了。
    """
    root = logging.getLogger()
    for existing in list(root.handlers):
        if isinstance(existing, RingBufferHandler):
            root.removeHandler(existing)
    handler = RingBufferHandler(level)
    root.addHandler(handler)
    if root.level > level or root.level == logging.NOTSET:
        root.setLevel(level)
    return handler


def recent(limit: int = 200, level: str | None = None, after: int | None = None) -> list[dict]:
    with _lock:
        items = list(_records)
    if after is not None:
        items = [item for item in items if item["seq"] > after]
    if level:
        wanted = level.upper()
        items = [item for item in items if item["level"] == wanted]
    return items[-limit:]


def sequence() -> int:
    with _lock:
        return _sequence