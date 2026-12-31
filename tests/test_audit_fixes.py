"""深度审计发现的问题的回归测试（后端）。

每个用例对应一个实测过的 bug：不要在没有对应修复的情况下让它变绿。
"""

from __future__ import annotations

import errno
import os
from pathlib import Path

import pytest


# ---------------- 跨卷移动（Docker 里 /data 与 /data/mount 是两个挂载） ----------------


def test_upload_complete_survives_cross_device_move(client, admin, monkeypatch):
    """os.replace 抛 EXDEV 时上传合并不能 500（应退化为复制+校验）。"""
    import hashlib

    content = b"cross-device-content" * 40
    chunk_size = 512
    init = client.post(
        "/api/uploads",
        json={"file_name": "Cross Device 1.0 win x64 setup.exe", "size": len(content), "chunk_size": chunk_size},
    ).json()
    for index in range(init["total_chunks"]):
        chunk = content[index * chunk_size : (index + 1) * chunk_size]
        client.put(
            f"/api/uploads/{init['upload_id']}/chunks/{index}",
            content=chunk,
            headers={"X-Chunk-Sha256": hashlib.sha256(chunk).hexdigest()},
        )

    real_replace = os.replace

    def fake_replace(src, dst):
        raise OSError(errno.EXDEV, "Invalid cross-device link")

    monkeypatch.setattr(os, "replace", fake_replace)
    resp = client.post(f"/api/uploads/{init['upload_id']}/complete")
    monkeypatch.setattr(os, "replace", real_replace)
    assert resp.status_code == 200, resp.text
    assert resp.json()["size"] == len(content)


def test_chunk_size_is_capped(client, admin):
    """chunk_size 直接决定单请求内存，必须封顶。"""
    resp = client.post(
        "/api/uploads",
        json={"file_name": "Big.exe", "size": 1024, "chunk_size": 512 * 1024 * 1024},
    )
    assert resp.status_code == 422

def test_second_organize_is_noop(client, admin, uploaded):
    """重复点「整理」不能把文件名改成 xxx (2).exe。"""
    from app.config import get_settings

    artifact_id = uploaded["artifact"]["id"]

    first = client.post(f"/api/artifacts/{artifact_id}/organize").json()["job_id"]
    run1 = client.post(f"/api/jobs/{first}/run").json()["job"]
    assert run1["status"] == "success"
    path1 = run1["result"]["path"]

    second = client.post(f"/api/artifacts/{artifact_id}/organize").json()["job_id"]
    run2 = client.post(f"/api/jobs/{second}/run").json()["job"]
    assert run2["status"] == "success"
    assert run2["result"]["path"] == path1
    assert "(2)" not in run2["result"]["path"]
    assert (get_settings().mount_root / path1).exists()


def test_missing_file_recovered_restores_artifact(client, admin, uploaded, session):
    """文件缺失后重新出现：状态要恢复，不能又多出一条相同的 artifact。"""
    from sqlalchemy import select

    from app.models import Artifact, File
    from app.services import reconcile, scanner

    artifact_id = uploaded["artifact"]["id"]
    file = session.execute(select(File)).scalars().first()
    path = file.path
    abs_path = admin and None  # noqa: F841
    from app.config import get_settings

    abs_path = get_settings().mount_root / path
    original = abs_path.read_bytes()
    abs_path.unlink()

    assert reconcile.mark_missing(session) >= 1
    session.refresh(file)
    assert file.missing_at is not None
    assert session.get(Artifact, artifact_id).status == "missing"

    # 文件回来了，size/mtime 与缺失前一致（同步工具常保留 mtime）
    abs_path.write_bytes(original)
    os.utime(abs_path, (file.mtime, file.mtime))
    scanner.scan_inbox(session)
    session.expire_all()
    assert session.get(Artifact, artifact_id).status == "active"
    assert session.get(File, file.id).missing_at is None

    # mtime 变了（重新下载）也不能变成两条 artifact
    abs_path.write_bytes(original)
    os.utime(abs_path, (file.mtime + 50, file.mtime + 50))
    scanner.scan_inbox(session)
    rows = session.execute(select(Artifact).where(Artifact.file_id == file.id)).scalars().all()
    assert len(rows) == 1
    assert rows[0].status == "active"


def test_purge_does_not_delete_unrelated_new_file(client, admin, uploaded, session):
    """彻底删除只能动回收站里的那份；同名新文件绝不能被顺手删掉。"""
    from sqlalchemy import select

    from app.config import get_settings
    from app.models import Artifact, File

    artifact_id = uploaded["artifact"]["id"]
    file = session.execute(select(File)).scalars().first()
    original_rel = file.path

    resp = client.delete(f"/api/artifacts/{artifact_id}")
    assert resp.status_code == 200, resp.text

    # 同一个位置又来了一个新文件（内容完全不同）
    abs_path = get_settings().mount_root / original_rel
    abs_path.write_bytes(b"a brand new file at the same path")
    assert abs_path.exists()

    purge = client.delete(f"/api/trash/{artifact_id}")
    assert purge.status_code == 200, purge.text
    assert abs_path.exists(), "purge 误删了同路径的新文件"


def test_purge_requires_trashed_status(client, admin, uploaded):
    """对活动产物调「彻底删除」必须被拒（否则会绕过回收站）。"""
    artifact_id = uploaded["artifact"]["id"]
    assert client.delete(f"/api/trash/{artifact_id}").status_code == 409


def test_trashed_artifact_cannot_be_renamed_or_organized(client, admin, uploaded):
    artifact_id = uploaded["artifact"]["id"]
    assert client.delete(f"/api/artifacts/{artifact_id}").status_code == 200
    assert client.post(f"/api/artifacts/{artifact_id}/rename").status_code == 409
    assert client.post(f"/api/artifacts/{artifact_id}/organize").status_code == 409


def test_trash_remaining_days_counts_down(client, admin, uploaded, session):
    """剩余天数要相对当前时间算（之前永远等于 retention）。"""
    import datetime as dt

    from sqlalchemy import select

    from app.models import Artifact

    artifact_id = uploaded["artifact"]["id"]
    client.delete(f"/api/artifacts/{artifact_id}")
    artifact = session.get(Artifact, artifact_id)
    artifact.updated_at = dt.datetime.utcnow() - dt.timedelta(days=5)
    session.commit()

    rows = client.get("/api/trash").json()["items"]
    row = next(item for item in rows if item["id"] == artifact_id)
    assert row["retention_days_left"] < 30


def test_settings_never_return_encrypted_api_key(client, admin):
    """GET /settings 对任何角色都只给掩码，admin 之前拿到的是 fernet 密文。"""
    put = client.put("/api/settings", json={"values": {"ai": {"api_key": "sk-abcdefghijklmnop"}}})
    assert put.status_code == 200, put.text
    groups = client.get("/api/settings").json()["groups"]
    value = groups["ai"]["api_key"]
    assert value and not value.startswith("fernet:")
    assert "abcdefghijklmnop" not in value
    assert "sk-" in value and "***" in value


def test_low_confidence_filter_returns_apps(client, admin, uploaded, session):
    from sqlalchemy import select

    from app.models import Artifact

    artifact = session.get(Artifact, uploaded["artifact"]["id"])
    artifact.confidence = 0.3
    session.commit()

    items = client.get("/api/apps", params={"status": "low_confidence"}).json()["items"]
    assert any(item["id"] == uploaded["app"]["id"] for item in items)


def test_password_change_returns_new_token_for_current_session(client, admin):
    """改完自己密码当前会话要能继续用（旧 token 被拒）。"""
    old_token = admin["token"]
    resp = client.post(
        "/api/auth/password",
        json={"current_password": "admin-password", "new_password": "brand-new-password"},
    )
    assert resp.status_code == 200, resp.text
    new_token = resp.json()["token"]
    assert new_token and new_token != old_token

    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {new_token}"})
    assert me.status_code == 200
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {old_token}"}).status_code == 401


def test_watcher_keeps_file_extension():
    """监控下载的文件名必须保留扩展名，否则扫描器永远不会入库。"""
    from app.services.watcher import _remote_name

    assert _remote_name("https://example.com/dl/OBS-31.0.0.exe?token=abc", 1).endswith(".exe")
    assert _remote_name("https://example.com/dl/App.dmg", 2) == "App.dmg"
    assert _remote_name("https://example.com/dl/file?x=1", 3).endswith(".bin")
