from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture()
def env(tmp_path, monkeypatch):
    data = tmp_path / "data"
    mount = tmp_path / "mount"
    monkeypatch.setenv("APP_DATA_DIR", str(data))
    monkeypatch.setenv("APP_MOUNT_ROOT", str(mount))
    monkeypatch.setenv("APP_SECRET_KEY", "test-secret-key-for-unit-tests")
    monkeypatch.setenv("APP_WORKER_ENABLED", "0")
    monkeypatch.setenv("APP_PARSER_SUBPROCESS", "0")
    monkeypatch.setenv("APP_AUTO_MIGRATE", "0")
    monkeypatch.setenv("APP_MIGRATION_BACKUP", "0")
    # 测试里固定用旧目录名（inbox / Z）：既让断言保持可读，也顺带覆盖「自定义目录名」这条路径。
    # 默认名（待整理 / 软件库）另见 tests/test_layout_names.py。
    monkeypatch.setenv("APP_INBOX_DIR", "inbox")
    monkeypatch.setenv("APP_LIBRARY_DIR", "Z")

    from app import config, db
    from app.models import Base
    from app.services import storage

    config.reset()
    config.set_current(config.load())
    db.dispose()
    engine = db.configure()
    Base.metadata.create_all(engine)
    storage.ensure_layout()
    storage.probe_hardlink(force=True)

    yield {"settings": config.get_settings(), "data": data, "mount": mount}

    db.dispose()
    config.reset()


@pytest.fixture()
def session(env):
    from app.db import session_factory

    s = session_factory()()
    try:
        yield s
    finally:
        s.close()


@pytest.fixture()
def client(env):
    from fastapi.testclient import TestClient

    from app.main import create_app

    application = create_app(run_worker=False, migrate=False)
    with TestClient(application) as test_client:
        yield test_client


@pytest.fixture()
def admin(client):
    response = client.post(
        "/api/setup",
        json={"username": "admin", "password": "admin-password", "source_path": "."},
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture()
def uploaded(client, admin, env):
    """上传一个文件并执行扫描任务，返回 artifact 信息。"""
    import hashlib

    content = b"fake-installer-content" * 100
    chunk_size = 1024
    init = client.post(
        "/api/uploads",
        json={"file_name": "Foo Tool 1.2.0 win x64 setup.exe", "size": len(content), "chunk_size": chunk_size},
    )
    assert init.status_code == 201, init.text
    upload = init.json()

    for index in range(upload["total_chunks"]):
        chunk = content[index * chunk_size : (index + 1) * chunk_size]
        resp = client.put(
            f"/api/uploads/{upload['upload_id']}/chunks/{index}",
            content=chunk,
            headers={"X-Chunk-Sha256": hashlib.sha256(chunk).hexdigest(), "Content-Type": "application/octet-stream"},
        )
        assert resp.status_code == 200, resp.text

    done = client.post(f"/api/uploads/{upload['upload_id']}/complete")
    assert done.status_code == 200, done.text

    jobs = client.get("/api/jobs?status=pending").json()["items"]
    assert jobs, "上传完成后应入队扫描任务"
    run = client.post(f"/api/jobs/{jobs[0]['id']}/run")
    assert run.status_code == 200, run.text

    apps = client.get("/api/apps").json()["items"]
    assert apps, "扫描后应产出应用"
    detail = client.get(f"/api/apps/{apps[0]['id']}").json()
    assert detail["artifacts"]
    return {"app": detail, "artifact": detail["artifacts"][0], "job": run.json()}
