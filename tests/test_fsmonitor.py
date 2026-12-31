"""实时监控与稳定检测：文件写稳之前不入库（§4.2 补充）。"""

from __future__ import annotations

import os

from sqlalchemy import select

from app.models import Job, Source
from app.services import fsmonitor, scanner, storage


def _make_source(session, stability: int = 5, watch: bool = True) -> Source:
    source = Source(
        name="监控目录",
        path="software",
        auto_scan=True,
        watch_enabled=watch,
        stability_seconds=stability,
    )
    session.add(source)
    session.commit()
    return source


def test_watch_waits_for_stable_file(session, env):
    base = env["mount"] / "software"
    base.mkdir(parents=True, exist_ok=True)
    _make_source(session)
    target = base / "Foo Tool 1.0.0 win x64.exe"
    target.write_bytes(b"x" * 32)

    first = fsmonitor.tick(session, now_ts=1000.0)
    assert first["ready"] == 0, "第一次轮询只登记候选"
    assert first["candidates"] == 1

    # 还没到稳定时间
    second = fsmonitor.tick(session, now_ts=1002.0)
    assert second["ready"] == 0

    # 大小与 mtime 都没变，且已超过 stability_seconds
    third = fsmonitor.tick(session, now_ts=1006.0)
    assert third["ready"] == 1
    assert third["triggered"] == 1

    jobs = session.execute(select(Job).where(Job.type == "scan_source")).scalars().all()
    assert len(jobs) == 1
    assert jobs[0].payload["trigger"] == "watch"


def test_watch_resets_when_file_keeps_growing(session, env):
    base = env["mount"] / "software"
    base.mkdir(parents=True, exist_ok=True)
    _make_source(session)
    target = base / "Growing 1.0 win x64.exe"
    target.write_bytes(b"a" * 10)

    fsmonitor.tick(session, now_ts=2000.0)
    target.write_bytes(b"a" * 20)  # 同步中，还在写
    second = fsmonitor.tick(session, now_ts=2010.0)
    assert second["ready"] == 0, "内容变化后要重新计时"

    third = fsmonitor.tick(session, now_ts=2016.0)
    assert third["ready"] == 1


def test_watch_ignores_files_already_known(session, env):
    base = env["mount"] / "software"
    base.mkdir(parents=True, exist_ok=True)
    source = _make_source(session)
    target = base / "Known 2.0 win x64.exe"
    target.write_bytes(b"k" * 16)

    # 先正常扫描入库
    stats = scanner.scan_source(session, source)
    assert stats["created"] == 1

    first = fsmonitor.tick(session, now_ts=3000.0)
    assert first["ready"] == 0
    second = fsmonitor.tick(session, now_ts=3010.0)
    assert second["triggered"] == 0, "已知且未变化的文件不应触发扫描"


def test_watch_disabled_source_is_skipped(session, env):
    base = env["mount"] / "software"
    base.mkdir(parents=True, exist_ok=True)
    _make_source(session, watch=False)
    (base / "Whatever 1.0 win x64.exe").write_bytes(b"z" * 8)

    result = fsmonitor.tick(session, now_ts=4000.0)
    assert result["sources"] == 0


def test_watch_asset_reset_between_tests():
    fsmonitor.reset()
    assert fsmonitor.pending_count() == 0