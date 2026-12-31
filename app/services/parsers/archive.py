"""归档/容器解析。

主路径完全采用 F 盘项目的做法：所有容器统一交给 7z 列目录 / 抽取成员，
再按容器类型取元数据——
- `.zip`：`appinfo.ini`（PortableApps）、最大的 `.exe`；
- `.iso`：ISO9660 主卷描述符的卷标与系统标识；
- `.dmg`：`*.app/Contents/Info.plist` + `CFBundleIconFile` 指向的 `.icns`；
- `.tar/.gz/.7z/.rar/.pkg`：列目录后按顶层名字推断。

7z 不可用时（例如本地没装），退回内置的原生实现：zipfile、UDIF 原生解析、
ISO 卷标、deb/tar 解析，保证功能不缺失。
"""

from __future__ import annotations

import configparser
import plistlib
import re
import shutil
import struct
import subprocess
import tarfile
import tempfile
import zipfile
from pathlib import Path

from ...config import get_settings
from .base import ParseResult
from .filename import (
    clean_product_name,
    detect_arch,
    detect_platform,
    extract_version,
    normalize_version,
)

SECTOR = 512
GENERIC_ISO_LABELS = {"", "cdrom", "cd-rom", "iso", "iso9660", "udf", "dvd"}

# 归档顶层出现这些名字时，说明它只是容器条目，不是产品名
GENERIC_TOP_NAMES = {
    "license", "licence", "licenses", "readme", "changelog", "control", "control.tar",
    "data", "data.tar", "debian", "usr", "opt", "etc", "bin", "lib", "system", "install",
    "uninstall", "setup", "app", "resources", "files", "src", "source", "docs", "doc",
}

# 纯粹是安装/卸载器或后台组件的 .app 名，不能当作产品名
_COMPONENT_NAME = re.compile(
    r"(?i)^(?:uninstall(?:er)?|install(?:er)?|setup|set up|updater|update|"
    r"helper|agent|service|daemon|launcher|installer?|卸载|安装|��助)$"
)
MAX_EMBEDDED_EXE = 300 * 1024 * 1024
MAX_STREAM_ENTRY = 8 * 1024 * 1024
MAX_LISTING_BYTES = 8 * 1024 * 1024

ARCHIVE_EXTS = {"zip", "7z", "rar", "tar", "gz", "xz", "tgz", "bz2", "iso", "img", "dmg", "pkg", "deb", "rpm"}


def binary() -> str | None:
    """7z 可执行文件：优先环境变量（与 F 盘同名的 APP_SEVEN_ZIP_BIN）。"""
    configured = get_settings().seven_zip_bin
    candidates = [configured] if configured else []
    candidates += ["7zz", "7z", "7za"]
    for name in candidates:
        if not name:
            continue
        found = shutil.which(name) or (name if Path(name).exists() else None)
        if found:
            return found
    return None


def available() -> bool:
    return binary() is not None


# ---------------------------------------------------------------- 7z 基础操作


def _run_7z_list(path: Path, timeout: int = 45) -> list[str]:
    exe = binary()
    if exe is None:
        return []
    try:
        completed = subprocess.run(
            [exe, "l", "-slt", "--", str(path)],
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if completed.returncode != 0:
        return []
    entries: list[str] = []
    for line in completed.stdout.decode("utf-8", "ignore").splitlines():
        if line.startswith("Path = "):
            value = line[len("Path = ") :].strip().replace("\\", "/")
            if value and Path(value) != path:
                entries.append(value)
    return entries


def _extract_7z_entry(path: Path, entry: str, destination: Path, timeout: int = 90) -> bool:
    exe = binary()
    if exe is None:
        return False
    target = destination / Path(entry).name
    try:
        completed = subprocess.run(
            [exe, "e", "-y", f"-o{destination}", str(path), entry],
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return completed.returncode == 0 and target.exists()


def _read_iso_meta(path: Path) -> tuple[str | None, str | None]:
    """ISO9660 主卷描述符里的卷标与系统标识。"""
    try:
        with path.open("rb") as handle:
            for index in range(32):
                handle.seek((16 + index) * 2048)
                descriptor = handle.read(2048)
                if len(descriptor) < 88 or descriptor[1:6] != b"CD001":
                    break
                if descriptor[0] != 1:
                    continue
                label = descriptor[40:72].decode("ascii", errors="ignore").strip()
                system = descriptor[8:40].decode("ascii", errors="ignore").strip()
                return label or None, system or None
    except OSError:
        pass
    return None, None


# ---------------------------------------------------------------- dmg


def _pick_bundle(entries: list[str], stem: str) -> str | None:
    """从 `*.app/Contents/Info.plist` 里挑真正被安装的那个应用包。

    F 盘取「路径最短」，会挑到 Uninstall.app / 兄弟产品（scrt-sfx 里的 SecureFX）。
    这里按命名打分：前缀命中 > 包含命中 > 缩写命中（scrt→SecureCRT），
    都排不上时才用最短路径。
    """
    candidates: list[tuple[int, str, str]] = []
    for entry in entries:
        lowered = entry.lower()
        if not lowered.endswith(".app/contents/info.plist"):
            continue
        bundle = entry.split("/Contents/")[0]
        name = bundle.split("/")[-1]
        if name.lower().endswith(".app"):
            name = name[:-4]
        candidates.append((bundle.count("/"), name, entry))
    if not candidates:
        return None
    shallowest = min(depth for depth, _, _ in candidates)
    top = [item for item in candidates if item[0] == shallowest]

    def norm(text: str) -> str:
        return "".join(ch for ch in text.lower() if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")

    target = norm(stem)
    tokens = [token for token in stem.lower().replace("_", "-").split("-") if len(token) >= 3]

    def abbrev(token: str, name: str) -> bool:
        if len(token) < 3:
            return False
        index = 0
        for char in name:
            if index < len(token) and char == token[index]:
                index += 1
        return index == len(token)

    scored: list[tuple[int, int, str]] = []
    for depth, name, entry in top:
        normalized = norm(name)
        score = 0
        if target and normalized and (target.startswith(normalized) or normalized.startswith(target)):
            score = 3
        elif target and normalized and (normalized in target or target in normalized):
            score = 2
        elif any(abbrev(token[:6], normalized) for token in tokens):
            score = 2
        # 只惩罚「本身就是组件」的名字：Uninstall.app / Setup.app / Updater.app。
        # 不能因为含 install 就扣分，"FSInstaller" 是正经产品包名。
        if _COMPONENT_NAME.match(name):
            score -= 1
        scored.append((-score, len(entry), entry))
    scored.sort()
    return scored[0][2]


def _norm(text: str) -> str:
    return "".join(ch for ch in text.lower() if ch.isalnum() or "一" <= ch <= "鿿")


def _useful_product_name(name: str, path: Path, entries: list[str]) -> bool:
    """plist 里的名字是否值得当产品名。

    反例：ntfsformac 里只有 FSInstaller.app / Uninstall.app，
    这两个都不是产品名，硬用还不如用文件名。
    判据：名字要和文件名或镜像顶层目录有关系（包含 / 被包含 / 缩写命中）。
    """
    if _COMPONENT_NAME.match(name.strip()):
        return False
    normalized = _norm(name)
    if not normalized:
        return False
    stem_norm = _norm(path.stem)
    if normalized in stem_norm or stem_norm in normalized:
        return True
    tokens = [token for token in path.stem.lower().replace("_", "-").split("-") if len(token) >= 3]
    for token in tokens:
        index = 0
        for char in normalized:
            if index < len(token) and char == token[index]:
                index += 1
        if index == len(token):
            return True
    tops = {_norm(item.split("/")[0]) for item in entries if item}
    return any(normalized in top or top in normalized for top in tops if top)


def _read_dmg_via_7z(path: Path, names: list[str], result: ParseResult) -> None:
    entry = _pick_bundle(names, path.stem)
    if entry is None:
        return
    app_entry = entry.split("/Contents/")[0]
    with tempfile.TemporaryDirectory(prefix="appm-dmg-") as tmp:
        temp = Path(tmp)
        if not _extract_7z_entry(path, entry, temp):
            return
        try:
            info = plistlib.loads((temp / Path(entry).name).read_bytes())
        except Exception:  # noqa: BLE001
            info = _plist_lax((temp / Path(entry).name).read_bytes())
        if not isinstance(info, dict):
            return
        name = info.get("CFBundleDisplayName") or info.get("CFBundleName")
        if isinstance(name, dict):
            name = next((value for value in name.values() if value), None)
        if name and _useful_product_name(str(name), path, names):
            result.product_name = str(name).strip()
        elif name:
            result.warnings.append(f"镜像里的应用包不像产品名（{name}），产品名取自文件名")
        version = info.get("CFBundleShortVersionString") or info.get("CFBundleVersion")
        if version:
            result.version = str(version).strip()
        result.confidence = 0.88 if result.product_name else 0.7
        result.extra["app_bundle"] = app_entry

        icon_name = info.get("CFBundleIconFile") or info.get("CFBundleIconName") or ""
        prefix = f"{app_entry}/Contents/Resources/"
        icons = [item for item in names if item.startswith(prefix) and item.lower().endswith(".icns")]
        chosen = None
        if icon_name:
            base = Path(str(icon_name)).name
            if not base.lower().endswith(".icns"):
                base = f"{base}.icns"
            chosen = next((item for item in icons if Path(item).name.lower() == base.lower()), None)
        if chosen is None and icons:
            chosen = next((item for item in icons if "appicon" in item.lower()), icons[0])
        if chosen and _extract_7z_entry(path, chosen, temp):
            result.icon_bytes = (temp / Path(chosen).name).read_bytes()
            result.icon_ext = "icns"


def _plist_lax(blob: bytes) -> dict | None:
    """有些 plist 含非法 XML 字符，plistlib 会拒绝；退一步用正则取字符串字段。"""
    text = blob.decode("utf-8", "ignore")
    pairs = re.findall(r"<key>([^<]+)</key>\s*<string>([^<]*)</string>", text)
    if not pairs:
        return None
    return {key.strip(): value.strip() for key, value in pairs}


# ---------------------------------------------------------------- 内嵌 exe


def _pick_exe_entry(names: list[str]) -> str | None:
    exes = [
        name.replace("\\", "/")
        for name in names
        if name.lower().endswith(".exe") and not name.endswith("/")
    ]
    if not exes:
        return None
    filtered = [
        name
        for name in exes
        if not any(
            token in name.lower()
            for token in ("ffmpeg", "aria2", "createdump", "unins", "uninstall", "vc_redist")
        )
    ]
    candidates = filtered or exes
    return min(candidates, key=lambda name: (name.count("/"), len(name)))


def _read_embedded_exe(path: Path, ext: str, names: list[str], result: ParseResult) -> None:
    if ext not in {"zip", "7z"}:
        return
    entry = _pick_exe_entry(names)
    if entry is None:
        return
    with tempfile.TemporaryDirectory(prefix="appm-exe-") as tmp:
        temp = Path(tmp)
        target = temp / Path(entry).name
        if ext == "zip":
            try:
                with zipfile.ZipFile(path) as archive:
                    info = archive.getinfo(entry)
                    if info.file_size > MAX_EMBEDDED_EXE:
                        return
                    with archive.open(info) as source, target.open("wb") as output:
                        shutil.copyfileobj(source, output, 1024 * 1024)
            except (KeyError, RuntimeError, zipfile.BadZipFile, OSError):
                return
        elif not _extract_7z_entry(path, entry, temp):
            return
        if not target.exists():
            return
        from . import exe as exe_parser

        parsed = exe_parser.parse(target)
        if parsed is None:
            return
        result.extra["embedded_exe"] = entry
        if parsed.icon_bytes and not result.icon_bytes:
            result.icon_bytes = parsed.icon_bytes
            result.icon_ext = parsed.icon_ext
        if parsed.product_name and not result.extra.get("portable_apps"):
            result.product_name = parsed.product_name
        result.version = parsed.version or result.version
        result.company = parsed.company or result.company
        result.description = parsed.description or result.description
        result.platform = parsed.platform or result.platform
        result.arch = parsed.arch or result.arch
        result.confidence = max(result.confidence, 0.85)


def _read_appinfo(raw: str, result: ParseResult) -> None:
    parser = configparser.ConfigParser()
    try:
        parser.read_string(raw)
    except configparser.Error:
        return
    details = parser["Details"] if parser.has_section("Details") else None
    version = parser["Version"] if parser.has_section("Version") else None
    if details:
        result.product_name = details.get("Name") or details.get("NameShort")
        result.description = details.get("Description")
    if version:
        result.version = version.get("PackageVersion") or version.get("DisplayVersion")
    result.confidence = 0.82
    result.extra["portable_apps"] = True


# ---------------------------------------------------------------- 原生兜底


def _native_zip(path: Path, names: list[str], result: ParseResult) -> None:
    try:
        with zipfile.ZipFile(path) as archive:
            info_name = next((name for name in names if name.lower().endswith("appinfo.ini")), None)
            if info_name:
                _read_appinfo(archive.read(info_name).decode("utf-8", "ignore"), result)
    except (zipfile.BadZipFile, OSError):
        return


def _native_dmg(path: Path, result: ParseResult) -> bool:
    from . import dmg as native_dmg

    try:
        volume, app_names, icon = native_dmg.parse_full(path)
    except Exception:  # noqa: BLE001
        return native_dmg.looks_encrypted(path)
    picked = native_dmg.choose_app(app_names, path.stem)
    if picked and native_dmg._plausible(picked, path.stem):
        result.product_name = picked
        result.confidence = 0.65
    if icon:
        result.icon_bytes = icon
        result.icon_ext = "png"
        result.confidence = max(result.confidence, 0.65 if result.product_name else 0.5)
    result.extra["dmg_native"] = True
    if volume:
        result.extra["volume_name"] = volume
    return False


# ---------------------------------------------------------------- 主入口


def parse(path: Path, ext: str) -> ParseResult | None:
    ext = (ext or path.suffix.lstrip(".") or "").lower()
    result = ParseResult(extra={"parser": "archive", "archive": ext})
    names: list[str] = []

    if ext in {"zip", "apk", "apks"}:
        try:
            with zipfile.ZipFile(path) as archive:
                names = archive.namelist()
        except (zipfile.BadZipFile, OSError):
            names = _run_7z_list(path) if ext == "zip" else []
            if not names:
                return _salvage_zip(path, result)
        else:
            _native_zip(path, names, result)
    elif ext in {"tar", "gz", "tgz", "xz", "bz2"}:
        try:
            with tarfile.open(path) as archive:
                names = archive.getnames()
        except (tarfile.TarError, OSError):
            names = []
        names = names or _run_7z_list(path)
        if not names:
            return result if (result.product_name or result.platform) else None
    elif ext in {"7z", "rar", "iso", "img", "dmg", "pkg", "deb", "rpm"}:
        if ext in {"deb", "rpm"}:
            from . import container as _container

            info = _container.deb_info(path)
            if info:
                result.product_name = info.get("package") or None
                result.version = info.get("version") or None
                result.description = info.get("description") or None
                result.platform = "linux"
                result.confidence = 0.88
                result.extra["deb"] = info
                result.category_hint = result.category_hint or "official_installer"
                return result
        if ext in {"iso", "img"}:
            label, system = _read_iso_meta(path)
            if label:
                result.extra["iso_label"] = label
                if label.strip().lower() not in GENERIC_ISO_LABELS:
                    result.product_name = label.strip()
            if system:
                result.extra["iso_system"] = system
                lowered = system.lower()
                if "linux" in lowered:
                    result.platform = "linux"
                elif "win" in lowered:
                    result.platform = "windows"
        names = _run_7z_list(path)
        if not names and ext not in {"7z", "rar"}:
            if ext == "dmg":
                encrypted = _native_dmg(path, result)
                if encrypted:
                    result.warnings.append("镜像已加密，无法读取应用名与图标")
                    result.extra["encrypted"] = True
                if result.product_name or result.icon_bytes or result.platform:
                    result.platform = "macos"
                    return result
            return result if (result.product_name or result.platform) else None
    else:
        return None

    if names:
        top_level = sorted({name.split("/")[0] for name in names if name.strip()})
        result.extra["entries"] = len(names)
        result.extra["top_level"] = top_level[:20]
        result.confidence = 0.55 if not result.product_name else 0.8

        if ext == "dmg":
            _read_dmg_via_7z(path, names, result)
            if not result.product_name:
                apps = [name for name in top_level if name.lower().endswith(".app")]
                if apps:
                    result.product_name = Path(apps[0]).stem
                    result.confidence = max(result.confidence, 0.7)

        if not result.icon_bytes:
            _read_embedded_exe(path, ext, names, result)

        if any(
            re.search(
                r"(?i)(?:^|[/_.\-\s])(?:crack|cracked|patch|keygen|activator)(?:[/_.\-\s]|$)",
                name,
            )
            for name in names
            if name.count("/") <= 2
        ):
            result.category_hint = result.category_hint or "cracked"

        if not result.product_name:
            for candidate in top_level:
                stem_candidate = Path(candidate).stem
                lowered = candidate.lower()
                # ".localized" 是本地化资源目录（ParagonFS.localized），不是产品名
                if lowered.endswith(".localized") or lowered.endswith(".app"):
                    continue
                if stem_candidate.lower().strip() in GENERIC_TOP_NAMES:
                    continue
                if len(stem_candidate.strip()) < 2:
                    continue
                result.product_name = clean_product_name(stem_candidate) or None
                if result.product_name:
                    break

    if ext == "dmg" and not result.icon_bytes:
        # 7z 能列目录但抽不出图标时，用原生解析补图标
        _native_dmg(path, result)

    if result.product_name:
        result.confidence = max(result.confidence, 0.66)
    if ext == "dmg":
        result.platform = "macos"
    if ext in {"apk", "apks"}:
        result.platform = "android"
    if not result.arch:
        result.arch = detect_arch(path.name)
    if result.version:
        result.version = normalize_version(result.version)
    return result


def _salvage_zip(path: Path, result: ParseResult) -> ParseResult | None:
    """没有中央目录（下载不完整）时扫本地文件头，尽量给出平台/架构。"""
    entries = _salvage_zip_entries(path)
    if not entries:
        return None
    names = [name for name, *_ in entries]
    lowered = [name.lower() for name in names]
    if any(name.endswith((".exe", ".dll", ".msi")) for name in lowered):
        result.platform = "windows"
    result.arch = detect_arch(" ".join(names[:200]))
    result.extra.update(
        {
            "truncated": True,
            "entry_count": len(entries),
            "sample": [name for name in names if name][:8],
        }
    )
    result.confidence = 0.4
    result.warnings.append("压缩包不完整（缺少中央目录），仅按目录名推断")
    return result


def _salvage_zip_entries(path: Path) -> list[tuple[str, int, int, int]]:
    data = path.read_bytes()
    out: list[tuple[str, int, int, int]] = []
    position = 0
    limit = min(len(data), 64 * 1024 * 1024)
    while len(out) < 4000:
        index = data.find(b"PK\x03\x04", position)
        if index < 0 or index + 30 > limit:
            break
        try:
            (method, _t, _d, _crc, csize, _usize, name_len, extra_len) = struct.unpack_from(
                "<HHHIIIHH", data, index + 8
            )
        except struct.error:
            break
        end = index + 30 + name_len + extra_len
        if end > len(data):
            break
        raw_name = data[index + 30 : index + 30 + name_len]
        try:
            name = raw_name.decode("utf-8")
        except UnicodeDecodeError:
            name = raw_name.decode("gbk", "ignore")
        if name:
            out.append((name.replace("\\", "/"), end, csize, method))
        position = max(end, index + 30)
    return out


def extract_text(path: Path, entry: str, limit: int = MAX_STREAM_ENTRY) -> str | None:
    """读归档里的小文本文件（readme/appinfo），供其它解析器复用。"""
    exe = binary()
    if exe is not None:
        try:
            completed = subprocess.run(
                [exe, "x", "-so", "--", str(path), entry],
                capture_output=True,
                timeout=60,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if completed.returncode == 0 and completed.stdout:
            return completed.stdout[:limit].decode("utf-8", "ignore")
        return None
    if path.suffix.lower() == ".zip":
        try:
            with zipfile.ZipFile(path) as archive:
                return archive.read(entry)[:limit].decode("utf-8", "ignore")
        except (KeyError, zipfile.BadZipFile, OSError):
            return None
    return None


def _unused_guards() -> None:
    # 保持与旧调用点的兼容：老代码引用了这些名字
    _ = (SECTOR, MAX_LISTING_BYTES, detect_platform, extract_version)