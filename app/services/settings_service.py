"""settings 表读写与默认值。"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from ..models import Setting
from ..security import mask_secret

DEFAULTS: dict[str, Any] = {
    "naming": {
        "filename_templates": {},
        "dir_templates": {},
        "template_version": 1,
    },
    "scan": {"interval_minutes": 30},
    "trash": {"retention_days": 30},
    "share": {"default_expires_hours": 168, "default_max_downloads": None},
    "dedup": {"auto_cleanup": False},
    "ai": {
        "enabled": False,
        "protocol": "openai",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "api_key": None,
        "timeout": 60,
        "use_icon": True,
        "allow_private_network": False,
        "auto_classify": True,
        "prompt": None,
    },
    "system": {"log_level": "INFO"},
}

SENSITIVE = {("ai", "api_key")}


def get_group(session: Session, key: str) -> dict[str, Any]:
    row = session.get(Setting, key)
    base = dict(DEFAULTS.get(key, {}))
    if row and isinstance(row.value, dict):
        base.update(row.value)
    return base


def get_value(session: Session, key: str, field: str, default: Any = None) -> Any:
    return get_group(session, key).get(field, default)


def set_group(session: Session, key: str, values: dict[str, Any]) -> dict[str, Any]:
    row = session.get(Setting, key)
    merged = get_group(session, key)
    merged.update(values)
    if row is None:
        row = Setting(key=key, value=merged)
        session.add(row)
    else:
        row.value = merged
    session.commit()
    return merged


def all_groups(session: Session, *, mask: bool = True) -> dict[str, Any]:
    result = {key: get_group(session, key) for key in DEFAULTS}
    if mask:
        for group, field in SENSITIVE:
            value = result.get(group, {}).get(field)
            if value:
                result[group][field] = mask_secret(value)
    return result


def ai_config(session: Session) -> dict[str, Any]:
    return get_group(session, "ai")