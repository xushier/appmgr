"""resources.arsc 解析：把「资源 ID」还原成字符串或文件路径。

APK 里 `application android:label` / `android:icon` 存的是资源 ID 引用（如 0x7f0c0007），
真正的名称和图标路径都在 resources.arsc 里。不读这张表，就只能拿包名当应用名，
而且一遇到资源名混淆（res/-3.png）就彻底找不到图标。

这里只实现「按 ID 查值」这一条路径：全局字符串池 + package + type 块 + entry 偏移表。
够用且不碰资源 XML、不做 overlay 解析。
"""

from __future__ import annotations

import struct

RES_TABLE = 0x0002
RES_STRING_POOL = 0x0001
RES_TABLE_PACKAGE = 0x0200
RES_TABLE_TYPE = 0x0201
RES_TABLE_TYPE_SPEC = 0x0202

TYPE_NULL = 0x00
TYPE_REFERENCE = 0x01
TYPE_STRING = 0x03

FLAG_SPARSE = 0x01
FLAG_OFFSET16 = 0x02
ENTRY_FLAG_COMPLEX = 0x0001

MAX_XML_BYTES = 32 * 1024 * 1024


class ArscError(ValueError):
    pass


class StringPool:
    """资源表的字符串池：支持 UTF-8 / UTF-16 两种编码。"""

    def __init__(self, data: bytes, start: int) -> None:
        try:
            header_size, size = struct.unpack_from("<HI", data, start + 2)
            count, _, flags, strings_start = struct.unpack_from("<IIII", data, start + 8)
        except struct.error as exc:
            raise ArscError("字符串池头部不完整") from exc
        if header_size < 16 or size < header_size:
            raise ArscError("字符串池长度非法")
        self.data = data
        self.utf8 = bool(flags & 0x100)
        self.count = min(count, 1_000_000)
        self.offsets_start = start + header_size
        self.strings_start = start + strings_start
        self.end = min(start + size, len(data))

    def get(self, index: int) -> str:
        if index < 0 or index >= self.count:
            return ""
        try:
            offset = struct.unpack_from("<I", self.data, self.offsets_start + index * 4)[0]
        except struct.error:
            return ""
        cursor = self.strings_start + offset
        if cursor >= self.end:
            return ""
        try:
            return self._read(cursor)
        except (IndexError, struct.error, UnicodeDecodeError):
            return ""

    def _read(self, cursor: int) -> str:
        data = self.data
        if self.utf8:
            # UTF-8 池：字符数（1~2 字节）→ 字节数（1~2 字节）→ 数据
            _, cursor = _u8len(data, cursor)
            length, cursor = _u8len(data, cursor)
            return data[cursor : cursor + length].decode("utf-8", "ignore")
        length = struct.unpack_from("<H", data, cursor)[0]
        cursor += 2
        if length & 0x8000:
            low = struct.unpack_from("<H", data, cursor)[0]
            length = ((length & 0x7FFF) << 16) | low
            cursor += 2
        return data[cursor : cursor + length * 2].decode("utf-16-le", "ignore")


def _u8len(data: bytes, cursor: int) -> tuple[int, int]:
    first = data[cursor]
    if first & 0x80:
        return ((first & 0x7F) << 8) | data[cursor + 1], cursor + 2
    return first, cursor + 1


class ResTable:
    def __init__(self, data: bytes) -> None:
        if len(data) < 12:
            raise ArscError("arsc 太短")
        chunk_type, header_size, size = struct.unpack_from("<HHI", data, 0)
        if chunk_type != RES_TABLE:
            raise ArscError("不是资源表")
        self.data = data
        self.pool: StringPool | None = None
        self.packages: list[dict] = []
        end = min(size, len(data)) if size else len(data)
        offset = header_size or 12
        guard = 0
        while offset + 8 <= end and guard < 64:
            guard += 1
            ctype, chs, csize = struct.unpack_from("<HHI", data, offset)
            if csize < 8 or offset + csize > end:
                break
            if ctype == RES_STRING_POOL and self.pool is None:
                self.pool = StringPool(data, offset)
            elif ctype == RES_TABLE_PACKAGE:
                self.packages.append(self._parse_package(offset, chs, csize))
            offset += csize
        if self.pool is None:
            raise ArscError("缺少全局字符串池")

    # ---------- package ----------

    def _parse_package(self, start: int, header_size: int, size: int) -> dict:
        data = self.data
        try:
            package_id = data[start + 8]
            name = data[start + 12 : start + 12 + 256].decode("utf-16-le", "ignore").split("\x00")[0]
            type_strings, _, key_strings, _ = struct.unpack_from("<IIII", data, start + 268)
        except struct.error as exc:
            raise ArscError("package 头不完整") from exc
        types = StringPool(data, start + type_strings)
        keys = StringPool(data, start + key_strings)

        chunks: list[dict] = []
        offset = start + header_size
        end = start + size
        guard = 0
        while offset + 8 <= end and guard < 512:
            guard += 1
            ctype, chs, csize = struct.unpack_from("<HHI", data, offset)
            if csize < 8 or offset + csize > end:
                break
            if ctype == RES_TABLE_TYPE:
                chunks.append(
                    {
                        "start": offset,
                        "header_size": chs,
                        "size": csize,
                        "type_id": data[offset + 8],
                        "flags": data[offset + 9],
                        "entry_count": struct.unpack_from("<I", data, offset + 12)[0],
                        "entries_start": struct.unpack_from("<I", data, offset + 16)[0],
                        "config": self._config(offset, chs),
                    }
                )
            offset += csize
        return {
            "id": package_id,
            "name": name,
            "types": types,
            "keys": keys,
            "chunks": chunks,
        }

    def _config(self, start: int, header_size: int) -> dict:
        """只取用得到的几项：语言/地区/密度。"""
        data = self.data
        base = start + 20
        config_size = struct.unpack_from("<I", data, base)[0] if header_size >= 24 else 0
        lang = region = ""
        density = 0
        if config_size >= 8:
            raw_lang = data[base + 8 : base + 10]
            raw_region = data[base + 10 : base + 12]
            lang = _unpack_locale(raw_lang)
            region = _unpack_locale(raw_region)
        if config_size >= 16:
            try:
                density = struct.unpack_from("<H", data, base + 14)[0]
            except struct.error:
                density = 0
        return {"lang": lang, "region": region, "density": density, "size": config_size}

    # ---------- lookup ----------

    def lookup(self, res_id: int) -> list[dict]:
        """返回该资源 ID 的所有取值（不同配置各一条），按配置排序。"""
        if res_id <= 0:
            return []
        package_id = (res_id >> 24) & 0xFF
        type_id = (res_id >> 16) & 0xFF
        entry_index = res_id & 0xFFFF
        results: list[dict] = []
        for package in self.packages:
            if package["id"] != package_id:
                continue
            for chunk in package["chunks"]:
                if chunk["type_id"] != type_id:
                    continue
                entry = self._entry(chunk, entry_index)
                if entry is None:
                    continue
                results.append({**entry, "config": chunk["config"]})
        results.sort(key=lambda item: (item["config"]["lang"] != "", -item["config"]["density"]))
        return results

    def string(self, index: int) -> str:
        return self.pool.get(index) if self.pool else ""

    def _entry(self, chunk: dict, index: int) -> dict | None:
        data = self.data
        start = chunk["start"]
        header_size = chunk["header_size"]
        entries_start = start + chunk["entries_start"]
        count = chunk["entry_count"]
        if index < 0 or index >= count:
            return None

        flags = chunk["flags"]
        offset = None
        if flags & FLAG_SPARSE:
            # 稀疏表：每项 (u16 索引, u16 偏移/4)
            cursor = start + header_size
            for _ in range(count):
                if cursor + 4 > start + chunk["size"]:
                    return None
                sparse_index, sparse_offset = struct.unpack_from("<HH", data, cursor)
                cursor += 4
                if sparse_index == index:
                    offset = sparse_offset * 4
                    break
        elif flags & FLAG_OFFSET16:
            cursor = start + header_size + index * 2
            if cursor + 2 > start + chunk["size"]:
                return None
            raw = struct.unpack_from("<H", data, cursor)[0]
            offset = raw * 4 if raw != 0xFFFF else None
        else:
            cursor = start + header_size + index * 4
            if cursor + 4 > start + chunk["size"]:
                return None
            raw = struct.unpack_from("<I", data, cursor)[0]
            offset = None if raw == 0xFFFFFFFF else raw

        if offset is None:
            return None
        entry_start = entries_start + offset
        if entry_start + 8 > start + chunk["size"]:
            return None
        try:
            entry_size, entry_flags, key_index = struct.unpack_from("<HHI", data, entry_start)
        except struct.error:
            return None
        if entry_flags & ENTRY_FLAG_COMPLEX:
            return None  # 复杂类型（bag / 数组）对 label/icon 没意义

        value_start = entry_start + entry_size
        if value_start + 8 > start + chunk["size"]:
            return None
        try:
            _, _, value_type, value_data = struct.unpack_from("<HBBI", data, value_start)
        except struct.error:
            return None

        result = {
            "key": None,
            "type": value_type,
            "data": value_data,
            "text": None,
        }
        if value_type == TYPE_STRING:
            result["text"] = self.string(value_data)
        elif value_type == TYPE_REFERENCE:
            # 值本身又是个引用，再解一层（label 指向 @string 很常见）
            nested = self.lookup(value_data)
            for item in nested:
                if item["text"]:
                    result["text"] = item["text"]
                    break
        return result


def _unpack_locale(raw: bytes) -> str:
    if len(raw) < 2:
        return ""
    first, second = raw[0], raw[1]
    if first & 0x80:
        # 三字母编码（BCD 打包），用不到，直接放弃
        return ""
    if first == 0 and second == 0:
        return ""
    return bytes([first, second]).decode("ascii", "ignore")


def open_table(data: bytes) -> ResTable:
    if len(data) > MAX_XML_BYTES:
        raise ArscError("arsc 过大")
    return ResTable(data)