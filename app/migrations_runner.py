"""Alembic 迁移执行器（设计 §14.4）。"""

from __future__ import annotations

import logging
import shutil
import time
from pathlib import Path

from alembic import command
from alembic.config import Config

from .config import get_settings

log = logging.getLogger(__name__)

ALEMBIC_INI = Path(__file__).resolve().parent.parent / "alembic.ini"


def backup_sqlite() -> Path | None:
    settings = get_settings()
    if not settings.db_url.startswith("sqlite"):
        log.warning("非 SQLite 数据库，请自行使用 pg_dump 备份")
        return None
    db_path = settings.db_dir / "appmanager.db"
    if not db_path.exists():
        return None
    settings.backup_dir.mkdir(parents=True, exist_ok=True)
    target = settings.backup_dir / f"appmanager-{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time()*1000)%1000:03d}.db"
    shutil.copy2(db_path, target)
    backups = sorted(settings.backup_dir.glob("appmanager-*.db"))
    for stale in backups[:-3]:
        stale.unlink(missing_ok=True)
    return target


def _config() -> Config:
    settings = get_settings()
    config = Config(str(ALEMBIC_INI))
    config.set_main_option("script_location", str(Path(__file__).resolve().parent / "migrations"))
    config.set_main_option("sqlalchemy.url", settings.db_url.replace("%", "%%"))
    return config


def upgrade() -> None:
    settings = get_settings()
    if settings.migration_backup:
        backup = backup_sqlite()
        if backup:
            log.info("迁移前备份: %s", backup)
    command.upgrade(_config(), "head")


def current() -> str | None:
    from sqlalchemy import text

    from .db import get_engine

    try:
        with get_engine().connect() as conn:
            row = conn.execute(text("SELECT version_num FROM alembic_version")).first()
        return row[0] if row else None
    except Exception:  # noqa: BLE001
        return None