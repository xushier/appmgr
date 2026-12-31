"""解析子进程入口：受资源限制、只输出结构化结果。

用法：python -m app.services.parsers.child <path> <ext>
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def _limit_resources() -> None:
    try:
        import resource  # POSIX only
    except Exception:  # noqa: BLE001 - Windows 无此模块
        return
    from ...config import get_settings

    settings = get_settings()
    memory = settings.parse_max_memory_mb * 1024 * 1024
    try:
        resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
        resource.setrlimit(resource.RLIMIT_CPU, (settings.parse_timeout_seconds, settings.parse_timeout_seconds))
        resource.setrlimit(resource.RLIMIT_FSIZE, (8 * 1024 * 1024, 8 * 1024 * 1024))
    except (ValueError, OSError):
        pass


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(json.dumps({"ok": False, "error": "usage: child <path> <ext>"}))
        return 2
    path = Path(argv[1])
    ext = argv[2].lower()
    _limit_resources()

    from . import registry

    kind = registry.ISOLATED.get(ext)
    parser = registry.PARSERS.get(kind or "")
    if parser is None:
        print(json.dumps({"ok": False, "error": f"不支持的扩展名: {ext}"}))
        return 2
    try:
        result = parser(path, ext)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}))
        return 3
    if result is None:
        # 「解析器没拿到元数据」是正常结论（例如 MSI 的 Property 被私有编码），
        # 不是崩溃：返回 ok + null，让上层安静回退到文件名，别当成失败。
        print(json.dumps({"ok": True, "result": None}, ensure_ascii=False))
        return 0
    data = result.to_dict()
    data["extra"] = {k: v for k, v in (data.get("extra") or {}).items() if k != "raw" or len(str(v)) < 4000}
    print(json.dumps({"ok": True, "result": data}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))