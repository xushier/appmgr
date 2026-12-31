"""AI 分类 + 标签（分类互斥一个、标签最多 3 个）与编辑下拉的词表接口。"""

from __future__ import annotations

from app.services import ai, taxonomy


def test_taxonomy_vocabularies_are_nonempty_and_unique():
    assert len(taxonomy.APP_CATEGORIES) >= 8
    assert len(set(taxonomy.APP_CATEGORIES)) == len(taxonomy.APP_CATEGORIES)
    assert len(set(taxonomy.APP_TAGS)) == len(taxonomy.APP_TAGS), "标签词表不该有重复"
    assert "卸载器" in taxonomy.APP_TAGS and "下载器" in taxonomy.APP_TAGS


def test_classify_prompt_mentions_single_category_and_max_three_tags():
    prompt = ai.build_classify_prompt(
        {"name": "HiBit Uninstaller", "developer": "HiBitSoftware"},
        list(taxonomy.APP_CATEGORIES),
        list(taxonomy.APP_TAGS),
    )
    assert "只能选一个" in prompt
    assert "1 到 3 个" in prompt
    assert "HiBit Uninstaller" in prompt
    assert "互斥" in prompt


def test_classify_sanitizes_model_output(monkeypatch):
    def fake_recognize(config, meta, prompt_override=None):
        assert prompt_override and "可选分类" in prompt_override
        return {"category": "  系统工具 ", "tags": ["卸载器", "清理工具", "系统优化", "多出来的", "卸载器"]}

    monkeypatch.setattr(ai, "recognize", fake_recognize)
    result = ai.classify({"enabled": True}, {"name": "x"}, categories=["系统工具"], tags=["卸载器"])
    assert result["category"] == "系统工具"
    assert result["tags"] == ["卸载器", "清理工具", "系统优化"], "最多 3 个、去重"

    # 分类与标签同名时，标签里要去掉那个同名项
    monkeypatch.setattr(
        ai, "recognize", lambda *a, **k: {"category": "系统工具", "tags": ["系统工具", "卸载器"]}
    )
    result = ai.classify({"enabled": True}, {"name": "x"})
    assert result["tags"] == ["卸载器"]


def test_classify_requires_enabled():
    try:
        ai.classify({"enabled": False}, {"name": "x"})
    except ValueError as exc:
        assert "未启用" in str(exc)
    else:
        raise AssertionError("AI 未启用时应报错")


def test_taxonomy_endpoint(client, admin):
    resp = client.get("/api/meta/taxonomy")
    assert resp.status_code == 200
    data = resp.json()
    assert "系统工具" in data["categories"]
    assert any(item["value"] == "卸载器" for item in data["tags"])
    assert "developers" in data


def test_ai_classify_endpoint_requires_ai_enabled(client, admin, uploaded):
    app_id = uploaded["app"]["id"]
    resp = client.post(f"/api/apps/{app_id}/ai-classify")
    assert resp.status_code == 400
    assert "AI 未启用" in resp.json()["detail"]


def test_ai_classify_endpoint_returns_suggestions(client, admin, uploaded, monkeypatch):
    from app.services import ai as ai_module

    client.put("/api/settings", json={"values": {"ai": {"enabled": True, "api_key": "sk-test-1234567890"}}})
    monkeypatch.setattr(
        ai_module,
        "classify",
        lambda config, meta, **kw: {"category": "系统工具", "tags": ["卸载器", "清理工具"]},
    )
    app_id = uploaded["app"]["id"]
    resp = client.post(f"/api/apps/{app_id}/ai-classify")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["category"] == "系统工具"
    assert body["tags"] == ["卸载器", "清理工具"]
    # 只返回建议，不自动落库
    assert client.get(f"/api/apps/{app_id}").json()["app_group"] is None


def test_auto_classify_job_fills_only_empty_fields(client, admin, uploaded, session, monkeypatch):
    from sqlalchemy import select

    from app.models import App, AppTag, Job
    from app.services import ai as ai_module
    from app.services import handlers  # noqa: F401 - 注册处理器
    from app.services.jobs import HANDLERS, enqueue

    app_id = uploaded["app"]["id"]
    monkeypatch.setattr(
        ai_module,
        "classify",
        lambda config, meta, **kw: {"category": "系统工具", "tags": ["卸载器", "清理工具"]},
    )
    client.put(
        "/api/settings",
        json={"values": {"ai": {"enabled": True, "api_key": "sk-test-1234567890", "auto_classify": True}}},
    )

    job = enqueue(session, "ai_classify", {"app_id": app_id, "trigger": "auto"})
    session.commit()
    HANDLERS["ai_classify"](_ctx(session, job))
    session.commit()

    app = session.get(App, app_id)
    app_tags = session.execute(select(AppTag).where(AppTag.app_id == app_id)).scalars().all()
    assert app.app_group == "系统工具"
    assert len(app_tags) == 2

    # 人工已经填过的不覆盖
    app.app_group = "手工分类"
    session.commit()
    job2 = enqueue(session, "ai_classify", {"app_id": app_id, "trigger": "auto"})
    session.commit()
    HANDLERS["ai_classify"](_ctx(session, job2))
    session.commit()
    assert session.get(App, app_id).app_group == "手工分类"


def _ctx(session, job):
    from app.services.jobs import JobContext

    return JobContext(session, job)

def test_scan_enqueues_ai_classify_when_ai_enabled(client, admin, env, session):
    """自动 AI 识别：AI 开启且新入库的应用没有分类/标签时，自动排一个 ai_classify 任务。"""
    from sqlalchemy import select

    from app.models import Job
    from app.services import scanner

    client.put(
        "/api/settings",
        json={"values": {"ai": {"enabled": True, "api_key": "sk-test-1234567890", "auto_classify": True}}},
    )
    target = env["mount"] / "inbox" / "HiBitUninstaller-v4.0.10-CN.exe"
    target.write_bytes(b"MZ" + bytes(64))
    scanner.scan_inbox(session)

    jobs = session.execute(select(Job).where(Job.type == "ai_classify")).scalars().all()
    assert len(jobs) == 1, "应排一个自动分类任务"
    assert jobs[0].payload.get("trigger") == "auto"

    # 再次扫描同一个文件（已入库、已跳过）不应该重复排队
    scanner.scan_inbox(session)
    jobs = session.execute(select(Job).where(Job.type == "ai_classify")).scalars().all()
    assert len(jobs) == 1


def test_classify_meta_carries_existing_category_and_tags(client, admin, uploaded, session):
    """分类上下文 = 软件名 + 发行商 + 现有分类与标签（不再发图标）。"""
    from app.api.apps import build_app_meta
    from app.models import App

    app_id = uploaded["app"]["id"]
    resp = client.patch(f"/api/apps/{app_id}", json={"app_group": "效率办公", "tags": ["笔记", "文件管理"]})
    assert resp.status_code == 200, resp.text
    app = session.get(App, app_id)
    session.refresh(app)
    meta = build_app_meta(session, app)
    assert meta["name"]
    assert meta["current_category"] == "效率办公"
    assert set(meta["existing_tags"]) == {"笔记", "文件管理"}
    assert "platforms" in meta and "version" in meta and "developer" in meta
