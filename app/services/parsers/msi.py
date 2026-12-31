"""MSI 解析：CFB(OLE2) 容器 + Property 表 + SummaryInformation。

MSI 里最可靠的信息在 `Property` 流（ProductName / ProductVersion / Manufacturer），
但它是 Windows Installer 的压缩字符串表，且有些包会把流名也做私有编码。
所以这里做两条路：
1. `Property` 表 — 首选，字段最全；
2. `SummaryInformation` 属性集 — 兜底，能拿到 Title / Author / Template。
两条路都拿不到时回退文件名。
"""

from __future__ import annotations

import mmap
import re
import struct
from pathlib import Path

from .base import ParseResult, normalize_arch, normalize_platform

MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
FREESECT = 0xFFFFFFFF
ENDOFCHAIN = 0xFFFFFFFE
MAX_STREAM_BYTES = 32 * 1024 * 1024

CODEPAGE_ALIASES = {0: "cp1252", 1200: "utf-16-le", 65001: "utf-8"}

# SummaryInformation 的 PID
PID_CODEPAGE = 1
PID_TITLE = 2
PID_SUBJECT = 3
PID_AUTHOR = 4
PID_KEYWORDS = 5
PID_COMMENTS = 6
PID_TEMPLATE = 7

GENERIC_TITLES = {
    "installation database",
    "installer",
    "installation",
    "setup",
    "安装程序",
    "安装数据库",
}


class MsiError(ValueError):
    pass


class CFB:
    """最小可用的 Compound File Binary 读取器。"""

    def __init__(self, data) -> None:
        if len(data) < 512 or bytes(data[:8]) != MAGIC:
            raise MsiError("不是 OLE2 复合文档")
        self.data = data
        self.sector_size = 1 << struct.unpack_from("<H", data, 30)[0]
        self.mini_sector_size = 1 << struct.unpack_from("<H", data, 32)[0]
        self.num_fat = struct.unpack_from("<I", data, 44)[0]
        self.first_dir = struct.unpack_from("<I", data, 48)[0]
        self.mini_cutoff = struct.unpack_from("<I", data, 56)[0]
        self.first_minifat = struct.unpack_from("<I", data, 60)[0]
        self.num_minifat = struct.unpack_from("<I", data, 64)[0]
        self.first_difat = struct.unpack_from("<I", data, 68)[0]
        self.num_difat = struct.unpack_from("<I", data, 72)[0]

        self._sizes: dict[tuple[int, int, int], int] = {}
        self.fat = self._read_fat()
        self.minifat = self._read_chain_u32(self.first_minifat, self.num_minifat)
        self.entries = self._read_directory()
        self.root = next((entry for entry in self.entries if entry["type"] == 5), None)

    def _sector(self, index: int) -> bytes:
        start = (index + 1) * self.sector_size
        if start >= len(self.data):
            raise MsiError(f"扇区 {index} 越界")
        return bytes(self.data[start : start + self.sector_size])

    def _read_fat(self) -> list[int]:
        fat_sectors: list[int] = []
        for index in range(109):
            value = struct.unpack_from("<I", self.data, 76 + index * 4)[0]
            if value == FREESECT:
                break
            fat_sectors.append(value)
        sector = self.first_difat
        guard = 0
        while sector not in (FREESECT, ENDOFCHAIN) and guard < 4096:
            guard += 1
            try:
                block = self._sector(sector)
            except MsiError:
                break
            values = struct.unpack_from(f"<{len(block) // 4}I", block)
            for value in values[:-1]:
                if value != FREESECT:
                    fat_sectors.append(value)
            sector = values[-1]

        fat: list[int] = []
        for sector_index in fat_sectors[: self.num_fat or len(fat_sectors)]:
            try:
                block = self._sector(sector_index)
            except MsiError:
                continue
            fat.extend(struct.unpack_from(f"<{len(block) // 4}I", block))
        return fat

    def _chain(self, start: int, table: list[int], limit: int = 1 << 20) -> list[int]:
        chain: list[int] = []
        sector = start
        while sector not in (FREESECT, ENDOFCHAIN) and len(chain) < limit:
            chain.append(sector)
            if sector >= len(table):
                break
            sector = table[sector]
        return chain

    def _read_chain_u32(self, start: int, count: int) -> list[int]:
        values: list[int] = []
        for sector in self._chain(start, self.fat)[: max(count, 0)]:
            try:
                block = self._sector(sector)
            except MsiError:
                break
            values.extend(struct.unpack_from(f"<{len(block) // 4}I", block))
        return values

    def _read_directory(self) -> list[dict]:
        raw = b"".join(self._sector(index) for index in self._chain(self.first_dir, self.fat))
        entries: list[dict] = []
        for offset in range(0, len(raw) - 127, 128):
            name_length = struct.unpack_from("<H", raw, offset + 64)[0]
            entry_type = raw[offset + 66]
            if entry_type not in (1, 2, 5):
                continue
            if name_length < 2 or name_length > 64:
                name = raw[offset : offset + 32].decode("utf-16-le", "ignore").split(chr(0))[0]
            else:
                name = raw[offset : offset + name_length - 2].decode("utf-16-le", "ignore")
            start = struct.unpack_from("<I", raw, offset + 116)[0]
            size = struct.unpack_from("<Q", raw, offset + 120)[0]
            entries.append({"name": name, "type": entry_type, "start": start, "size": size})
        return entries

    def stream(self, name: str) -> bytes | None:
        entry = next((item for item in self.entries if item["name"] == name and item["type"] == 2), None)
        if entry is None:
            return None
        size = min(int(entry["size"]), MAX_STREAM_BYTES)
        if size <= 0:
            return b""
        if size < self.mini_cutoff and self.root is not None:
            return self._read_mini(entry["start"], size)
        chunks = [self._sector(index) for index in self._chain(entry["start"], self.fat)]
        return b"".join(chunks)[:size]

    def _read_mini(self, start: int, size: int) -> bytes:
        if self.root is None:
            raise MsiError("缺少根目录项")
        mini_stream = b"".join(self._sector(index) for index in self._chain(self.root["start"], self.fat))
        out = bytearray()
        sector = start
        guard = 0
        while sector not in (FREESECT, ENDOFCHAIN) and len(out) < size and guard < 1 << 20:
            guard += 1
            begin = sector * self.mini_sector_size
            out += mini_stream[begin : begin + self.mini_sector_size]
            if sector >= len(self.minifat):
                break
            sector = self.minifat[sector]
        return bytes(out[:size])


def _open_cfb(path: Path) -> tuple[CFB, mmap.mmap, Path]:
    handle = open(path, "rb")
    mapped = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
    try:
        return CFB(mapped), mapped, path
    finally:
        handle.close()


def _with_cfb(path: Path, callback):
    handle = open(path, "rb")
    try:
        with mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as mapped:
            return callback(CFB(mapped))
    finally:
        handle.close()


# ---------------- Property 表 ----------------


def msi_strings(pool: bytes) -> list[str]:
    """Windows Installer 的字符串池：1/2/3 字节长度前缀。"""
    strings: list[str] = []
    offset = 0
    length = len(pool)
    while offset < length:
        first = pool[offset]
        if first < 0x80:
            size = first
            offset += 1
        elif first < 0xC0:
            if offset + 1 >= length:
                break
            size = ((first & 0x3F) << 8) | pool[offset + 1]
            offset += 2
        elif first < 0xE0:
            if offset + 2 >= length:
                break
            size = ((first & 0x1F) << 16) | (pool[offset + 1] << 8) | pool[offset + 2]
            offset += 3
        else:
            break
        if size <= 0:
            strings.append("")
            continue
        raw = pool[offset : offset + size]
        offset += size
        text = raw.split(bytes(1))[0]
        strings.append(text.decode("utf-8", "ignore").strip())
    return strings


def parse_table(data: bytes) -> list[list[str]]:
    if len(data) < 4:
        return []
    offset = 0
    column_count = struct.unpack_from("<H", data, offset)[0]
    offset += 2
    if column_count == 0 or column_count > 64:
        return []
    for _ in range(column_count):
        if offset + 2 > len(data):
            return []
        refs = struct.unpack_from("<H", data, offset)[0]
        offset += 2 + 4 * refs
    if offset + 2 > len(data):
        return []
    row_count = struct.unpack_from("<H", data, offset)[0]
    offset += 2

    rows: list[list[int]] = []
    for _ in range(row_count):
        if offset + 2 > len(data):
            return []
        refs = struct.unpack_from("<H", data, offset)[0]
        offset += 2
        if refs == 0:
            refs = column_count
        if offset + 2 * refs > len(data):
            return []
        rows.append(list(struct.unpack_from(f"<{refs}H", data, offset)))
        offset += 2 * refs

    strings = msi_strings(data[offset:])

    def resolve(index: int) -> str:
        if index == 0:
            return ""
        target = index - 1
        return strings[target] if 0 <= target < len(strings) else ""

    return [[resolve(value) for value in row] for row in rows]


def properties(path: Path) -> dict[str, str]:
    def extract(cfb: CFB) -> dict[str, str]:
        blob = cfb.stream("Property")
        if not blob:
            raise MsiError("没有 Property 流")
        result: dict[str, str] = {}
        for row in parse_table(blob):
            if len(row) >= 2 and row[0]:
                result.setdefault(row[0], row[1])
        return result

    return _with_cfb(path, extract)


# ---------------- SummaryInformation ----------------


def _decode(value: bytes, codepage: int) -> str:
    """LPSTR 常见两种存法：真按 codepage，或者其实写的是 UTF-8。

    很多中文安装包把 UTF-8 塞进 LPSTR，codepage 却写 1252/936，
    按 codepage 解就会得到 "½á¹¹¿ìËÙ" 这类乱码，所以先试 UTF-8。
    """
    try:
        text = value.decode("utf-8")
        if text:
            return text
    except UnicodeDecodeError:
        pass
    codec = CODEPAGE_ALIASES.get(codepage) or f"cp{codepage}"
    try:
        return value.decode(codec, "ignore")
    except LookupError:
        return value.decode("latin-1", "ignore")


def summary(path: Path) -> dict[int, str]:
    """读 SummaryInformation 属性集。流名以 0x05 开头，按前缀找即可。"""

    def extract(cfb: CFB) -> dict[int, str]:
        entry = next(
            (
                item
                for item in cfb.entries
                if item["type"] == 2 and item["name"].startswith(chr(5)) and 0 < item["size"] < 1024 * 1024
            ),
            None,
        )
        if entry is None:
            return {}
        blob = cfb.stream(entry["name"])
        return _parse_property_set(blob) if blob else {}

    return _with_cfb(path, extract)


def _parse_property_set(blob: bytes) -> dict[int, str]:
    if not blob or len(blob) < 48:
        return {}
    if struct.unpack_from("<H", blob, 0)[0] != 0xFFFE:
        return {}
    section_count = struct.unpack_from("<I", blob, 24)[0]
    if section_count <= 0 or section_count > 8 or 28 + 20 > len(blob):
        return {}

    section_offset = struct.unpack_from("<I", blob, 28 + 16)[0]
    if section_offset + 8 > len(blob):
        return {}
    size, prop_count = struct.unpack_from("<II", blob, section_offset)
    if size <= 0 or prop_count <= 0 or prop_count > 256:
        return {}

    entries: dict[int, tuple[int, int]] = {}
    for index in range(prop_count):
        position = section_offset + 8 + index * 8
        if position + 8 > len(blob):
            break
        pid, value_offset = struct.unpack_from("<II", blob, position)
        entries[pid] = (position, value_offset)

    codepage = 1252
    if PID_CODEPAGE in entries:
        _pos, value_offset = entries[PID_CODEPAGE]
        raw_pos = section_offset + value_offset
        if raw_pos + 6 <= len(blob):
            type_code = struct.unpack_from("<I", blob, raw_pos)[0]
            if type_code == 0x02:
                codepage = struct.unpack_from("<H", blob, raw_pos + 4)[0]

    result: dict[int, str] = {}
    for pid, (_pos, value_offset) in entries.items():
        raw_pos = section_offset + value_offset
        if raw_pos + 4 > len(blob):
            continue
        try:
            type_code = struct.unpack_from("<I", blob, raw_pos)[0]
            if type_code == 0x1E:  # LPSTR
                length = struct.unpack_from("<I", blob, raw_pos + 4)[0]
                payload = bytes(blob[raw_pos + 8 : raw_pos + 8 + min(length, 4096)])
                text = _decode(payload, codepage)
            elif type_code == 0x1F:  # LPWSTR
                length = struct.unpack_from("<I", blob, raw_pos + 4)[0]
                text = bytes(blob[raw_pos + 8 : raw_pos + 8 + min(length, 2048) * 2]).decode("utf-16-le", "ignore")
            else:
                continue
        except struct.error:
            continue
        text = text.split(chr(0), 1)[0].strip()
        if text:
            result[pid] = text
    return result


def _parse_via_msiinfo(path: Path) -> ParseResult | None:
    """F 盘逻辑：msiinfo export 读 Property 表（需要 msitools）。"""
    import shutil
    import subprocess

    if shutil.which("msiinfo") is None:
        return None
    try:
        completed = subprocess.run(
            ["msiinfo", "export", str(path), "Property"],
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0:
        return None
    props: dict[str, str] = {}
    for line in completed.stdout.splitlines()[1:]:
        parts = line.split("	")
        if len(parts) >= 2:
            props[parts[0]] = parts[1]
        elif " " in line:
            key, _, value = line.partition(" ")
            props[key] = value.strip()
    product = props.get("ProductName")
    if not product:
        return None
    return ParseResult(
        product_name=product,
        company=props.get("Manufacturer"),
        version=props.get("ProductVersion"),
        description=props.get("ProductCode"),
        platform="windows",
        confidence=0.85,
        category_hint="official_installer",
        extra={"parser": "msi", "properties": props},
    )


def parse(path: Path, ext: str = "msi") -> ParseResult | None:
    fast = _parse_via_msiinfo(Path(path))
    if fast is not None:
        return fast
    props: dict[str, str] = {}
    try:
        props = properties(path)
    except (MsiError, OSError, struct.error, ValueError):
        props = {}

    info: dict[int, str] = {}
    try:
        info = summary(path)
    except (MsiError, OSError, struct.error, ValueError):
        info = {}

    if not props and not info:
        return None

    name = (props.get("ProductName") or "").strip() or None
    version = (props.get("ProductVersion") or "").strip() or None
    company = (props.get("Manufacturer") or "").strip() or None

    if not name:
        title = (info.get(PID_TITLE) or "").strip()
        if title and title.lower() not in GENERIC_TITLES:
            name = title
    if not company:
        author = (info.get(PID_AUTHOR) or "").strip()
        # Author 常常是官网地址或邮箱，那不算公司
        if author and "://" not in author and "@" not in author:
            company = author
    if not version:
        match = re.search(r"[Vv](\d+(?:\.\d+){0,3})", info.get(PID_TITLE) or "")
        if match:
            version = match.group(1)

    template = props.get("Template") or info.get(PID_TEMPLATE) or ""
    arch = "x64" if ("x64" in template.lower() or props.get("VersionNT64")) else None

    signals = sum(1 for value in (name, version, company) if value)
    return ParseResult(
        product_name=name,
        company=company,
        version=version,
        description=(props.get("Comments") or info.get(PID_COMMENTS) or "").strip() or None,
        platform=normalize_platform("windows", ext),
        arch=normalize_arch(arch),
        confidence=min(0.45 + 0.15 * signals, 0.95),
        category_hint="official_installer",
        extra={
            "source": "msi",
            "upgrade_code": props.get("UpgradeCode"),
            "product_code": props.get("ProductCode"),
            "property_count": len(props),
            "summary": {str(pid): info[pid] for pid in (PID_TITLE, PID_SUBJECT, PID_AUTHOR) if pid in info},
        },
    )