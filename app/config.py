"""运行期配置。

所有配置来自环境变量，见设计文档 §14.2。为了便于测试覆盖，配置对象由
`load()` 构造并通过 `set_current()` 替换，业务代码统一用 `get_settings()`。
"""

from __future__ import annotations

import logging
import os
import secrets
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

_TRUE = {"1", "true", "yes", "on"}


def _bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in _TRUE


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError:
        log.warning("环境变量 %s=%r 不是整数，使用默认值 %s", name, raw, default)
        return default


@dataclass(frozen=True)
class Settings:
    mount_root: Path
    data_dir: Path
    inbox_name: str
    library_name: str
    internal_name: str
    db_url: str
    secret_key: str
    env: str
    auto_migrate: bool
    migration_backup: bool
    worker_enabled: bool
    scan_interval_minutes: int
    trash_retention_days: int
    sync_hash_limit_mb: int
    max_upload_mb: int
    max_download_mb: int
    upload_ttl_hours: int
    job_lease_seconds: int
    parse_timeout_seconds: int
    parse_max_memory_mb: int
    seven_zip_bin: str | None
    ai_allow_private: bool
    cookie_secure: bool
    cookie_name: str
    cors_origins: tuple[str, ...]
    tz: str

    # ---- 派生路径 ----
    @property
    def db_dir(self) -> Path:
        return self.data_dir / "db"

    @property
    def backup_dir(self) -> Path:
        return self.db_dir / "backup"

    @property
    def tmp_dir(self) -> Path:
        return self.data_dir / "tmp"

    @property
    def upload_tmp_dir(self) -> Path:
        return self.tmp_dir / "uploads"

    @property
    def icons_dir(self) -> Path:
        return self.data_dir / "icons"

    @property
    def meta_dir(self) -> Path:
        return self.data_dir / "meta"

    @property
    def inbox_dir(self) -> Path:
        return self.mount_root / self.inbox_name

    @property
    def library_dir(self) -> Path:
        return self.mount_root / self.library_name

    @property
    def internal_dir(self) -> Path:
        return self.mount_root / self.internal_name

    @property
    def trash_dir(self) -> Path:
        return self.internal_dir / "trash"

    @property
    def dupes_dir(self) -> Path:
        return self.internal_dir / "dupes"

    @property
    def protected_dirs(self) -> tuple[Path, Path, Path]:
        """受管目录：来源路径不得指向它们或其子目录。"""
        return (self.inbox_dir, self.library_dir, self.internal_dir)

    @property
    def is_production(self) -> bool:
        return self.env.lower() in {"prod", "production"}


def load() -> Settings:
    data_dir = Path(os.environ.get("APP_DATA_DIR") or "/data").resolve()
    mount_root = Path(os.environ.get("APP_MOUNT_ROOT") or "/data/mount").resolve()
    db_url = os.environ.get("APP_DATABASE_URL") or f"sqlite:///{(data_dir / 'db' / 'appmanager.db').as_posix()}"

    secret = os.environ.get("APP_SECRET_KEY") or ""
    env = os.environ.get("APP_ENV", "development")
    if not secret:
        if env.lower() in {"prod", "production"}:
            raise RuntimeError("APP_SECRET_KEY 必须在生产环境设置")
        secret = secrets.token_hex(32)
        log.warning("APP_SECRET_KEY 未设置，已生成临时密钥；重启后所有会话失效")

    origins = tuple(
        item.strip() for item in (os.environ.get("APP_CORS_ORIGINS") or "").split(",") if item.strip()
    )

    def _dir_name(key: str, default: str) -> str:
        value = (os.environ.get(key) or default).strip().strip("/")
        if not value or "/" in value or "\\" in value or value in {".", ".."}:
            log.warning("环境变量 %s=%r 不合法，使用默认值 %s", key, value, default)
            return default
        return value

    return Settings(
        mount_root=mount_root,
        data_dir=data_dir,
        inbox_name=_dir_name("APP_INBOX_DIR", "inbox"),
        library_name=_dir_name("APP_LIBRARY_DIR", "Z"),
        internal_name=_dir_name("APP_INTERNAL_DIR", ".appmanager"),
        db_url=db_url,
        secret_key=secret,
        env=env,
        auto_migrate=_bool("APP_AUTO_MIGRATE", True),
        migration_backup=_bool("APP_MIGRATION_BACKUP", True),
        worker_enabled=_bool("APP_WORKER_ENABLED", True),
        scan_interval_minutes=_int("APP_SCAN_INTERVAL_MINUTES", 30),
        trash_retention_days=_int("APP_TRASH_RETENTION_DAYS", 30),
        sync_hash_limit_mb=_int("APP_SYNC_HASH_LIMIT_MB", 64),
        max_upload_mb=_int("APP_MAX_UPLOAD_MB", 20480),
        max_download_mb=_int("APP_MAX_DOWNLOAD_MB", 4096),
        upload_ttl_hours=_int("APP_UPLOAD_TTL_HOURS", 24),
        job_lease_seconds=_int("APP_JOB_LEASE_SECONDS", 300),
        parse_timeout_seconds=_int("APP_PARSE_TIMEOUT_SECONDS", 120),
        parse_max_memory_mb=_int("APP_PARSE_MAX_MEMORY_MB", 1024),
        seven_zip_bin=os.environ.get("APP_SEVEN_ZIP_BIN") or None,
        ai_allow_private=_bool("APP_AI_ALLOW_PRIVATE", False),
        cookie_secure=_bool("APP_COOKIE_SECURE", False),
        cookie_name="appm_session",
        cors_origins=origins,
        tz=os.environ.get("APP_TZ") or "Asia/Shanghai",
    )


_current: Settings | None = None


def get_settings() -> Settings:
    global _current
    if _current is None:
        _current = load()
    return _current


def set_current(value: Settings) -> None:
    global _current
    _current = value


def reset() -> None:
    global _current
    _current = None