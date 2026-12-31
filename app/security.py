"""密码、JWT、权限、敏感值加密。"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import secrets
from typing import Any

import bcrypt
import jwt
from cryptography.fernet import Fernet, InvalidToken

from .config import get_settings

DEFAULT_PERMISSIONS: dict[str, bool] = {
    "upload": False,
    "edit": False,
    "rename": False,
    "organize": False,
    "delete": False,
    "manage_links": False,
    "manage_users": False,
    "manage_settings": False,
}

PERMISSION_KEYS = tuple(DEFAULT_PERMISSIONS)

ALGORITHM = "HS256"
SESSION_TTL = dt.timedelta(days=7)
TICKET_TTL = dt.timedelta(minutes=10)


def _prepare(password: str) -> bytes:
    """bcrypt 只取前 72 字节，先做摘要避免长密码被静默截断。"""
    digest = hashlib.sha256(password.encode("utf-8")).digest()
    return base64.b64encode(digest)


def hash_password(password: str) -> str:
    return bcrypt.hashpw(_prepare(password), bcrypt.gensalt(rounds=12)).decode()


def verify_password(password: str, hashed: str | None) -> bool:
    if not hashed:
        return False
    try:
        return bcrypt.checkpw(_prepare(password), hashed.encode())
    except ValueError:
        return False


def normalize_permissions(raw: dict[str, Any] | None) -> dict[str, bool]:
    perms = dict(DEFAULT_PERMISSIONS)
    if raw:
        for key in PERMISSION_KEYS:
            if key in raw:
                perms[key] = bool(raw[key])
    return perms


def permissions_for(user) -> set[str]:
    if user.role == "admin":
        return set(PERMISSION_KEYS)
    perms = normalize_permissions(user.permissions)
    return {key for key, value in perms.items() if value}


def create_access_token(user) -> str:
    settings = get_settings()
    now = dt.datetime.now(dt.timezone.utc)
    payload = {
        "sub": str(user.id),
        "role": user.role,
        "ver": user.token_version,
        "typ": "session",
        "iat": int(now.timestamp()),
        "exp": int((now + SESSION_TTL).timestamp()),
        "jti": secrets.token_urlsafe(16),
    }
    return jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM)


def create_ticket_token(share_token: str, jti: str, ttl: dt.timedelta = TICKET_TTL) -> str:
    settings = get_settings()
    now = dt.datetime.now(dt.timezone.utc)
    payload = {
        "sub": share_token,
        "typ": "ticket",
        "jti": jti,
        "iat": int(now.timestamp()),
        "exp": int((now + ttl).timestamp()),
    }
    return jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM)


def decode_token(token: str) -> dict[str, Any]:
    settings = get_settings()
    return jwt.decode(token, settings.secret_key, algorithms=[ALGORITHM])


# ---------- 敏感值加密（settings 中的 API Key） ----------


def _fernet() -> Fernet:
    settings = get_settings()
    digest = hashlib.sha256(settings.secret_key.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(value: str) -> str:
    return "fernet:" + _fernet().encrypt(value.encode()).decode()


def decrypt_secret(value: str | None) -> str | None:
    if not value:
        return None
    if not value.startswith("fernet:"):
        return value
    try:
        return _fernet().decrypt(value[len("fernet:") :].encode()).decode()
    except InvalidToken:
        return None


def mask_secret(value: str | None) -> str | None:
    if not value:
        return value
    plain = decrypt_secret(value) or ""
    if len(plain) <= 7:
        return "***"
    return f"{plain[:3]}***{plain[-3:]}"