"""对一批真实安装包跑识别，输出诊断表。

每个文件都会打印：名字 / 公司 / 版本 / 平台 / 架构 / 类别 / 置信度 / 图标 / 来源 / 提示。
一眼就能看出哪些文件识别失败、失败在哪一步。

用法：
    python scripts/diagnose.py 测试文件
    python scripts/diagnose.py 测试文件 --limit 20 --only exe,msi
"""

from __future__ import annotations

import argparse
import os
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ.setdefault("APP_SECRET_KEY", "diagnose-only")
os.environ.setdefault("APP_DATA_DIR", str(Path(".diag/data").resolve()))
os.environ.setdefault("APP_MOUNT_ROOT", str(Path(".diag/mount").resolve()))
# 诊断直接在当前进程里解析，省掉每个文件启子进程的开销
os.environ["APP_PARSER_SUBPROCESS"] = "0"

from app.config import get_settings  # noqa: E402

get_settings()

from app.services import parsers  # noqa: E402
from app.services.parsers import filename  # noqa: E402

SUPPORTED = parsers.SUPPORTED_EXTENSIONS


def human_size(value: int) -> str:
    units = ["B", "KB", "MB", "GB"]
    size = float(value)
    for unit in units:
        if size < 1024 or unit == units[-1]:
            return f"{size:.0f}{unit}"
        size /= 1024
    return f"{size:.0f}GB"


def ext_of(path: Path) -> str:
    return path.suffix.lstrip(".").lower()


def run(paths: list[Path]) -> int:
    rows: list[dict] = []
    for path in paths:
        started = time.perf_counter()
        ext = ext_of(path)
        row = {
            "file": path.name,
            "ext": ext,
            "size": path.stat().st_size,
            "ok": False,
            "error": "",
            "name": "",
            "company": "",
            "version": "",
            "platform": "",
            "arch": "",
            "category": "",
            "confidence": 0.0,
            "icon": 0,
            "source": "",
            "warnings": "",
            "ms": 0,
        }
        if ext not in SUPPORTED:
            row["error"] = "扩展名不支持"
            row["ms"] = int((time.perf_counter() - started) * 1000)
            rows.append(row)
            continue
        try:
            result = parsers.parse(path, ext)
            row.update(
                {
                    "ok": True,
                    "name": result.product_name or "",
                    "company": result.company or "",
                    "version": result.version or "",
                    "platform": result.platform or "",
                    "arch": result.arch or "",
                    "category": result.category_hint or "",
                    "confidence": result.confidence,
                    "icon": len(result.icon_bytes or b""),
                    "source": str(result.extra.get("source") or ""),
                    "warnings": "；".join(w[:60] for w in result.warnings[:2]),
                }
            )
        except Exception as exc:  # noqa: BLE001
            row["error"] = f"{type(exc).__name__}: {exc}"[:120]
            row["trace"] = traceback.format_exc()
        row["ms"] = int((time.perf_counter() - started) * 1000)
        rows.append(row)

    print(f"\n{'文件':<50}{'MB':>7}  {'名字':<32}{'公司':<24}{'版本':<16}平台/架构    类别           置信 图标 来源")
    print("-" * 190)
    for row in rows:
        if not row["ok"]:
            print(f"{row['file'][:48]:<50}{human_size(row['size']):>7}  ✗ {row['error']}")
            continue
        print(
            f"{row['file'][:48]:<50}"
            f"{human_size(row['size']):>7}  "
            f"{(row['name'] or '—')[:30]:<32}"
            f"{(row['company'] or '—')[:22]:<24}"
            f"{(row['version'] or '—')[:14]:<16}"
            f"{(row['platform'] or '—')[:9]:<10}"
            f"{(row['arch'] or '—'):<8}"
            f"{(row['category'] or '—'):<15}"
            f"{row['confidence']:.2f} "
            f"{'有' if row['icon'] else '—':<3}"
            f"{row['source']}"
        )
        if row["warnings"]:
            print(f"{'':<50}{'':>7}  ⚠ {row['warnings']}")

    ok = [row for row in rows if row["ok"]]
    named = [row for row in ok if row["name"]]
    versioned = [row for row in ok if row["version"]]
    iconed = [row for row in ok if row["icon"]]
    failed = [row for row in rows if not row["ok"]]

    print("\n统计：")
    print(f"  总数 {len(rows)}｜支持格式 {len(ok)}｜失败 {len(failed)}")
    print(f"  读到名字 {len(named)}｜读到版本 {len(versioned)}｜读到图标 {len(iconed)}")
    if failed:
        print(f"  失败文件：{[row['file'] for row in failed][:12]}")
    by_source: dict[str, int] = {}
    for row in ok:
        by_source[row["source"] or "?"] = by_source.get(row["source"] or "?", 0) + 1
    print(f"  解析来源分布：{by_source}")
    print(f"  总耗时：{sum(row['ms'] for row in rows)} ms")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("directory")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--only", default="", help="只测这些扩展名，逗号分隔")
    args = parser.parse_args()

    root = Path(args.directory)
    if not root.exists():
        print(f"目录不存在: {root}")
        return 1
    files = sorted((item for item in root.rglob("*") if item.is_file()), key=lambda item: item.name.lower())
    if args.only:
        wanted = {item.strip().lower() for item in args.only.split(",") if item.strip()}
        files = [item for item in files if ext_of(item) in wanted]
    if args.limit:
        files = files[: args.limit]
    print(f"待测 {len(files)} 个文件（目录：{root}）")
    return run(files)


if __name__ == "__main__":
    sys.exit(main())