"""扫描入库与去重（§4.2 / §4.4）。"""

from __future__ import annotations

from app.services import scanner, storage


def _write(path, data=b"x" * 64):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_scan_inbox_creates_app_and_artifact(session, env):
    _write(env["mount"] / "inbox" / "Foo Tool 1.2.0 win x64 setup.exe")
    stats = scanner.scan_inbox(session)
    assert stats["created"] == 1
    assert stats["failed"] == 0

    from sqlalchemy import select

    from app.models import App, Artifact, File

    app = session.execute(select(App)).scalars().one()
    assert "Foo Tool" in app.name
    assert app.artifact_count == 1

    artifact = session.execute(select(Artifact)).scalars().one()
    assert artifact.category == "official_installer"
    assert artifact.platform == "windows"
    assert artifact.arch == "x64"
    assert artifact.version_label == "1.2.0"

    file = session.execute(select(File)).scalars().one()
    assert file.parse_status == "parsed"
    assert file.sha256


def test_second_scan_skips_unchanged(session, env):
    _write(env["mount"] / "inbox" / "Foo Tool 1.2.0 win x64 setup.exe")
    first = scanner.scan_inbox(session)
    second = scanner.scan_inbox(session)
    assert first["created"] == 1
    assert second["created"] == 0
    assert second["skipped"] == 1


def test_duplicate_content_marked_not_duplicated(session, env):
    data = b"same-bytes" * 100
    _write(env["mount"] / "inbox" / "Foo Tool 1.2.0 win x64 setup.exe", data)
    _write(env["mount"] / "inbox" / "Foo Tool Copy 1.2.0 win x64 setup.exe", data)

    stats = scanner.scan_inbox(session)
    assert stats["created"] == 1
    assert stats["duplicate"] == 1

    from sqlalchemy import select

    from app.models import File

    dup = session.execute(select(File).where(File.dedup_state == "duplicate")).scalars().one()
    assert dup.duplicate_of_id is not None


def test_managed_dirs_ignored_when_scanning_root(session, env):
    _write(env["mount"] / ".appmanager" / "hidden.exe")
    _write(env["mount"] / "Z" / "already-organized.exe")
    _write(env["mount"] / "software" / "Tool 2.0 win x64.exe")

    (env["mount"] / "software").mkdir(parents=True, exist_ok=True)
    from app.models import Source

    source = Source(name="root", path=".")
    session.add(source)
    session.commit()

    stats = scanner.scan_source(session, source)
    assert stats["total"] == 1
    assert stats["created"] == 1


def test_scan_skips_unsupported_extensions(session, env):
    _write(env["mount"] / "inbox" / "readme.txt")
    _write(env["mount"] / "inbox" / "notes.md")
    stats = scanner.scan_inbox(session)
    assert stats["total"] == 0


def test_scan_skips_hidden_and_symlinked_dirs(session, env):
    import os

    target = env["mount"] / "outside"
    target.mkdir()
    _write(target / "Secret 1.0 win x64.exe")
    try:
        os.symlink(target, env["mount"] / "inbox" / "link", target_is_directory=True)
    except (OSError, NotImplementedError):
        pass
    _write(env["mount"] / "inbox" / ".hidden" / "Hidden 1.0 win x64.exe")

    stats = scanner.scan_inbox(session)
    assert stats["created"] == 0


def test_aggregate_recompute(session, env):
    _write(env["mount"] / "inbox" / "Bar App 3.1 mac arm64.dmg")
    scanner.scan_inbox(session)

    from app.models import App

    app = session.query(App).one()
    before = (app.artifact_count, app.total_size, app.latest_version_label)
    assert before[0] == 1 and before[1] > 0 and before[2] == "3.1"
    scanner.recompute_app_aggregates(session, app)
    session.commit()
    assert (app.artifact_count, app.total_size, app.latest_version_label) == before


def test_isolated_parser_falls_back_without_pefile(env):
    """没有 pefile / 7z 时，解析必须回退文件名而不是抛异常。"""
    from app.services import parsers

    path = _write(env["mount"] / "inbox" / "Owner Tool 4.5.6 win x64 portable.exe", b"MZfake")
    result = parsers.parse(path, "exe")
    assert result.product_name
    assert 0 <= result.confidence <= 1
    _ = storage