"""旧版默认受管目录名的一次性迁移。

v0.2.0 及以前的默认目录叫 `inbox` / `Z`；之后统一成与界面一致的
`待整理` / `软件库`。升级后第一次启动时：把旧目录改名，并同步改写数据库里
以旧目录名为前缀的相对路径（files.path / apps.target_dir / operations /
命名模板），否则历史记录会全部变成「文件缺失」。

只在「用户没有用环境变量显式指定目录名」且「旧目录存在、新目录不存在」时执行，
可重复执行（第二次开始就是空操作）。
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Operation, Setting
from . import storage

log = logging.getLogger(__name__)

LEGACY_INBOX = "inbox"
LEGACY_LIBRARY = "Z"

# 现在的默认名 → 它从哪个旧名字迁过来
LEGACY_PAIRS: dict[str, tuple[str, str]] = {
    # 新默认名: (旧名, 环境变量)
    "待整理": (LEGACY_INBOX, "APP_INBOX_DIR"),
    "软件库": (LEGACY_LIBRARY, "APP_LIBRARY_DIR"),
}


def _env_pinned(env_name: str) -> bool:
    """用户显式用环境变量指定了目录名 → 不去动它。"""
    return bool((os.environ.get(env_name) or "").strip())


def _rewrite_rel(value: str, old: str, new: str) -> str | None:
    if value == old:
        return new
    if value.startswith(old + "/"):
        return new + value[len(old) :]
    return None


def _rewrite_column(session: Session, table: str, column: str, old: str, new: str) -> int:
    result = session.execute(
        text(
            f"UPDATE {table} SET {column} = :new || substr({column}, :cut) "
            f"WHERE {column} = :old OR {column} LIKE :like"
        ),
        {"new": new, "cut": len(old) + 1, "old": old, "like": old + "/%"},
    )
    return int(result.rowcount or 0)


def _rewrite_operations(session: Session, old: str, new: str) -> int:
    changed_rows = 0
    rows = session.execute(
        select(Operation).where((Operation.before.is_not(None)) | (Operation.after.is_not(None)))
    ).scalars()
    for op in rows:
        changed = False
        for attr in ("before", "after"):
            payload = getattr(op, attr)
            if not isinstance(payload, dict):
                continue
            updated = dict(payload)
            for key, value in payload.items():
                if isinstance(value, str):
                    replaced = _rewrite_rel(value, old, new)
                    if replaced is not None:
                        updated[key] = replaced
                        changed = True
            if updated != payload:
                setattr(op, attr, updated)
        if changed:
            changed_rows += 1
    return changed_rows


def _rewrite_naming_templates(session: Session, old: str, new: str) -> int:
    """命名模板里写了旧前缀（例如 app_root_template = "Z/{app_group?}/{app}"）的也改掉。"""
    row = session.get(Setting, "naming")
    if row is None or not isinstance(row.value, dict):
        return 0
    value: dict[str, Any] = json.loads(json.dumps(row.value))  # 深拷贝，便于比较

    def walk(node: Any) -> tuple[Any, bool]:
        if isinstance(node, str):
            replaced = _rewrite_rel(node, old, new)
            return (replaced, True) if replaced is not None else (node, False)
        if isinstance(node, dict):
            changed = False
            out = {}
            for k, v in node.items():
                nv, c = walk(v)
                out[k] = nv
                changed = changed or c
            return out, changed
        if isinstance(node, list):
            changed = False
            out = []
            for v in node:
                nv, c = walk(v)
                out.append(nv)
                changed = changed or c
            return out, changed
        return node, False

    updated, changed = walk(value)
    if changed:
        row.value = updated
        return 1
    return 0


def _rewrite_db(session: Session, old: str, new: str) -> dict[str, int]:
    stats = {
        "files": _rewrite_column(session, "files", "path", old, new),
        "apps": _rewrite_column(session, "apps", "target_dir", old, new),
        "operations": _rewrite_operations(session, old, new),
        "settings": _rewrite_naming_templates(session, old, new),
    }
    return stats


def rename_legacy_dirs(session: Session) -> dict[str, str]:
    """把 `inbox`→`待整理`、`Z`→`软件库`（只在仍是默认名、且旧目录还在时）。"""
    settings = get_settings()
    targets = [
        (settings.inbox_name, LEGACY_PAIRS.get(settings.inbox_name)),
        (settings.library_name, LEGACY_PAIRS.get(settings.library_name)),
    ]

    moved: dict[str, str] = {}
    for current, legacy in targets:
        if legacy is None:
            continue  # 用户用了自定义名（不是默认的 待整理 / 软件库），不迁移
        old, env_name = legacy
        if _env_pinned(env_name):
            continue  # 环境变量显式指定了旧名字，说明用户就要这个名字

        old_dir = storage.root() / old
        new_dir = storage.root() / current
        if not old_dir.is_dir() or new_dir.exists():
            continue

        try:
            old_dir.rename(new_dir)
        except OSError as exc:  # noqa: BLE001
            log.warning("旧目录改名失败 %s → %s: %s", old_dir.name, new_dir.name, exc)
            continue

        stats = _rewrite_db(session, old, current)
        moved[old] = current
        log.info(
            "受管目录改名：%s → %s（改写路径 files=%s apps=%s operations=%s）",
            old,
            current,
            stats["files"],
            stats["apps"],
            stats["operations"],
        )

    if moved:
        session.commit()
    return moved
