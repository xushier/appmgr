"""APK 解析：AndroidManifest(AXML) + resources.arsc + lib/ 目录。

应用名和图标在 manifest 里只是资源引用（0x7f...），必须读 resources.arsc
才能还原成真实名称与图标文件；不读表的话只能拿包名末段当名字，而且
一遇到资源名混淆（res/-3.png）就再也找不到图标。

`.apk` 只读 zip 里的少数几个成员，几十上百 MB 也只是几十 KB 的 IO，
因此不受「大文件浅解析」限制。
"""

from __future__ import annotations

import struct
import zipfile
from pathlib import Path

from . import arsc
from .base import ParseResult, normalize_arch, normalize_platform

CHUNK_STRING_POOL = 0x0001
CHUNK_XML = 0x0003
CHUNK_RESOURCE_MAP = 0x0180
CHUNK_START_ELEMENT = 0x0102

TYPE_STRING = 0x03
TYPE_INT_DEC = 0x10
TYPE_INT_HEX = 0x11
TYPE_REFERENCE = 0x01

ANDROID_LABEL = 0x01010001
ANDROID_ICON = 0x01010002

MAX_XML = 8 * 1024 * 1024
MAX_ARSC = 48 * 1024 * 1024
MAX_ICON_BYTES = 4 * 1024 * 1024
IMAGE_EXT = (".png", ".webp", ".jpg", ".jpeg")

# 一条 APK 里这些都是壳/框架，不是产品名
_GENERIC_NAMES = {
    "app",
    "application",
    "main",
    "base",
    "release",
    "demo",
    "test",
    "debug",
    "sample",
}


class ApkError(ValueError):
    pass


class StringPool:
    """AXML 的字符串池（UTF-8 / UTF-16 两种）。"""

    def __init__(self, data: bytes, start: int) -> None:
        try:
            header_size, size = struct.unpack_from("<HI", data, start + 2)
            count, _, flags, strings_start = struct.unpack_from("<IIII", data, start + 8)
        except struct.error as exc:
            raise ApkError("AXML 字符串池不完整") from exc
        if header_size < 16 or size < header_size:
            raise ApkError("AXML 字符串池长度非法")
        self.data = data
        self.utf8 = bool(flags & 0x100)
        self.count = min(count, 500_000)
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
            if self.utf8:
                _, cursor = _u8len(self.data, cursor)
                length, cursor = _u8len(self.data, cursor)
                return self.data[cursor : cursor + length].decode("utf-8", "ignore")
            length = struct.unpack_from("<H", self.data, cursor)[0]
            cursor += 2
            if length & 0x8000:
                low = struct.unpack_from("<H", self.data, cursor)[0]
                length = ((length & 0x7FFF) << 16) | low
                cursor += 2
            return self.data[cursor : cursor + length * 2].decode("utf-16-le", "ignore")
        except (IndexError, struct.error, UnicodeDecodeError):
            return ""


def _u8len(data: bytes, cursor: int) -> tuple[int, int]:
    first = data[cursor]
    if first & 0x80:
        return ((first & 0x7F) << 8) | data[cursor + 1], cursor + 2
    return first, cursor + 1


def parse_manifest(data: bytes) -> dict:
    """解析 AXML，返回 manifest 属性 + application 的 label/icon 引用。"""
    if len(data) < 8 or struct.unpack_from("<H", data, 0)[0] != CHUNK_XML:
        raise ApkError("不是 AXML")
    result: dict = {}
    pool: StringPool | None = None
    resmap: list[int] = []
    offset = 8
    limit = len(data)
    guard = 0
    while offset + 8 <= limit and guard < 8192:
        guard += 1
        try:
            chunk_type, header_size, chunk_size = struct.unpack_from("<HHI", data, offset)
        except struct.error:
            break
        if chunk_size < 8 or offset + chunk_size > limit:
            break
        if chunk_type == CHUNK_STRING_POOL and pool is None:
            try:
                pool = StringPool(data, offset)
            except ApkError:
                return result
        elif chunk_type == CHUNK_RESOURCE_MAP:
            count = max(0, (chunk_size - header_size) // 4)
            try:
                resmap = list(struct.unpack_from(f"<{count}I", data, offset + header_size))
            except struct.error:
                resmap = []
        elif chunk_type == CHUNK_START_ELEMENT and pool is not None:
            info = _read_start_element(data, offset, header_size, pool, resmap)
            for key, value in info.items():
                result.setdefault(key, value)
        offset += chunk_size
    return result


def _read_start_element(
    data: bytes, start: int, header_size: int, pool: StringPool, resmap: list[int]
) -> dict:
    try:
        name_index = struct.unpack_from("<I", data, start + 20)[0]
        tag = pool.get(name_index)
        if tag not in {"manifest", "application"}:
            return {}
        attribute_start = struct.unpack_from("<H", data, start + 24)[0]
        attribute_size = struct.unpack_from("<H", data, start + 26)[0]
        attribute_count = struct.unpack_from("<H", data, start + 28)[0]
    except struct.error:
        return {}

    found: dict = {}
    cursor = start + 16 + attribute_start
    stride = attribute_size or 20
    for _ in range(min(attribute_count, 96)):
        if cursor + 20 > len(data):
            break
        name_index = struct.unpack_from("<I", data, cursor + 4)[0]
        raw_value = struct.unpack_from("<I", data, cursor + 8)[0]
        value_type = data[cursor + 15]
        value_data = struct.unpack_from("<I", data, cursor + 16)[0]
        attr = pool.get(name_index)
        # 属性名可能被混淆，所以用资源 ID 认属性：android:label / android:icon
        res_id = resmap[name_index] if 0 <= name_index < len(resmap) else 0
        cursor += stride
        if not attr and res_id == 0:
            continue

        text = ""
        if raw_value != 0xFFFFFFFF and raw_value < pool.count:
            text = pool.get(raw_value)
        if not text:
            if value_type == TYPE_STRING and value_data < pool.count:
                text = pool.get(value_data)
            elif value_type in (TYPE_INT_DEC, TYPE_INT_HEX):
                text = str(value_data)

        if tag == "manifest":
            if attr in {"package", "versionName", "versionCode"} and text:
                found.setdefault(attr, text.strip())
            continue

        # application
        if res_id == ANDROID_LABEL or attr == "label":
            if value_type == TYPE_REFERENCE:
                found.setdefault("label_ref", value_data)
                found.setdefault("label_attr_res", res_id)
            elif text:
                found.setdefault("label", text.strip())
        elif res_id == ANDROID_ICON or attr == "icon":
            if value_type == TYPE_REFERENCE:
                found.setdefault("icon_ref", value_data)
            elif text:
                found.setdefault("icon_path", text.strip())
    return found


# ---------------- 资源表解析 ----------------


def _resolve_label(table: arsc.ResTable | None, res_id: int | None) -> str | None:
    """优先中文名，其次默认配置（没有语言限定的那条）。"""
    if table is None or not res_id:
        return None
    best_zh = None
    best_default = None
    for value in table.lookup(res_id):
        text = (value.get("text") or "").strip()
        if not text:
            continue
        lang = value["config"]["lang"]
        if lang in ("zh",):
            best_zh = best_zh or text
        elif lang == "":
            best_default = best_default or text
    return best_zh or best_default


def _resolve_icon(
    archive: zipfile.ZipFile, names: set[str], table: arsc.ResTable | None, res_id: int | None
) -> tuple[bytes, str] | None:
    """按资源 ID 找图标文件；优先密度最高、体积最大的一张位图。"""
    if table is None or not res_id:
        return None
    candidates: list[tuple[int, str]] = []
    for value in table.lookup(res_id):
        path = (value.get("text") or "").strip()
        if not path or path.lower().endswith(".xml"):
            continue  # adaptive icon 的 xml 需要再解一层，跳过
        if not path.lower().endswith(IMAGE_EXT):
            continue
        if path not in names:
            continue
        candidates.append((value["config"]["density"], path))
    if not candidates:
        return None
    # 先按密度降序，再按实际文件体积兜底（有些包密度字段是 0）
    candidates.sort(key=lambda item: item[0], reverse=True)
    best: tuple[bytes, str] | None = None
    for _, path in candidates[:6]:
        try:
            info = archive.getinfo(path)
        except KeyError:
            continue
        if info.file_size <= 0 or info.file_size > MAX_ICON_BYTES:
            continue
        if best is None or info.file_size > len(best[0]):
            try:
                blob = archive.read(path)
            except (KeyError, zipfile.BadZipFile, OSError):
                continue
            best = (blob, path.rsplit(".", 1)[-1].lower())
    return best


def _guess_arch(names: list[str]) -> str | None:
    """lib/<abi>/ 目录直接告诉我们支持哪些 ABI。"""
    abis: set[str] = set()
    for name in names:
        lowered = name.lower()
        # 原生库有两种布局：lib/<abi>/...（根目录）与 <x>/lib/<abi>/...
        marker = "lib/" if lowered.startswith("lib/") else "/lib/"
        if marker in lowered:
            segment = lowered.split(marker, 1)[1].split("/", 1)[0]
            if segment:
                abis.add(segment)
    if not abis:
        return None
    if abis & {"arm64-v8a"}:
        return "arm64"
    if "armeabi-v7a" in abis:
        return "armv7"
    if "x86_64" in abis:
        return "x64"
    if "x86" in abis:
        return "x86"
    return None


def _bundle_manifest(archive: zipfile.ZipFile, names: list[str]) -> bytes | None:
    """`.apks` 是 bundle：manifest 在 base.apk 里，再解一层。"""
    for name in names:
        if name.lower().endswith(".apk") and ("base" in name.lower() or "manifest" in name.lower()):
            try:
                inner = archive.read(name)
            except (KeyError, zipfile.BadZipFile, OSError):
                continue
            try:
                with zipfile.ZipFile(_BytesReader(inner)) as nested:
                    if "AndroidManifest.xml" in nested.namelist():
                        return nested.read("AndroidManifest.xml")
            except (zipfile.BadZipFile, OSError):
                continue
    return None


class _BytesReader:
    """给 zipfile 用的最小文件对象。"""

    def __init__(self, data: bytes) -> None:
        self._data = data
        self._pos = 0

    def read(self, size: int = -1) -> bytes:
        if size < 0:
            chunk = self._data[self._pos :]
            self._pos = len(self._data)
            return chunk
        chunk = self._data[self._pos : self._pos + size]
        self._pos += len(chunk)
        return chunk

    def seek(self, offset: int, whence: int = 0) -> int:
        if whence == 0:
            self._pos = offset
        elif whence == 1:
            self._pos += offset
        else:
            self._pos = len(self._data) + offset
        return self._pos

    def tell(self) -> int:
        return self._pos


def parse(path: Path, ext: str = "apk") -> ParseResult | None:
    try:
        archive = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError):
        return None

    with archive:
        names = set(archive.namelist())
        manifest_blob = None
        if "AndroidManifest.xml" in names:
            try:
                manifest_blob = archive.read("AndroidManifest.xml")[:MAX_XML]
            except (KeyError, zipfile.BadZipFile, OSError):
                manifest_blob = None
        elif ext == "apks":
            manifest_blob = _bundle_manifest(archive, list(names))
        if not manifest_blob:
            return None

        try:
            meta = parse_manifest(manifest_blob)
        except ApkError:
            return None

        table = None
        if "resources.arsc" in names:
            try:
                info = archive.getinfo("resources.arsc")
                if 0 < info.file_size <= MAX_ARSC:
                    table = arsc.open_table(archive.read("resources.arsc"))
            except (KeyError, zipfile.BadZipFile, OSError, arsc.ArscError):
                table = None

        label = meta.get("label") or _resolve_label(table, meta.get("label_ref"))
        icon = _resolve_icon(archive, names, table, meta.get("icon_ref"))
        package = meta.get("package") or ""
        version = meta.get("versionName") or None
        arch = _guess_arch(list(names))

    # 名字：资源表 > manifest 字面量 > 文件名（文件名通常比包名末段更像产品名）
    product = label
    if not product or product.lower() in _GENERIC_NAMES or len(product) < 2:
        product = None

    if product:
        confidence = 0.92 if icon else 0.88
    else:
        confidence = 0.7 if (package or version) else 0.5

    result = ParseResult(
        product_name=product,
        version=version,
        platform="android",
        arch=arch,
        confidence=confidence,
        category_hint="official_installer",
        icon_bytes=icon[0] if icon else None,
        icon_ext=icon[1] if icon else "png",
        extra={
            "source": "apk",
            "package": package,
            "version_code": meta.get("versionCode"),
            "icon_from": "arsc" if (icon and meta.get("icon_ref")) else ("zip" if icon else None),
            "has_table": table is not None,
        },
        warnings=[],
    )
    if not product:
        result.warnings.append("资源表里没有应用名，应用名取自文件名")
    return result