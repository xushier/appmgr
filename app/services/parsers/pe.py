"""纯标准库的 PE 解析：VERSIONINFO + 图标（不依赖 pefile）。

Windows 可执行文件里最可靠的元数据在资源段：
- RT_VERSION(16) → VS_VERSIONINFO，含 ProductName / CompanyName / FileVersion
- RT_GROUP_ICON(14) → 图标组目录，指向若干 RT_ICON(3) 图像

这里用 struct 手工走一遍 PE 结构。任何越界、畸形数据都抛 `PEError`，
由上层回退到文件名解析——绝不因为一个坏文件中断扫描。
"""

from __future__ import annotations

import mmap
import os
import struct

RT_ICON = 3
RT_GROUP_ICON = 14
RT_VERSION = 16

VS_FFI_SIGNATURE = 0xFEEF04BD
STRING_KEYS = {
    "ProductName",
    "CompanyName",
    "FileDescription",
    "FileVersion",
    "ProductVersion",
    "OriginalFilename",
    "LegalCopyright",
    "InternalName",
}


class PEError(ValueError):
    pass


def _u16(data: bytes, offset: int) -> int:
    if offset + 2 > len(data):
        raise PEError("读取超出文件末尾")
    return struct.unpack_from("<H", data, offset)[0]


def _u32(data: bytes, offset: int) -> int:
    if offset + 4 > len(data):
        raise PEError("读取超出文件末尾")
    return struct.unpack_from("<I", data, offset)[0]


class PE:
    """最小的 PE 读取器：只需要节表与资源目录。"""

    def __init__(self, data: bytes) -> None:
        if len(data) < 0x40 or data[:2] != b"MZ":
            raise PEError("不是 PE 文件（缺少 MZ 头）")
        pe_offset = _u32(data, 0x3C)
        if pe_offset + 24 > len(data) or data[pe_offset : pe_offset + 4] != b"PE\0\0":
            raise PEError("不是 PE 文件（缺少 PE 签名）")

        self.data = data
        coff = pe_offset + 4
        self.machine = _u16(data, coff)
        section_count = _u16(data, coff + 2)
        optional_size = _u16(data, coff + 16)

        optional = coff + 20
        magic = _u16(data, optional)
        self.is_pe32_plus = magic == 0x20B
        if magic not in (0x10B, 0x20B):
            raise PEError("未知的可选头 magic")

        # DataDirectory 的起始偏移：PE32 = 96，PE32+ = 112
        dd_offset = optional + (112 if self.is_pe32_plus else 96)
        rva_count = _u32(data, dd_offset - 4)
        self.data_dirs: list[tuple[int, int]] = []
        for index in range(min(rva_count, 16)):
            base = dd_offset + index * 8
            if base + 8 > len(data):
                break
            self.data_dirs.append((_u32(data, base), _u32(data, base + 4)))

        # 节表
        sections = optional + optional_size
        self.sections: list[tuple[int, int, int, int]] = []
        for index in range(section_count):
            base = sections + index * 40
            if base + 40 > len(data):
                break
            virtual_size = _u32(data, base + 8)
            virtual_address = _u32(data, base + 12)
            raw_size = _u32(data, base + 16)
            raw_ptr = _u32(data, base + 20)
            self.sections.append((virtual_address, virtual_size, raw_size, raw_ptr))

    def rva_to_offset(self, rva: int) -> int:
        if rva == 0:
            raise PEError("RVA 为 0")
        for virtual_address, virtual_size, raw_size, raw_ptr in self.sections:
            span = max(virtual_size, raw_size)
            if virtual_address <= rva < virtual_address + span:
                delta = rva - virtual_address
                if delta >= raw_size:
                    raise PEError("RVA 落在未初始化区")
                offset = raw_ptr + delta
                if offset >= len(self.data):
                    raise PEError("偏移超出文件末尾")
                return offset
        if rva < len(self.data):
            return rva
        raise PEError("RVA 不属于任何节")

    # -------- 资源目录 --------

    def resource_entries(self) -> dict[int, list[tuple[int, int, int]]]:
        """返回 {资源类型: [(名字/ID, 语言, 数据偏移)]}。"""
        if len(self.data_dirs) < 3:
            raise PEError("没有资源目录")
        res_rva = self.data_dirs[2][0]
        res_size = self.data_dirs[2][1]
        if not res_rva:
            raise PEError("没有资源目录")
        base = self.rva_to_offset(res_rva)

        result: dict[int, list[tuple[int, int, int]]] = {}

        def walk_dir(offset: int, level: int, type_id: int | None, name_id: int) -> None:
            if offset + 16 > len(self.data) or level > 2:
                return
            named = _u16(self.data, offset + 12)
            ids = _u16(self.data, offset + 14)
            total = min(named + ids, 4096)
            for index in range(total):
                entry = offset + 16 + index * 8
                if entry + 8 > len(self.data):
                    return
                name_field = _u32(self.data, entry)
                offset_field = _u32(self.data, entry + 4)
                ident = name_field & 0x7FFFFFFF
                is_dir = bool(offset_field & 0x80000000)
                child = base + (offset_field & 0x7FFFFFFF)
                if not is_dir:
                    # 叶子：数据项
                    if type_id is not None and child + 16 <= len(self.data):
                        data_rva = _u32(self.data, child)
                        data_size = _u32(self.data, child + 4)
                        try:
                            file_offset = self.rva_to_offset(data_rva)
                        except PEError:
                            continue
                        result.setdefault(type_id, []).append((name_id, ident, file_offset))
                        self._sizes[(type_id, name_id, ident)] = data_size
                    continue
                if level == 0:
                    walk_dir(child, 1, ident, 0)
                elif level == 1:
                    walk_dir(child, 2, type_id, ident)

        self._sizes: dict[tuple[int, int, int], int] = {}
        walk_dir(base, 0, None, 0)
        return result

    def resource_bytes(self, type_id: int, name_id: int, lang_id: int) -> bytes:
        entries = self.resource_entries().get(type_id) or []
        for entry_name, entry_lang, offset in entries:
            if entry_name == name_id and (lang_id == 0 or entry_lang == lang_id):
                size = self._sizes.get((type_id, entry_name, entry_lang), 0)
                if size <= 0 or offset + size > len(self.data):
                    raise PEError("资源长度异常")
                return self.data[offset : offset + size]
        raise PEError(f"找不到资源 type={type_id} name={name_id}")

    def all_resources(self, type_id: int) -> list[tuple[int, int, int, int]]:
        entries = self.resource_entries().get(type_id) or []
        out = []
        for name_id, lang_id, offset in entries:
            out.append((name_id, lang_id, offset, self._sizes.get((type_id, name_id, lang_id), 0)))
        return out


def _decode_utf16(data: bytes, start: int, limit: int) -> str:
    end = start
    while end + 1 < limit and not (data[end] == 0 and data[end + 1] == 0):
        end += 2
    return data[start:end].decode("utf-16-le", "ignore")


def _walk_version(data: bytes, start: int, end: int, path: tuple[str, ...], out: dict) -> None:
    """遍历 VS_VERSIONINFO 树。

    真实安装包对不齐规范是常态，这里按已见到的偏差做了兼容：
    - Inno Setup 把字符串条目的 wType 写成 0（规范是 1），并且此时
      wValueLength 表示「字节数」而不是「字符数」；
    - 少数打包器不把值按 4 字节对齐（VS_FIXEDFILEINFO 出现在未对齐处）。
    """
    offset = start
    guard = 0
    while offset + 6 <= end and guard < 64:
        guard += 1
        length, value_len, vtype = struct.unpack_from("<HHH", data, offset)
        if length < 6 or offset + length > end:
            return
        block_end = offset + length
        key = _decode_utf16(data, offset + 6, block_end)
        raw_value_offset = offset + 6 + (len(key) + 1) * 2
        value_offset = raw_value_offset + (-(raw_value_offset - offset)) % 4

        # VS_FIXEDFILEINFO：对齐与未对齐两个位置都试
        if vtype == 0 and value_len >= 52:
            for probe in (value_offset, raw_value_offset):
                if probe + 52 > block_end:
                    continue
                candidate = data[probe : probe + 52]
                if struct.unpack_from("<I", candidate, 0)[0] == VS_FFI_SIGNATURE:
                    out["fixed"] = candidate
                    break

        # 字符串条目：wType=0 也要接受（字节长度），wType=1 是字符长度
        if key in STRING_KEYS and value_len > 0:
            chars = value_len if vtype == 1 else value_len // 2
            chars = min(chars, (block_end - value_offset) // 2)
            if chars > 0:
                raw = data[value_offset : value_offset + chars * 2]
                # 很多安装器用空格补齐固定宽度（如 'Cursor                '），必须 strip
                out.setdefault("strings", {})[key] = (
                    raw.decode("utf-16-le", "ignore").replace(chr(0), " ").strip()
                )

        child_start = value_offset + value_len * (2 if vtype == 1 else 1)
        child_start += (-(child_start - offset)) % 4
        if child_start < block_end:
            _walk_version(data, child_start, block_end, path + (key,), out)
        offset = block_end + (-(block_end - start)) % 4


def _four(a: int, b: int) -> str:
    return f"{a >> 16}.{a & 0xFFFF}.{b >> 16}.{b & 0xFFFF}"


def version_info(pe: PE) -> dict[str, str]:
    entries = pe.all_resources(RT_VERSION)
    if not entries:
        raise PEError("没有版本资源")
    name_id, lang_id, offset, size = entries[0]
    raw = pe.data[offset : offset + size]
    out: dict = {}
    _walk_version(raw, 0, len(raw), (), out)

    strings: dict[str, str] = out.get("strings") or {}
    fixed = out.get("fixed")
    result: dict[str, str] = {}
    if strings.get("ProductName"):
        result["product_name"] = strings["ProductName"]
    if strings.get("CompanyName"):
        result["company"] = strings["CompanyName"]
    if strings.get("FileDescription"):
        result["description"] = strings["FileDescription"]

    file_version = strings.get("FileVersion")
    product_version = strings.get("ProductVersion")
    if fixed and len(fixed) >= 52:
        _, _, fms, fls, pms, pls = struct.unpack_from("<6I", fixed, 0)
        if not file_version and (fms or fls):
            file_version = _four(fms, fls)
        if not product_version and (pms or pls):
            product_version = _four(pms, pls)
    version = (product_version or file_version or "").strip()
    if version:
        result["version"] = version
    return result


def icon_bytes(pe: PE) -> bytes | None:
    """把 RT_GROUP_ICON + RT_ICON 拼成合法的 .ico。"""
    groups = pe.all_resources(RT_GROUP_ICON)
    if not groups:
        return None
    _, _, offset, size = groups[0]
    raw = pe.data[offset : offset + size]
    if len(raw) < 6:
        return None
    reserved, icon_type, count = struct.unpack_from("<HHH", raw, 0)
    if icon_type != 1 or count <= 0:
        return None

    icons = {(name_id, lang_id): (offset_, size_) for name_id, lang_id, offset_, size_ in pe.all_resources(RT_ICON)}

    candidates = []
    for index in range(min(count, 64)):
        base = 6 + index * 14
        if base + 14 > len(raw):
            break
        width, height, colors, _r, planes, bit_count, bytes_in_res, node_id = struct.unpack_from("<BBBBHHIH", raw, base)
        width = width or 256
        height = height or 256
        payload = None
        for (name_id, lang_id), (data_offset, data_size) in icons.items():
            if name_id == node_id:
                payload = pe.data[data_offset : data_offset + data_size]
                break
        if not payload:
            continue
        # 优先 256/48 这类大图：像素多、位数高的更清晰
        score = (width * height, bit_count, bytes_in_res)
        candidates.append((score, width, height, colors, planes, bit_count, bytes_in_res, payload))

    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)

    header = struct.pack("<HHH", 0, 1, len(candidates))
    directory = b""
    payloads = b""
    data_offset = 6 + 16 * len(candidates)
    for _score, width, height, colors, planes, bit_count, bytes_in_res, payload in candidates:
        directory += struct.pack(
            "<BBBBHHII",
            0 if width >= 256 else width,
            0 if height >= 256 else height,
            colors,
            0,
            planes,
            bit_count,
            len(payload),
            data_offset,
        )
        payloads += payload
        data_offset += len(payload)
    return header + directory + payloads


def parse(path) -> dict:
    """返回 {product_name, company, version, description, icon, icon_ext, arch}。

    用 mmap 而不是 read_bytes：真实安装包动辄几百 MB，整读会直接把内存打满。
    """
    result: dict = {}
    with open(path, "rb") as handle:
        size = os.fstat(handle.fileno()).st_size
        if size < 64:
            raise PEError("文件太小，不是 PE")
        with mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as mapped:
            pe = PE(mapped)
            try:
                result.update(version_info(pe))
            except PEError:
                pass
            try:
                icon = icon_bytes(pe)
                if icon:
                    result["icon"] = icon
                    result["icon_ext"] = "ico"
            except PEError:
                pass
            arch_map = {0x014C: "x86", 0x8664: "x64", 0xAA64: "arm64", 0x01C4: "armv7", 0x01C2: "armv7"}
            arch = arch_map.get(pe.machine)
            if arch:
                result["arch"] = arch
    result["platform"] = "windows"
    return result