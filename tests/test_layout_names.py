"""受管目录名统一：默认 待整理 / 软件库 / .appmanager，以及旧版 inbox / Z 的迁移。"""

from __future__ import annotations

import pytest


@pytest.fixture()
def bare_env(tmp_path, monkeypatch):
    """和 conftest 的 env 类似，但**不**固定 APP_INBOX_DIR / APP_LIBRARY_DIR（走默认名）。"""
    data = tmp_path / "data"
    mount = tmp_path / "mount"
    monkeypatch.setenv("APP_DATA_DIR", str(data))
    monkeypatch.setenv("APP_MOUNT_ROOT", str(mount))
    monkeypatch.setenv("APP_SECRET_KEY", "test-secret-key-for-layout-names")
    monkeypatch.setenv("APP_WORKER_ENABLED", "0")
    monkeypatch.setenv("APP_PARSER_SUBPROCESS", "0")
    monkeypatch.setenv("APP_AUTO_MIGRATE", "0")
    monkeypatch.setenv("APP_MIGRATION_BACKUP", "0")
    for key in ("APP_INBOX_DIR", "APP_LIBRARY_DIR", "APP_INTERNAL_DIR"):
        monkeypatch.delenv(key, raising=False)

    from app import config, db
    from app.models import Base

    config.reset()
    config.set_current(config.load())
    db.dispose()
    engine = db.configure()
    Base.metadata.create_all(engine)
    mount.mkdir(parents=True, exist_ok=True)

    yield {"settings": config.get_settings(), "data": data, "mount": mount}

    db.dispose()
    config.reset()


def test_default_managed_dir_names(bare_env):
    s = bare_env["settings"]
    assert s.inbox_name == "待整理"
    assert s.library_name == "软件库"
    assert s.internal_name == ".appmanager"


def test_app_root_template_uses_library_name(bare_env):
    from app.services import naming

    root = naming.app_root("Foo Tool", "开发工具", None, set())
    assert root == "软件库/开发工具/Foo Tool"


def test_library_placeholder_can_be_used_in_templates(bare_env):
    from app.services import naming

    ctx = naming.build_context(
        app_name="Foo", developer=None, app_group=None, version="1.0",
        platform="windows", arch="x64", item_name=None, category="official_installer",
    )
    assert ctx["library"] == "软件库"
    assert naming.lint_template("{library}/{app}") == []


def test_legacy_dirs_are_renamed_and_db_paths_rewritten(bare_env):
    from sqlalchemy import select

    from app.models import App, File, Operation, Setting
    from app.services import legacy_dirs, storage

    mount = bare_env["mount"]
    (mount / "inbox").mkdir()
    (mount / "inbox" / "a.exe").write_bytes(b"x")
    (mount / "Z" / "开发工具" / "Foo").mkdir(parents=True)
    (mount / "Z" / "开发工具" / "Foo" / "Foo_1.0.exe").write_bytes(b"y")

    from app.db import session_factory

    session = session_factory()()
    try:
        session.add(File(path="Z/开发工具/Foo/Foo_1.0.exe", original_name="Foo_1.0.exe"))
        session.add(File(path="inbox/a.exe", original_name="a.exe"))
        session.add(App(name="Foo", sort_name="foo", target_dir="Z/开发工具/Foo"))
        session.add(
            Operation(
                action="organize",
                target_type="artifact",
                target_id=1,
                before={"path": "inbox/a.exe", "file_id": 2},
                after={"path": "Z/开发工具/Foo/Foo_1.0.exe", "file_id": 1},
                status="done",
            )
        )
        session.add(Setting(key="naming", value={"app_root_template": "Z/{app_group?}/{app}"}))
        session.commit()

        moved = legacy_dirs.rename_legacy_dirs(session)
        assert moved == {"inbox": "待整理", "Z": "软件库"}

        # 磁盘：目录已改名
        assert (mount / "待整理" / "a.exe").exists()
        assert (mount / "软件库" / "开发工具" / "Foo" / "Foo_1.0.exe").exists()
        assert not (mount / "inbox").exists()
        assert not (mount / "Z").exists()

        # DB：路径前缀全部改写
        paths = {f.original_name: f.path for f in session.execute(select(File)).scalars()}
        assert paths["a.exe"] == "待整理/a.exe"
        assert paths["Foo_1.0.exe"] == "软件库/开发工具/Foo/Foo_1.0.exe"

        app = session.execute(select(App)).scalars().one()
        assert app.target_dir == "软件库/开发工具/Foo"

        op = session.execute(select(Operation)).scalars().one()
        assert op.before["path"] == "待整理/a.exe"
        assert op.after["path"] == "软件库/开发工具/Foo/Foo_1.0.exe"

        naming_setting = session.get(Setting, "naming")
        assert naming_setting.value["app_root_template"] == "软件库/{app_group?}/{app}"

        # 幂等：再跑一次什么都不做
        assert legacy_dirs.rename_legacy_dirs(session) == {}

        # 老名字现在能通过路径校验（不再是受管目录）
        assert storage.resolve("待整理/a.exe").exists()
    finally:
        session.close()


def test_env_pinned_names_are_not_migrated(bare_env, monkeypatch):
    """用户显式把目录名设成 inbox / Z 时，不能擅自改名。"""
    monkeypatch.setenv("APP_INBOX_DIR", "inbox")
    monkeypatch.setenv("APP_LIBRARY_DIR", "Z")

    from app import config

    config.set_current(config.load())
    assert config.get_settings().inbox_name == "inbox"

    mount = bare_env["mount"]
    (mount / "inbox").mkdir()
    (mount / "Z").mkdir()

    from app.db import session_factory

    from app.services import legacy_dirs

    session = session_factory()()
    try:
        assert legacy_dirs.rename_legacy_dirs(session) == {}
        assert (mount / "inbox").exists() and (mount / "Z").exists()
    finally:
        session.close()


def test_default_mount_root_is_beside_data_dir(monkeypatch):
    """挂载根默认在容器根下（/mount），不在 /data 里面。"""
    monkeypatch.delenv("APP_MOUNT_ROOT", raising=False)
    monkeypatch.delenv("APP_DATA_DIR", raising=False)
    monkeypatch.setenv("APP_SECRET_KEY", "test-secret-key-for-mount-root")

    from app import config

    config.reset()
    settings = config.load()
    try:
        assert settings.mount_root.name == "mount"
        assert settings.data_dir.name == "data"
        assert settings.data_dir not in settings.mount_root.parents
        assert settings.mount_root not in settings.data_dir.parents
    finally:
        config.reset()
