"""两阶段整理与收敛（P0-4）。"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from app.models import App, Artifact, File, Operation, utcnow
from app.services import organizer, reconcile, storage


def _fixture_rows(session, env):
    source = env["mount"] / "inbox" / "Foo Tool 1.2.0 win x64 setup.exe"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b"installer-bytes")
    rel = storage.to_rel(source)

    from app.models import Source

    src_row = Source(name="t", path=".")
    session.add(src_row)
    session.flush()

    app = App(name="Foo Tool", sort_name="foo tool", developer="Acme", app_group=None, target_dir="Z/Foo Tool")
    session.add(app)
    session.flush()

    file = File(path=rel, original_name=source.name, ext="exe", size=source.stat().st_size, mtime=source.stat().st_mtime, parse_status="parsed")
    session.add(file)
    session.flush()

    artifact = Artifact(
        app_id=app.id,
        file_id=file.id,
        category="official_installer",
        platform="windows",
        arch="x64",
        version_label="1.2.0",
        display_name=source.name,
        status="active",
        naming_dirty=True,
    )
    session.add(artifact)
    session.commit()
    return app, file, artifact


def test_apply_organize_moves_and_updates_db(session, env):
    app, file, artifact = _fixture_rows(session, env)
    op = organizer.apply(session, artifact=artifact, app=app, file=file, action="organize", organize=True)

    assert op.status == "done"
    assert file.path.startswith("Z/Foo Tool/安装包/windows/1.2.0/x64/")
    assert abs_path_exists(env, file.path)
    assert artifact.naming_dirty is False
    assert artifact.display_name == Path(file.path).name
    assert not (env["mount"] / "inbox" / "Foo Tool 1.2.0 win x64 setup.exe").exists()


def abs_path_exists(env, rel: str) -> bool:
    return (env["mount"] / rel).exists()


def test_crash_after_move_is_converged_by_reconcile(session, env):
    """模拟：磁盘动作已完成、DB 未提交 → 进程被杀。"""
    app, file, artifact = _fixture_rows(session, env)
    directory, filename = organizer.plan(app, artifact, file)
    target = storage.resolve(directory) / filename
    target.parent.mkdir(parents=True, exist_ok=True)

    before = {"path": file.path, "file_id": file.id, "artifact_id": artifact.id}
    after = {"path": storage.to_rel(target), "file_id": file.id, "artifact_id": artifact.id}
    op = organizer.stage(session, action="move", target_type="artifact", target_id=artifact.id, before=before, after=after)
    storage.move(storage.resolve(file.path), target, force_hash=True)
    # 故意不做 complete（模拟崩溃）

    op.created_at = utcnow() - dt.timedelta(minutes=10)
    session.commit()

    stats = reconcile.sweep(session)
    assert stats["done"] == 1
    session.refresh(file)
    session.refresh(op)
    assert op.status == "done"
    assert file.path == after["path"]
    assert target.exists()


def test_crash_before_move_is_compensated(session, env):
    """模拟：只写了 started，磁盘没动。"""
    app, file, artifact = _fixture_rows(session, env)
    target_rel = "Z/Foo Tool/安装包/windows/1.2.0/x64/Foo Tool_1.2.0_windows_x64.exe"
    op = organizer.stage(
        session,
        action="move",
        target_type="artifact",
        target_id=artifact.id,
        before={"path": file.path, "file_id": file.id, "artifact_id": artifact.id},
        after={"path": target_rel, "file_id": file.id, "artifact_id": artifact.id},
    )
    op.created_at = utcnow() - dt.timedelta(minutes=10)
    session.commit()

    stats = reconcile.sweep(session)
    assert stats["compensated"] == 1
    session.refresh(op)
    assert op.status == "compensated"
    assert (env["mount"] / "inbox" / "Foo Tool 1.2.0 win x64 setup.exe").exists()


def test_recent_operation_is_skipped(session, env):
    app, file, artifact = _fixture_rows(session, env)
    op = organizer.stage(
        session,
        action="move",
        target_type="artifact",
        target_id=artifact.id,
        before={"path": file.path},
        after={"path": "Z/x"},
    )
    stats = reconcile.sweep(session)
    assert stats["skipped"] == 1
    assert op.status == "started"


def test_mark_missing(session, env):
    app, file, artifact = _fixture_rows(session, env)
    storage.resolve(file.path).unlink()
    assert reconcile.mark_missing(session) == 1
    session.refresh(artifact)
    assert artifact.status == "missing"


def test_rename_keeps_directory(session, env):
    app, file, artifact = _fixture_rows(session, env)
    op = organizer.apply(session, artifact=artifact, app=app, file=file, action="rename", organize=False)
    assert op.status == "done"
    assert file.path.startswith("inbox/")
    assert "Foo Tool" in file.path