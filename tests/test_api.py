"""API 端到端：认证、权限、上传、分享（§8）。"""

from __future__ import annotations

import hashlib


def test_setup_login_and_me(client):
    st = client.get("/api/setup/status").json()
    assert st["initialized"] is False

    resp = client.post(
        "/api/setup",
        json={"username": "admin", "password": "admin-password", "source_path": "."},
    )
    assert resp.status_code == 201, resp.text
    token = resp.json()["token"]
    assert token

    me = client.get("/api/auth/me").json()
    assert me["username"] == "admin"
    assert me["role"] == "admin"
    assert "manage_settings" in me["effective_permissions"]

    client.post("/api/auth/logout")
    client.cookies.clear()
    assert client.get("/api/auth/me").status_code == 401

    again = client.post("/api/auth/login", json={"username": "admin", "password": "admin-password"})
    assert again.status_code == 200
    assert client.get("/api/auth/me").status_code == 200


def test_setup_twice_conflicts(client, admin):
    resp = client.post("/api/setup", json={"username": "other", "password": "another-password"})
    assert resp.status_code == 409


def test_password_change_invalidates_other_sessions(client, admin):
    from app.security import decode_token

    old_token = admin["token"]
    assert decode_token(old_token)["ver"] == 0

    resp = client.post(
        "/api/auth/password",
        json={"current_password": "admin-password", "new_password": "new-admin-password"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["token_version"] == 1

    # 用旧 token 走 Bearer，应该被拒
    resp = client.get("/api/auth/me", headers={"Authorization": f"Bearer {old_token}"})
    assert resp.status_code == 401
    assert "失效" in resp.json()["detail"]


def test_source_path_validation_api(client, admin):
    resp = client.post("/api/sources", json={"name": "bad", "path": "inbox"})
    assert resp.status_code == 400
    assert "source_path_invalid" in resp.json()["detail"]

    (client.get("/api/storage/status")).json()
    from app.config import get_settings

    sub = get_settings().mount_root / "software"
    sub.mkdir(parents=True, exist_ok=True)
    resp = client.post("/api/sources", json={"name": "ok", "path": "software"})
    assert resp.status_code == 201, resp.text
    assert resp.json()["sync_scope"] == {"inbox": False, "library": False}


def test_scan_requires_permission(client, admin):
    client.post(
        "/api/users",
        json={"username": "viewer", "password": "viewer-password", "role": "user", "permissions": {}},
    )
    client.cookies.clear()
    resp = client.post("/api/auth/login", json={"username": "viewer", "password": "viewer-password"})
    assert resp.status_code == 200

    assert client.post("/api/scan", json={"target": "inbox"}).status_code == 403
    assert client.get("/api/apps").status_code == 200
    assert client.get("/api/users").status_code == 403


def test_upload_chunk_hash_mismatch(client, admin):
    init = client.post("/api/uploads", json={"file_name": "a.bin", "size": 10, "chunk_size": 10}).json()
    resp = client.put(
        f"/api/uploads/{init['upload_id']}/chunks/0",
        content=b"0123456789",
        headers={"X-Chunk-Sha256": hashlib.sha256(b"other").hexdigest()},
    )
    assert resp.status_code == 400
    assert "hash_mismatch" in resp.json()["detail"]


def test_upload_complete_and_scan(client, admin, uploaded):
    artifact = uploaded["artifact"]
    assert artifact["file"]["path"].startswith("inbox/")
    assert artifact["category"] == "official_installer"

    jobs = client.get("/api/jobs").json()["items"]
    assert any(j["type"] == "scan_inbox" and j["status"] == "success" for j in jobs)


def test_download_supports_range(client, admin, uploaded):
    artifact_id = uploaded["artifact"]["id"]
    full = client.get(f"/api/artifacts/{artifact_id}/download")
    assert full.status_code == 200
    assert full.headers["accept-ranges"] == "bytes"

    part = client.get(f"/api/artifacts/{artifact_id}/download", headers={"Range": "bytes=0-9"})
    assert part.status_code == 206
    assert part.headers["content-range"].startswith("bytes 0-9/")
    assert len(part.content) == 10


def test_share_flow_counts_once(client, admin, uploaded):
    artifact_id = uploaded["artifact"]["id"]
    created = client.post("/api/shares", json={"artifact_id": artifact_id, "max_downloads": 2})
    assert created.status_code == 201, created.text
    token = created.json()["token"]

    info = client.get(f"/api/public/shares/{token}").json()
    assert info["requires_password"] is False
    assert info["remaining"] == 2

    client.cookies.clear()
    assert client.get(f"/api/public/shares/{token}/download").status_code == 401

    unlock = client.post(f"/api/public/shares/{token}/unlock", json={})
    assert unlock.status_code == 200
    first = client.get(f"/api/public/shares/{token}/download", headers={"Range": "bytes=0-9"})
    assert first.status_code == 206
    second = client.get(f"/api/public/shares/{token}/download", headers={"Range": "bytes=10-19"})
    assert second.status_code == 206, "同一 ticket 的多次 Range 只应计数一次"

    client.cookies.clear()
    client.post("/api/auth/login", json={"username": "admin", "password": "admin-password"})
    shares = client.get("/api/shares").json()["items"]
    assert shares[0]["download_count"] == 1


def test_share_password_required(client, admin, uploaded):
    artifact_id = uploaded["artifact"]["id"]
    token = client.post("/api/shares", json={"artifact_id": artifact_id, "password": "s3cret"}).json()["token"]
    assert client.post(f"/api/public/shares/{token}/unlock", json={}).status_code == 401
    assert client.post(f"/api/public/shares/{token}/unlock", json={"password": "s3cret"}).status_code == 200


def test_hidden_app_returns_404(client, admin, uploaded):
    app_id = uploaded["app"]["id"]
    created = client.post(
        "/api/users",
        json={"username": "hidden-user", "password": "hidden-password", "role": "user", "permissions": {}},
    )
    user_id = created.json()["id"]

    resp = client.put(f"/api/apps/{app_id}/visibility/{user_id}", json={"hidden": True})
    assert resp.status_code == 200

    client.cookies.clear()
    client.post("/api/auth/login", json={"username": "hidden-user", "password": "hidden-password"})
    assert client.get(f"/api/apps/{app_id}").status_code == 404
    assert client.get(f"/api/artifacts/{uploaded['artifact']['id']}").status_code == 404
    assert client.get(f"/api/artifacts/{uploaded['artifact']['id']}/download").status_code == 404
    assert client.get("/api/apps").json()["items"] == []


def test_trash_and_restore(client, admin, uploaded):
    artifact_id = uploaded["artifact"]["id"]
    assert client.delete(f"/api/artifacts/{artifact_id}").status_code == 200

    trash_items = client.get("/api/trash").json()["items"]
    assert len(trash_items) == 1

    restored = client.post(f"/api/trash/{artifact_id}/restore")
    assert restored.status_code == 200
    assert restored.json()["path"].startswith("inbox/")
    assert client.get("/api/trash").json()["items"] == []


def test_organize_creates_library_tree(client, admin, uploaded):
    artifact_id = uploaded["artifact"]["id"]
    queued = client.post(f"/api/artifacts/{artifact_id}/organize")
    assert queued.status_code == 202
    job_id = queued.json()["job_id"]

    run = client.post(f"/api/jobs/{job_id}/run")
    assert run.status_code == 200
    assert run.json()["job"]["status"] == "success"

    from app.config import get_settings
    from app.services import storage

    rel = run.json()["job"]["result"]["path"]
    assert rel.startswith("Z/")
    assert storage.resolve(rel).exists()


def test_meta_options(client, admin):
    # 需要登录：以前匿名可读（模板/配置泄露）
    resp = client.get("/api/meta/options")
    assert resp.status_code == 200
    data = resp.json()
    assert "{ext_dot}" in data["placeholders"]
    assert "{app_group}" in data["placeholders"]
    assert "path_escape" in data["error_codes"]


def test_stats_and_job_clear(client, admin, uploaded):
    stats = client.get("/api/apps/stats").json()
    assert stats["apps"] >= 1
    assert stats["artifacts"] >= 1
    assert any(group["count"] >= 1 for group in stats["groups"]) or stats["groups"] == []

    items = client.get("/api/apps").json()["items"]
    assert "platforms" in items[0] and "dirty_count" in items[0]
    assert "low_confidence_count" in items[0]

    # 造一个已结束的任务，然后清除
    scan = client.post("/api/scan", json={"target": "inbox"}).json()
    client.post(f"/api/jobs/{scan['job_id']}/run")
    cleared = client.post("/api/jobs/clear")
    assert cleared.status_code == 200
    assert cleared.json()["removed"] >= 1
    assert client.get("/api/jobs").json()["total"] == 0


def test_source_watch_settings(client, admin):
    source = client.get("/api/sources").json()["items"][0]
    resp = client.patch(
        f"/api/sources/{source['id']}",
        json={"watch_enabled": True, "stability_seconds": 10, "scan_interval_minutes": 60},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["watch_enabled"] is True
    assert data["stability_seconds"] == 10
    assert data["scan_interval_minutes"] == 60

    bad = client.patch(f"/api/sources/{source['id']}", json={"scan_interval_minutes": -5})
    assert bad.status_code == 422


def test_naming_template_override_applies_to_preview(client, admin, uploaded):
    artifact_id = uploaded["artifact"]["id"]
    before = client.post(f"/api/artifacts/{artifact_id}/naming-preview").json()

    resp = client.put(
        "/api/settings",
        json={"values": {"naming": {"filename_templates": {"official_installer": "X_{app}-{version}{ext_dot}"}}}},
    )
    assert resp.status_code == 200
    after = client.post(f"/api/artifacts/{artifact_id}/naming-preview").json()
    assert after["filename"].startswith("X_Foo Tool-")
    assert after["filename"] != before["filename"]

    meta = client.get("/api/meta/options").json()
    assert meta["filename_templates"]["official_installer"] == "X_{app}-{version}{ext_dot}"
    assert meta["template_defaults"]["filename_templates"]["official_installer"].startswith("{app}_")


def test_related_apps_and_dedup_scan(client, admin, uploaded):
    app_id = uploaded["app"]["id"]
    related = client.get(f"/api/apps/{app_id}/related").json()
    assert "items" in related

    scan = client.post("/api/files/dedup/scan")
    assert scan.status_code == 202
    assert scan.json()["job_id"]

    dup = client.get("/api/files/duplicates").json()
    assert dup["total"] >= 0
    assert "wasted" in dup


def test_duplicate_detection_marks_same_content(client, admin, env):
    """同一内容放两处：扫描后应识别为重复，而不是生成两个应用。"""
    from pathlib import Path

    payload = b"identical-installer-bytes" * 500
    for folder, name in (("inbox", "Twin Tool 1.0.exe"), ("software", "Twin Tool copy 1.0.exe")):
        target = Path(env["mount"]) / folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)

    # 两处都要扫：inbox 一次，来源目录一次
    client.post("/api/scan", json={"target": "inbox"})
    source_id = admin["source"]["id"]
    client.post("/api/scan", json={"target": "source_id", "source_id": source_id})
    # run_once 按优先级取下一个，所以要反复查 pending 直到清空
    for _ in range(10):
        pending = client.get("/api/jobs?status=pending").json()["items"]
        if not pending:
            break
        client.post(f"/api/jobs/{pending[0]['id']}/run")

    apps = client.get("/api/apps").json()["items"]
    assert len([a for a in apps if a["name"].startswith("Twin")]) == 1, "重复内容不该生成第二个应用"

    dedup = client.get("/api/files/duplicates").json()
    assert dedup["total"] >= 1
    group = dedup["items"][0]
    assert group["keep"]["path"]
    assert group["duplicates"]


def test_app_note_patch_and_serialized(client, admin, uploaded):
    """备注（note）：可编辑，列表与详情都带出来。"""
    app_id = uploaded["app"]["id"]
    assert client.get(f"/api/apps/{app_id}").json()["note"] is None

    resp = client.patch(f"/api/apps/{app_id}", json={"note": "安装前退出杀毒软件"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["note"] == "安装前退出杀毒软件"

    detail = client.get(f"/api/apps/{app_id}").json()
    assert detail["note"] == "安装前退出杀毒软件"
    assert "note" in client.get("/api/apps").json()["items"][0]

    # 传空串等价于清空
    cleared = client.patch(f"/api/apps/{app_id}", json={"note": ""}).json()
    assert cleared["note"] is None


def test_facets_has_groups_and_tags(client, admin, uploaded):
    """左侧索引改为「分类（app_group）」与「标签」两种模式，不再用安装包类型。"""
    app_id = uploaded["app"]["id"]
    client.patch(f"/api/apps/{app_id}", json={"app_group": "开发工具", "tags": ["下载器"]})
    facets = client.get("/api/apps/facets").json()
    assert any(item["value"] == "开发工具" and item["count"] >= 1 for item in facets["groups"])
    assert any(item["value"] == "下载器" and item["count"] >= 1 for item in facets["tags"])
    # 旧字段保留兼容
    assert "categories" in facets
