"""解析器注册表与子进程隔离（设计 §5.5）。"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from pathlib import Path

from ...config import get_settings
from .base import ParseResult
from . import archive, apk, container, dmg, exe, filename, fpk, msi

log = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS = {
    "exe", "msi", "zip", "7z", "rar", "tar", "gz", "xz", "iso", "dmg", "pkg",
    "apk", "apks", "deb", "rpm", "fpk",
}

# 扩展名不认识时，按文件头猜；bin/fpk 这种客户自定义后缀常能猜中
SNIFF_ENABLED = True

SHALLOW_SIZE_BYTES = 512 * 1024 * 1024
# 只有这些格式会真的“展开”内容，超大时降级；exe/msi 不在其中
# 只有「要遍历/解压整个容器」的格式才需要大小上限。
# apk/apks 只读 zip 里的 manifest 与图标，几 GB 也只是一次随机读，不受限。
SHALLOW_EXTENSIONS = {"zip", "7z", "rar", "tar", "gz", "iso", "dmg", "pkg"}

# 需要子进程隔离解析器的扩展名
ISOLATED: dict[str, str] = {
    "exe": "exe",
    "msi": "msi",
    "zip": "archive",
    "deb": "archive",
    "rpm": "archive",
    "tar": "archive",
    "gz": "archive",
    "xz": "archive",
    "fpk": "fpk",
    "7z": "archive",
    "iso": "archive",
    "dmg": "archive",
    "pkg": "archive",
    "rar": "archive",
    "apk": "apk",
    "apks": "apk",
}

PARSERS = {
    "exe": exe.parse,
    "archive": archive.parse,
    "apk": apk.parse,
    "msi": msi.parse,
    "dmg": archive.parse,
    "fpk": fpk.parse,
}


def supports(ext: str) -> bool:
    return ext.lower() in SUPPORTED_EXTENSIONS


def _subprocess_enabled() -> bool:
    return os.environ.get("APP_PARSER_SUBPROCESS", "1") not in {"0", "false", "False"}


def _parse_in_child(path: Path, ext: str, timeout: int) -> ParseResult | None:
    proc = subprocess.run(
        [sys.executable, "-m", "app.services.parsers.child", str(path), ext],
        capture_output=True,
        timeout=timeout,
        check=False,
        cwd=Path(__file__).resolve().parents[3],
    )
    if proc.returncode != 0:
        message = (proc.stderr or b"")[:500].decode("utf-8", "ignore")
        raise RuntimeError(f"解析子进程失败(exit={proc.returncode}): {message}")
    # 图标是 base64 内联回来的，1MB 图标 ≈ 1.4MB base64，上限给足
    if len(proc.stdout) > 6 * 1024 * 1024:
        raise RuntimeError("解析输出过大")
    payload = json.loads(proc.stdout.decode("utf-8"))
    if not payload.get("ok"):
        raise RuntimeError(payload.get("error") or "解析失败")
    if not payload.get("result"):
        # 解析器正常退出但没拿到元数据 → 交给文件名兜底，不当失败
        return None
    result = ParseResult.from_dict(payload["result"])
    result.extra.setdefault("isolated", True)
    return result


def _parse_in_process(path: Path, ext: str) -> ParseResult:
    """F 盘语义：文件名先打底，具体解析器的结果再覆盖（merge）。"""
    base = filename.parse_filename(path, ext)
    kind = ISOLATED.get(ext.lower())
    if kind and kind in PARSERS:
        try:
            result = PARSERS[kind](path, ext.lower())
            if result is not None:
                return _fill_from_filename(path, ext, base.merge(result))
        except Exception as exc:  # noqa: BLE001
            log.info("解析器 %s 不可用或失败，回退文件名: %s", kind, exc)
    return base


def parse(path: Path, ext: str | None = None, *, timeout: int | None = None) -> ParseResult:
    """解析入口：隔离执行 → 失败或未支持则回退文件名解析。绝不抛异常。"""
    settings = get_settings()
    extension = (ext or path.suffix.lstrip(".") or "").lower()

    # 扩展名不认识时按 magic 猜一次（.bin / 无后缀的安装包）。
    # 已经注册的扩展名不要被嗅探覆盖：.fpk 是 tar.gz，嗅探会把它改成 .gz，
    # 结果丢掉了 manifest 解析。
    if SNIFF_ENABLED and extension not in ISOLATED:
        sniffed = container.sniff(path)
        if sniffed and sniffed in ISOLATED:
            extension = sniffed

    timeout = timeout or settings.parse_timeout_seconds

    try:
        size = path.stat().st_size
    except OSError as exc:
        return ParseResult(confidence=0.0, extra={"source": "missing"}, warnings=[str(exc)])

    # 只有需要“展开内容”的归档才受大小限制；exe/msi 用 mmap 只读资源段，
    # 几百 MB 的安装包也能安全解析（542MB 的 eNSP 就是这种情况）。
    if size > SHALLOW_SIZE_BYTES and extension in SHALLOW_EXTENSIONS:
        result = filename.parse_filename(path, extension)
        result.extra["shallow"] = True
        result.warnings.append("文件过大，仅做浅解析")
        return result

    kind = ISOLATED.get(extension)
    if kind and _subprocess_enabled():
        try:
            return _fill_from_filename(path, extension, _parse_in_child(path, extension, timeout))
        except subprocess.TimeoutExpired:
            result = filename.parse_filename(path, extension)
            result.warnings.append("解析超时，回退文件名")
            result.extra["timeout"] = True
            return result
        except Exception as exc:  # noqa: BLE001
            log.info("隔离解析失败(%s)，回退: %s", extension, exc)
            result = filename.parse_filename(path, extension)
            result.warnings.append(f"隔离解析失败: {exc}")
            return result

    return _fill_from_filename(path, extension, _parse_in_process(path, extension))


def _fill_from_filename(path: Path, extension: str, result: ParseResult | None) -> ParseResult:
    """解析器没给出产品名时，用文件名补齐，而不是让界面上空着。

    归档/镜像的解析器常常只能拿到"卷标"或"顶层目录"，拿不到就返回 None；
    tar.gz、单文件 gz、非标准 ISO 都属于这种情况。
    """
    fallback = filename.parse_filename(path, extension)
    if result is None:
        return fallback
    if not result.platform:
        result.platform = fallback.platform
    if not result.arch:
        result.arch = fallback.arch
    if not result.category_hint:
        result.category_hint = fallback.category_hint
    if not result.version and fallback.version:
        result.version = fallback.version
    if result.product_name:
        if not result.version and fallback.version:
            result.version = fallback.version
        if not result.arch and fallback.arch:
            result.arch = fallback.arch
        return result

    if fallback.product_name:
        result.product_name = fallback.product_name
        result.extra["name_from_filename"] = True
        result.confidence = min(result.confidence, 0.55)
        result.warnings.append("没读到产品名，应用名取自文件名")
    if not result.version:
        result.version = fallback.version
    if not result.platform:
        result.platform = fallback.platform
    if not result.arch:
        result.arch = fallback.arch
    if not result.category_hint:
        result.category_hint = fallback.category_hint
    return result