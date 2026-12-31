"""飞牛 fpk 解析：tar(.gz) 里读 manifest 与 ICON。

manifest 是 key = value 的文本（等号两边可能有多余空格），字段包括
appname / version / display_name / maintainer / distributor / platform / desc。
"""

from __future__ import annotations

import gzip
import re
import tarfile
from pathlib import Path

from .base import ParseResult, normalize_arch

MAX_MANIFEST = 256 * 1024
MAX_ICON = 2 * 1024 * 1024
ICON_NAMES = ("icon_256.png", "icon.png", "icon_128.png", "icon.jpg")
# display_name / desc 常是 i18n 占位符，出现这些就说明没本地化
_PLACEHOLDER = re.compile(r"\$\{[^}]*\}")


class FpkError(ValueError):
    pass


def _open_tar(path: Path):
    with open(path, "rb") as handle:
        magic = handle.read(2)
    if magic == b"\x1f\x8b":
        return tarfile.open(path, mode="r:gz")
    return tarfile.open(path, mode="r:")


def _parse_manifest(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key, separator, value = stripped.partition("=")
        if not separator:
            continue
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            result.setdefault(key, value)
    return result


def _clean(value: str | None) -> str | None:
    if not value:
        return None
    if _PLACEHOLDER.search(value):
        return None
    text = value.strip()
    return text or None


def parse(path: Path, ext: str = "fpk") -> ParseResult | None:
    manifest: dict[str, str] = {}
    icon: bytes | None = None
    icon_ext = "png"
    entries = 0

    try:
        with _open_tar(path) as archive:
            for member in archive:
                entries += 1
                if entries > 5000:
                    break
                if not member.isfile():
                    continue
                name = member.name.lstrip("./")
                lowered = name.lower()
                if lowered == "manifest" and not manifest and member.size <= MAX_MANIFEST:
                    handle = archive.extractfile(member)
                    if handle is not None:
                        manifest = _parse_manifest(handle.read(MAX_MANIFEST).decode("utf-8", "ignore"))
                elif icon is None and lowered in ICON_NAMES and 0 < member.size <= MAX_ICON:
                    handle = archive.extractfile(member)
                    if handle is not None:
                        icon = handle.read(MAX_ICON)
                        icon_ext = lowered.rsplit(".", 1)[-1]
    except (tarfile.TarError, OSError, EOFError, gzip.BadGzipFile):
        return None

    if not manifest:
        return None

    appname = _clean(manifest.get("appname"))
    display = _clean(manifest.get("display_name"))
    # display_name 有时是占位符，appname 更像包标识；优先中文可读的那个
    name = display or appname
    version = _clean(manifest.get("version"))
    company = _clean(manifest.get("maintainer")) or _clean(manifest.get("distributor"))
    platform_field = (manifest.get("platform") or "").strip().lower()

    arch = None
    if platform_field in {"x86", "x86_64", "amd64"}:
        arch = "x64"
    elif platform_field in {"arm", "arm64", "aarch64"}:
        arch = "arm64"

    signals = sum(1 for value in (name, version, company, arch) if value)
    return ParseResult(
        product_name=name,
        version=version,
        company=company,
        description=_clean(manifest.get("desc")),
        platform="linux",
        arch=normalize_arch(arch),
        icon_bytes=icon,
        icon_ext=icon_ext,
        confidence=min(0.5 + 0.15 * signals, 0.95),
        category_hint="official_installer",
        extra={
            "source": "fpk",
            "appname": appname,
            "platform_field": platform_field or None,
            "entry_count": entries,
        },
    )