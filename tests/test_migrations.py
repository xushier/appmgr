"""迁移基线（P0-1）：alembic upgrade 可重复执行、schema 与模型一致。"""

from __future__ import annotations

import pytest
from sqlalchemy import inspect


@pytest.fixture()
def fresh(tmp_path, monkeypatch):
    """不预建表的环境，专门用于验证迁移本身。"""
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_MOUNT_ROOT", str(tmp_path / "mount"))
    monkeypatch.setenv("APP_SECRET_KEY", "test-secret-key-for-migrations")
    monkeypatch.setenv("APP_AUTO_MIGRATE", "0")
    monkeypatch.setenv("APP_MIGRATION_BACKUP", "0")

    from app import config, db

    config.reset()
    config.set_current(config.load())
    db.dispose()
    db.configure()
    settings = config.get_settings()
    settings.db_dir.mkdir(parents=True, exist_ok=True)
    yield settings

    db.dispose()
    config.reset()


def test_alembic_upgrade_creates_schema(fresh):
    from app import migrations_runner
    from app.db import get_engine
    from app.models import Base

    migrations_runner.upgrade()

    engine = get_engine()
    tables = set(inspect(engine).get_table_names())
    expected = set(Base.metadata.tables)
    assert expected <= tables, f"缺少表: {expected - tables}"
    assert "alembic_version" in tables
    assert migrations_runner.current() is not None


def test_migration_is_idempotent(fresh):
    from app import migrations_runner

    migrations_runner.upgrade()
    first = migrations_runner.current()
    migrations_runner.upgrade()
    assert migrations_runner.current() == first


def test_migration_adds_partial_unique_index(fresh):
    from app import migrations_runner
    from app.db import get_engine

    migrations_runner.upgrade()
    engine = get_engine()
    with engine.connect() as conn:
        rows = conn.exec_driver_sql("SELECT name, sql FROM sqlite_master WHERE type='index'").all()
    sql = {row[0]: (row[1] or "") for row in rows}
    assert "uq_artifacts_active_file" in sql
    assert "WHERE status = 'active'" in sql["uq_artifacts_active_file"]


def test_backup_written_before_reupgrade(fresh, monkeypatch):
    from app import config, migrations_runner

    migrations_runner.upgrade()  # 首次建库，无备份
    monkeypatch.setenv("APP_MIGRATION_BACKUP", "1")
    config.set_current(config.load())

    migrations_runner.upgrade()  # 已有库文件 → 应备份
    backups = list(fresh.backup_dir.glob("appmanager-*.db"))
    assert len(backups) == 1


def test_backup_keeps_last_three(fresh, monkeypatch):
    from app import config, migrations_runner

    migrations_runner.upgrade()
    monkeypatch.setenv("APP_MIGRATION_BACKUP", "1")
    config.set_current(config.load())
    for _ in range(4):
        migrations_runner.upgrade()
    backups = list(fresh.backup_dir.glob("appmanager-*.db"))
    assert len(backups) == 3, "迁移备份最多保留 3 份"