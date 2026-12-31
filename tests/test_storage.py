"""路径安全（P0-3）：越界、链接、来源校验。"""

from __future__ import annotations

import os

import pytest

from app.services import storage


def test_resolve_allows_inside(env):
    target = storage.resolve("inbox/foo.exe")
    assert target == env["mount"].resolve() / "inbox" / "foo.exe"


@pytest.mark.parametrize("rel", ["../etc/passwd", "inbox/../../secret", "/etc/passwd", ""])
def test_resolve_rejects_escape(env, rel):
    with pytest.raises(storage.PathEscape):
        storage.resolve(rel)


def test_resolve_rejects_symlink_parent(env, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    link = env["mount"] / "link"
    try:
        os.symlink(outside, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("当前平台不允许创建符号链接")
    with pytest.raises(storage.PathEscape):
        storage.resolve("link/file.exe")


def test_validate_source_path_rejects_managed_dirs(env):
    for rel in ("inbox", "Z", ".appmanager", "inbox/sub", "Z/a"):
        with pytest.raises(ValueError):
            storage.validate_source_path(rel)


def test_validate_source_path_accepts_root_and_subdir(env):
    sub = env["mount"] / "software"
    sub.mkdir(parents=True, exist_ok=True)
    assert storage.validate_source_path(".") == "."
    assert storage.validate_source_path("software") == "software"


def test_validate_source_path_missing(env):
    with pytest.raises(ValueError):
        storage.validate_source_path("nope")


def test_sync_scope(env):
    (env["mount"] / "software").mkdir(parents=True, exist_ok=True)
    assert storage.sync_scope(".") == {"inbox": True, "library": True}
    assert storage.sync_scope("software") == {"inbox": False, "library": False}


def test_scan_excludes_only_when_inside(env):
    (env["mount"] / "software").mkdir(parents=True, exist_ok=True)
    assert storage.scan_excludes(".")  # 根目录扫描需排除受管目录
    assert storage.scan_excludes("software") == []


def test_unique_target(env, tmp_path):
    target = tmp_path / "a.exe"
    target.write_bytes(b"x")
    assert storage.unique_target(target).name == "a (2).exe"


def test_open_read_rejects_symlink(env, tmp_path):
    real = tmp_path / "real.bin"
    real.write_bytes(b"data")
    link = env["mount"] / "link.bin"
    try:
        os.symlink(real, link)
    except (OSError, NotImplementedError):
        pytest.skip("当前平台不允许创建符号链接")
    with pytest.raises(storage.PathEscape):
        storage.open_read(link)