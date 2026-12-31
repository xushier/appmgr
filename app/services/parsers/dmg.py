"""DMG 解析：UDIF(koly) → blkx 块表 → 解压 HFS+ → 卷名与应用名。

不依赖 7z。只做三件有用的事：
1. 读 HFS+ 卷头里的卷名（很多 dmg 的卷名就是产品名）；
2. 在解压后的镜像里搜 UTF-16BE 的 `.app`，得到真正的应用名；
3. 平台固定为 macos。

只解压前 `MAX_INFLATE` 字节：这些信息都在卷的前部，没必要把整个镜像铺开。
"""

from __future__ import annotations

import bz2
import plistlib
import struct
import zlib
from pathlib import Path

SECTOR = 512
MAX_INFLATE = 192 * 1024 * 1024
MAX_RUN_OUTPUT = 128 * 1024 * 1024

# blkx run 类型
RUN_ZERO = {0x00000000, 0x00000001, 0x00000002}
RUN_RAW = 0x00000003
RUN_ZLIB = 0x80000005
RUN_BZIP2 = 0x80000006
RUN_ADC = 0x80000007
RUN_LZFSE = 0x80000008
RUN_END = 0xFFFFFFFF
RUN_COMMENT = 0x7FFFFFFE

APP_SUFFIX = ".app".encode("utf-16-be")
PNG_MAGIC = bytes([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A])


class DmgError(ValueError):
    pass


ENCRYPTED_MAGIC = b"encrcdsa"


def looks_encrypted(path: Path) -> bool:
    """整包加密的 DMG。

    判据：没有 `koly` 尾（所以不是 UDIF），且要么是 `encrcdsa` 私有头，
    要么开头是「短头 + 大段 0」的容器结构。正常 dmg 开头是压缩数据，不会有这种零区。
    """
    try:
        size = path.stat().st_size
        with open(path, "rb") as handle:
            head = handle.read(4096)
            handle.seek(max(0, size - 512))
            tail = handle.read(4)
    except OSError:
        return False
    if tail == b"koly":
        return False
    if head.startswith(ENCRYPTED_MAGIC):
        return True
    if len(head) < 1024:
        return False
    tail_part = head[256:]
    zeros = sum(1 for byte in tail_part if byte == 0)
    return zeros / len(tail_part) > 0.9


def _read_koly(handle, size: int) -> tuple[int, int]:
    handle.seek(size - SECTOR)
    tail = handle.read(SECTOR)
    if len(tail) < SECTOR or tail[:4] != b"koly":
        raise DmgError("不是 UDIF（缺少 koly 尾）")
    xml_offset, xml_length = struct.unpack_from(">QQ", tail, 0xD8)
    if not xml_offset or not xml_length or xml_length > 64 * 1024 * 1024:
        raise DmgError("koly 里的 plist 位置无效")
    return xml_offset, xml_length


def _blkx_entries(handle, xml_offset: int, xml_length: int) -> list[bytes]:
    handle.seek(xml_offset)
    blob = handle.read(xml_length)
    try:
        plist = plistlib.loads(blob)
    except Exception as exc:  # noqa: BLE001
        raise DmgError(f"plist 解析失败: {exc}") from exc
    fork = plist.get("resource-fork") or {}
    entries = []
    for item in fork.get("blkx") or []:
        data = item.get("Data")
        if isinstance(data, (bytes, bytearray)) and len(data) > 0xCC:
            entries.append(bytes(data))
    if not entries:
        raise DmgError("没有 blkx 块表")
    return entries


def _runs(blkx: bytes) -> list[tuple[int, int, int, int, int]]:
    """返回 [(type, sectorNumber, sectorCount, compressedOffset, compressedLength)]。"""
    if blkx[:4] != b"mish":
        return []
    count = struct.unpack_from(">I", blkx, 0xC8)[0]
    if count <= 0 or count > 1_000_000:
        return []
    out = []
    offset = 0xCC
    for index in range(count):
        base = offset + index * 40
        if base + 40 > len(blkx):
            break
        run_type, _comment, sector_number, sector_count, comp_offset, comp_length = struct.unpack_from(
            ">IIQQQQ", blkx, base
        )
        if run_type == RUN_END:
            break
        out.append((run_type, sector_number, sector_count, comp_offset, comp_length))
    return out


def _inflate(handle, runs, limit: int) -> bytes:
    """按块表解压，返回 HFS+ 镜像的前 limit 字节。"""
    out = bytearray()
    for run_type, _sector_number, sector_count, comp_offset, comp_length in runs:
        if len(out) >= limit:
            break
        if run_type in RUN_ZERO:
            out += bytes(min(sector_count * SECTOR, max(0, limit - len(out))))
            continue
        if comp_length <= 0:
            continue
        if run_type == RUN_ADC or run_type == RUN_LZFSE:
            # ADC / LZFSE 是 Apple 专有压缩，标准库解不了，直接放弃
            raise DmgError("遇到 ADC/LZFSE 压缩块")
        if run_type == RUN_COMMENT:
            continue
        handle.seek(comp_offset)
        payload = handle.read(min(comp_length, MAX_RUN_OUTPUT))
        if not payload:
            continue
        try:
            if run_type == RUN_RAW:
                chunk = payload
            elif run_type == RUN_ZLIB:
                chunk = zlib.decompress(payload)
            elif run_type == RUN_BZIP2:
                chunk = bz2.decompress(payload)
            else:
                continue
        except (zlib.error, OSError, EOFError):
            continue
        out += chunk[: max(0, limit - len(out))]
    return bytes(out)


def volume_name(image: bytes) -> str | None:
    """HFS+ / HFSX 卷头在偏移 1024，卷名是 HFSUniStr255（0x70 处）。"""
    for offset in (1024, 1024 + 512):
        if len(image) < offset + 0x74:
            continue
        signature = image[offset : offset + 2]
        if signature not in (b"H+", b"HX"):
            continue
        length = struct.unpack_from(">H", image, offset + 0x70)[0]
        if length <= 0 or length > 255:
            continue
        raw = image[offset + 0x72 : offset + 0x72 + length * 2]
        name = raw.decode("utf-16-be", "ignore").strip()
        if name:
            return name
    return None


def app_names(image: bytes, limit: int = 6) -> list[str]:
    """在镜像里搜 UTF-16BE 的 `.app`，取前面紧邻的名字。"""
    found: list[str] = []
    start = 0
    while len(found) < limit:
        index = image.find(APP_SUFFIX, start)
        if index < 0:
            break
        start = index + len(APP_SUFFIX)

        # 往前回溯连续的 UTF-16BE 可打印字符（HFS+ 用 UTF-16BE 存名字）
        cursor = index
        chars: list[str] = []
        while cursor >= 2 and len(chars) < 64:
            high, low = image[cursor - 2], image[cursor - 1]
            if high == 0 and (0x20 <= low < 0x7F):
                chars.append(chr(low))
                cursor -= 2
                continue
            if high >= 0x01 and (high, low) != (0x00, 0x00):
                try:
                    pair = image[cursor - 2 : cursor].decode("utf-16-be")
                except UnicodeDecodeError:
                    break
                if pair.isprintable() and not pair.isspace():
                    chars.append(pair)
                    cursor -= 2
                    continue
            break
        if not chars:
            continue
        name = "".join(reversed(chars)).strip()
        name = name.lstrip(" ./-_")
        # 太长/含控制字符的通常是二进制巧合
        if 2 <= len(name) <= 60 and not any(ord(char) < 0x20 for char in name):
            if name not in found:
                found.append(name)
    return found


_NOISE_TOKENS = (
    "com",
    "finish_installation",
    "remove",
    "uninstall",
    "卸载",
    "helper",
    "updater",
    "autoupdate",
    "widget",
    "framework",
    "plugin",
)


def _clean_candidates(names: list[str]) -> list[str]:
    out: list[str] = []
    for name in names:
        lowered = name.lower().strip()
        if len(lowered) < 3 or len(lowered) > 48:
            continue
        if lowered.startswith("#") or lowered.startswith('"'):
            continue
        if any(token in lowered for token in _NOISE_TOKENS):
            continue
        if any(ord(char) < 0x20 for char in name):
            continue
        if name not in out:
            out.append(name)
    return out


# 组件级的后缀词：去掉之后往往就剩产品名本身
_COMPONENT_WORDS = (
    "healthmonitor",
    "status",
    "widget",
    "helper",
    "agent",
    "daemon",
    "updater",
    "framework",
    "extension",
    "service",
    "launcher",
    "menu",
    "plugin",
    "uninstaller",
    "urllauncher",
    "installer",
    "setup",
)


def _strip_component(name: str) -> str:
    lowered = name.lower()
    for word in _COMPONENT_WORDS:
        for separator in (" ", ".", "-", "_"):
            suffix = separator + word
            if lowered.endswith(suffix) and len(name) > len(suffix):
                return name[: -len(suffix)].strip()
    return name


_LEADING_JUNK = __import__("re").compile(r"^[A-Za-z0-9]\s+(?=[A-Z])")


def strip_leading_junk(name: str) -> str:
    """镜像里名字前面会粘上无关的单个字符（`D SecureCRT_UrlLauncher`）。"""
    trimmed = _LEADING_JUNK.sub("", name)
    return trimmed.strip()


def unique_candidate(names: list[str]) -> str | None:
    """镜像里只有一个像样的 `.app` 时，它就是被安装的东西。

    这时即使文件名对不上（`scrt-sfx-9.0.2-2496.osx_x64.dmg` → `SecureCRT`）
    也应该采信镜像，因为文件名只是发布方的缩写。
    """
    cleaned = [strip_leading_junk(_strip_component(name)) for name in _clean_candidates(names)]
    cleaned = [name for name in cleaned if name]
    if len(cleaned) == 1 and len(cleaned[0]) >= 4:
        return cleaned[0]
    return None


def _norm(text: str) -> str:
    return "".join(char for char in text.lower() if char.isalnum() or "一" <= char <= "鿿")


def choose_app(names: list[str], stem: str) -> str | None:
    """从镜像里搜到的候选挑一个最像“这个 dmg 装的是什么”的名字。

    典型噪声：`com`、`Finder`（出现在 TotalFinder 里）、`CleanMyMac X HealthMonitor`
    这类子组件。按「前缀命中 > 包含命中 > 首词命中」打分，命中里取最长的那个。
    """
    trimmed: list[str] = []
    for name in _clean_candidates(names):
        base = _strip_component(name)
        if base and base not in trimmed:
            trimmed.append(base)
    if not trimmed:
        return None

    target = _norm(stem)
    if not target:
        return trimmed[0]

    prefix = [name for name in trimmed if target.startswith(_norm(name))]
    if prefix:
        return max(prefix, key=lambda name: len(_norm(name)))

    contained = [name for name in trimmed if _norm(name) in target]
    if contained:
        return max(contained, key=lambda name: len(_norm(name)))

    head = target[:6]
    near = [name for name in trimmed if head and head in _norm(name)]
    if near:
        return min(near, key=lambda name: len(_norm(name)))

    return min(trimmed, key=len)


def _png_from_icns(blob: bytes) -> bytes | None:
    """ICNS 的 ic07/ic08/ic09/ic10 块里直接就是 PNG，取最大的那张。"""
    best: bytes | None = None
    offset = 8
    while offset + 8 <= len(blob):
        length = struct.unpack_from(">I", blob, offset + 4)[0]
        if length < 8 or offset + length > len(blob):
            break
        payload = blob[offset + 8 : offset + length]
        if payload[:8] == PNG_MAGIC:
            if best is None or len(payload) > len(best):
                best = payload
        offset += length
    return best


def icon_png(image: bytes, limit: int = 8) -> bytes | None:
    """在镜像里找 `.icns`（Application Icon），挑最大的那张 PNG。"""
    best: bytes | None = None
    position = 0
    scanned = 0
    while scanned < limit:
        index = image.find(b"icns", position)
        if index < 0:
            break
        position = index + 4
        scanned += 1
        if index + 8 > len(image):
            break
        total = struct.unpack_from(">I", image, index + 4)[0]
        if total < 16 or total > 40 * 1024 * 1024 or index + total > len(image):
            continue
        png = _png_from_icns(image[index : index + total])
        if png and (best is None or len(png) > len(best)):
            best = png
    return best


def _plausible(name: str, stem: str) -> bool:
    """选出来的名字至少要和文件名沾点边，否则宁可回退文件名。"""
    left = _norm(name)
    right = _norm(stem)
    if not left or not right:
        return False
    if left in right or right in left:
        return True
    best = 0
    for index in range(len(left)):
        for size in range(best + 1, len(left) - index + 1):
            if left[index : index + size] in right:
                best = size
            else:
                break
    return best >= 4


def parse(path: Path) -> tuple[str | None, list[str]]:
    """返回 (卷名, 应用名列表)。"""
    size = path.stat().st_size
    if size < 1024:
        raise DmgError("文件太小")
    with open(path, "rb") as handle:
        xml_offset, xml_length = _read_koly(handle, size)
        entries = _blkx_entries(handle, xml_offset, xml_length)
        # 第一个 blkx 通常是分区表，第二个起才是 HFS+ 本体
        image = b""
        for blkx in entries:
            runs = _runs(blkx)
            if not runs:
                continue
            try:
                candidate = _inflate(handle, runs, MAX_INFLATE)
            except DmgError:
                continue
            if len(candidate) > len(image):
                image = candidate
            if volume_name(candidate):
                break

    if not image:
        raise DmgError("没有可解压的 HFS+ 镜像")
    return volume_name(image), _clean_candidates(app_names(image))


def parse_full(path: Path):
    """返回 (卷名, 候选名, 图标 PNG) —— 比 parse() 多解一次图标。"""
    size = path.stat().st_size
    if size < 1024:
        raise DmgError("文件太小")
    with open(path, "rb") as handle:
        xml_offset, xml_length = _read_koly(handle, size)
        entries = _blkx_entries(handle, xml_offset, xml_length)
        image = b""
        for blkx in entries:
            runs = _runs(blkx)
            if not runs:
                continue
            try:
                candidate = _inflate(handle, runs, MAX_INFLATE)
            except DmgError:
                continue
            if len(candidate) > len(image):
                image = candidate
            if volume_name(candidate):
                break
    if not image:
        raise DmgError("没有可解压的 HFS+ 镜像")
    return volume_name(image), _clean_candidates(app_names(image)), icon_png(image)