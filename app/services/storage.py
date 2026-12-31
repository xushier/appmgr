"""路径安全与目录布局（设计 §13-4 / §2.1 / §6.3）。

所有对用户文件的访问都必须经过 `resolve()`，这是唯一的边界。
"""

from __future__ import annotations

import errno
import hashlib
import os
import shutil
import stat
import tempfile
from pathlib import Path, PurePosixPath

from ..config import get_settings


class PathEscape(ValueError):
    """路径越界或经过符号链接。"""


class StorageReadOnly(RuntimeError):
    pass


def root() -> Path:
    return get_settings().mount_root


def resolve(rel: str | PurePosixPath) -> Path:
    """把相对 `mount_root` 的路径解析为绝对路径，并校验边界。

    规则：
    1. 拒绝绝对路径、`..`、空段；
    2. 目标 resolve 后必须仍在 mount_root 内；
    3. 逐级 lstat 父目录，拒绝符号链接（防链接替换）。
    """
    base = root()
    if rel is None or str(rel).strip() == "":
        raise PathEscape("空路径")
    rel_p = PurePosixPath(rel)
    if rel_p.is_absolute():
        raise PathEscape(f"不允许绝对路径: {rel!r}")
    if any(part in ("..", "") for part in rel_p.parts):
        raise PathEscape(f"路径包含非法段: {rel!r}")

    target = (base / rel_p).resolve(strict=False)
    if not _is_inside(target, base):
        raise PathEscape(f"路径越界: {rel!r}")

    current = base
    for part in rel_p.parts[:-1] if rel_p.parts else ():
        current = current / part
        try:
            st = os.lstat(current)
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(st.st_mode):
            raise PathEscape(f"父目录是符号链接: {current}")

    return target


def _is_inside(path: Path, parent: Path) -> bool:
    try:
        return path == parent or parent in path.parents
    except RuntimeError:  # pragma: no cover - 不同盘符
        return False


def to_rel(path: Path) -> str:
    """绝对路径 → 相对 mount_root 的 POSIX 路径。"""
    base = root()
    rel = Path(path).resolve(strict=False).relative_to(base)
    return rel.as_posix() or "."


def ensure_layout() -> dict[str, bool]:
    """创建受管目录与运行目录，返回可写状态。"""
    settings = get_settings()
    created: dict[str, bool] = {}
    for directory in (
        settings.db_dir,
        settings.backup_dir,
        settings.tmp_dir,
        settings.upload_tmp_dir,
        settings.icons_dir,
        settings.inbox_dir,
        settings.library_dir,
        settings.trash_dir,
        settings.dupes_dir,
    ):
        try:
            directory.mkdir(parents=True, exist_ok=True)
            created[str(directory)] = True
        except OSError:
            created[str(directory)] = False
    return created


def writable() -> bool:
    settings = get_settings()
    probe = settings.tmp_dir / ".write-probe"
    try:
        settings.tmp_dir.mkdir(parents=True, exist_ok=True)
        probe.write_bytes(b"ok")
        probe.unlink()
    except OSError:
        return False
    return True


def mount_writable() -> bool:
    settings = get_settings()
    probe = settings.inbox_dir / ".write-probe"
    try:
        settings.inbox_dir.mkdir(parents=True, exist_ok=True)
        probe.write_bytes(b"ok")
        probe.unlink()
    except OSError:
        return False
    return True


def sync_scope(source_path: str) -> dict[str, bool]:
    """判断受管目录是否位于某个来源的同步范围内。

    key 用角色名（inbox = 待整理、library = 软件库），不是目录名——
    目录名可以按 APP_INBOX_DIR / APP_LIBRARY_DIR 改。
    """
    base = root()
    src = (base / PurePosixPath(source_path)).resolve(strict=False)
    settings = get_settings()
    return {
        "inbox": _is_inside(settings.inbox_dir, src) or settings.inbox_dir == src,
        "library": _is_inside(settings.library_dir, src) or settings.library_dir == src,
    }


def scan_excludes(source_path: str) -> list[Path]:
    """扫描某来源时需要跳过的受管目录（仅当其位于来源内部）。"""
    settings = get_settings()
    base = root()
    src = (base / PurePosixPath(source_path)).resolve(strict=False)
    excludes = []
    for directory in (settings.inbox_dir, settings.library_dir, settings.internal_dir):
        if directory == src or _is_inside(directory, src):
            excludes.append(directory)
    return excludes


def validate_source_path(rel: str) -> str:
    """来源路径校验（§2.1）：存在、可读、不得指向受管目录。"""
    rel_norm = PurePosixPath(rel or ".")
    if str(rel_norm) in ("", "."):
        rel_norm = PurePosixPath(".")
    target = resolve(rel_norm)
    if not target.is_dir():
        raise ValueError(f"来源目录不存在: {rel}")
    settings = get_settings()
    for protected in settings.protected_dirs:
        if target == protected or _is_inside(target, protected):
            settings_names = f"{settings.inbox_name} / {settings.library_name} / {settings.internal_name}"
            raise ValueError(f"来源不能指向受管目录（{settings_names}）")
    if not os.access(target, os.R_OK):
        raise ValueError(f"来源目录不可读: {rel}")
    return rel_norm.as_posix()


def open_read(path: Path):
    """以不跟随符号链接的方式打开只读文件。"""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        raise
    if stat.S_ISLNK(st.st_mode):
        raise PathEscape(f"拒绝读取符号链接: {path}")
    fd = os.open(path, flags)
    return os.fdopen(fd, "rb")


def file_sha256(path: Path, limit_bytes: int | None = None) -> str | None:
    """流式计算 SHA-256；超过 limit 返回 None（大文件延迟计算）。"""
    try:
        if limit_bytes is not None and path.stat().st_size > limit_bytes:
            return None
    except OSError:
        return None
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def unique_target(target: Path) -> Path:
    """目标已存在时追加 (2)、(3)…（判定完整路径）。"""
    if not target.exists():
        return target
    stem = target.stem
    suffix = target.suffix
    for index in range(2, 1000):
        candidate = target.with_name(f"{stem} ({index}){suffix}")
        if not candidate.exists():
            return candidate
    raise OSError(f"无法生成唯一目标名: {target}")


_hardlink_supported: bool | None = None


def probe_hardlink(force: bool = False) -> bool:
    """启动自检一次并缓存：同卷是否支持硬链接（SMB/NFS 上可能不支持）。"""
    global _hardlink_supported
    if _hardlink_supported is not None and not force:
        return _hardlink_supported
    settings = get_settings()
    try:
        settings.trash_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=settings.trash_dir, delete=False) as fh:
            src = Path(fh.name)
            fh.write(b"probe")
        dst = src.with_suffix(".link")
        os.link(src, dst)
        dst.unlink()
        src.unlink()
        _hardlink_supported = True
    except OSError:
        _hardlink_supported = False
    return _hardlink_supported


def move(src: Path, dst: Path, *, force_hash: bool = False) -> dict:
    """原子移动；跨卷时复制 + 校验 + 删除源。

    返回值用于审计：`{"mode": "rename"|"copy", "sha256": ...}`
    """
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(src, dst)
        return {"mode": "rename", "sha256": None}
    except OSError as exc:
        if exc.errno not in (errno.EXDEV, errno.EPERM, errno.EACCES):
            raise
        if not force_hash:
            raise
    # 跨卷：边复制边算哈希
    src_hash = hashlib.sha256()
    dst_hash = hashlib.sha256()
    with open(src, "rb") as fin, open(dst, "wb") as fout:
        for block in iter(lambda: fin.read(1024 * 1024), b""):
            src_hash.update(block)
            fout.write(block)
            dst_hash.update(block)
    if src_hash.hexdigest() != dst_hash.hexdigest() or src.stat().st_size != dst.stat().st_size:
        dst.unlink(missing_ok=True)
        raise OSError("跨卷复制校验失败")
    src.unlink()
    return {"mode": "copy", "sha256": src_hash.hexdigest()}


def link_or_move(src: Path, dst: Path) -> str:
    """回收站入站：同卷优先硬链接，否则移动。返回实际方式。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if probe_hardlink():
        try:
            os.link(src, dst)
            os.unlink(src)
            return "hardlink"
        except OSError:
            pass
    shutil.move(str(src), str(dst))
    return "move"


def disk_usage() -> dict[str, int]:
    settings = get_settings()
    try:
        usage = shutil.disk_usage(settings.mount_root)
    except OSError:
        return {"total": 0, "used": 0, "free": 0}
    return {"total": usage.total, "used": usage.used, "free": usage.free}