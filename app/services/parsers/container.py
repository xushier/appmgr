"""ISO 卷标与 deb 控制信息（都不依赖外部工具）。"""

from __future__ import annotations

import gzip
import io
import lzma
import struct
import tarfile
from pathlib import Path


class ArchiveError(ValueError):
    pass


# ---------------- ISO9660 ----------------


def iso_volume_label(path: Path) -> str | None:
    """读 ISO9660 的主卷描述符（扇区 16，偏移 40 起 32 字节）。"""
    try:
        with open(path, "rb") as handle:
            handle.seek(16 * 2048)
            sector = handle.read(2048)
    except OSError:
        return None
    if len(sector) < 88 or sector[1:6] != b"CD001" or sector[0] != 1:
        return None
    label = sector[40:72].decode("ascii", "ignore").strip(" \0")
    return label or None


# ---------------- deb（ar 归档 + control） ----------------


def _ar_members(data: bytes) -> list[tuple[str, bytes]]:
    if not data.startswith(b"!<arch>\n"):
        raise ArchiveError("不是 ar 归档")
    members: list[tuple[str, bytes]] = []
    offset = 8
    while offset + 60 <= len(data):
        header = data[offset : offset + 60]
        name = header[0:16].decode("ascii", "ignore").strip().rstrip("/")
        try:
            size = int(header[48:58].decode("ascii", "ignore").strip() or 0)
        except ValueError:
            break
        start = offset + 60
        payload = data[start : start + size]
        if name:
            members.append((name, payload))
        offset = start + size + (size % 2)
    return members


def deb_info(path: Path) -> dict[str, str]:
    """从 control.tar.{gz,xz} 里读 Package / Version / Maintainer / Description。"""
    with open(path, "rb") as handle:
        head = handle.read(min(64 * 1024, path.stat().st_size))
    members = _ar_members(head)
    control_name, control_blob = "", b""

    # control 归档有时在文件后部，按需再读一次完整内容（deb 一般几十 MB 内）
    target = next((name for name, _ in members if name.startswith("control.tar")), None)
    if target and len(head) < path.stat().st_size:
        raw = path.read_bytes()
        members = [(name, blob) for name, blob in _ar_members(raw)]
        control_name = target
        control_blob = dict(members).get(target, b"")
    elif target:
        control_name = target
        control_blob = dict(members).get(target, b"")

    if not control_blob:
        raise ArchiveError("没有 control.tar")

    if control_name.endswith(".gz"):
        control_blob = gzip.decompress(control_blob)
    elif control_name.endswith(".xz"):
        control_blob = lzma.decompress(control_blob)
    elif control_name.endswith(".zst"):
        raise ArchiveError("不支持 zstd 压缩的 control")

    text = ""
    with tarfile.open(fileobj=io.BytesIO(control_blob)) as archive:
        for member in archive.getmembers():
            if member.name.rstrip("/").endswith("control") and member.isfile():
                handle = archive.extractfile(member)
                if handle is not None:
                    text = handle.read(64 * 1024).decode("utf-8", "ignore")
                break
    if not text:
        raise ArchiveError("control 为空")

    result: dict[str, str] = {}
    for line in text.splitlines():
        if not line or line.startswith(" "):
            continue
        key, _, value = line.partition(":")
        key = key.strip().lower()
        if key in {"package", "version", "maintainer", "description", "homepage", "section"}:
            result[key] = value.strip()
    return result


# ---------------- 格式嗅探（扩展名不可信时用） ----------------


def sniff(path: Path) -> str | None:
    """按文件头猜真实格式。飞牛的 .fpk、.bin 这类靠 magic 比扩展名可靠。"""
    try:
        with open(path, "rb") as handle:
            head = handle.read(512 * 1024)
    except OSError:
        return None
    if head[:6] == b"7z\xbc\xaf\x27\x1c":
        return "7z"
    if head[:2] == b"\x1f\x8b":
        return "gz"
    if head[:6] == b"\xfd7zXZ\x00":
        return "xz"
    if head[:4] == b"PK\x03\x04" or head[:4] == b"PK\x05\x06":
        return "zip"
    if head.startswith(b"!<arch>\n"):
        return "deb"
    if head[:2] == b"MZ":
        return "exe"
    if len(head) > 34569 and head[32769:32774] == b"CD001":
        return "iso"
    if head[257:262] == b"ustar":
        return "tar"
    return None


def tar_volume_name(path: Path) -> str | None:
    """tar(.gz) 里唯一的顶层目录名，常就是程序名。"""
    try:
        if path.suffix.lower() == ".gz":
            with gzip.open(path, "rb") as handle:
                with tarfile.open(fileobj=handle, mode="r|") as archive:
                    tops = set()
                    for member in archive:
                        top = member.name.split("/")[0]
                        if top:
                            tops.add(top)
                        if len(tops) > 4:
                            break
        else:
            with tarfile.open(path, mode="r|") as archive:
                tops = set()
                for member in archive:
                    top = member.name.split("/")[0]
                    if top:
                        tops.add(top)
                    if len(tops) > 4:
                        break
    except (OSError, tarfile.TarError, EOFError):
        return None
    return tops.pop() if len(tops) == 1 else None


def read_le_u16(data: bytes, offset: int) -> int:
    return struct.unpack_from("<H", data, offset)[0]