"""解析结果结构与平台/架构/类别归一。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

PLATFORM_ALIASES = {
    "win": "windows",
    "win32": "windows",
    "win64": "windows",
    "windows": "windows",
    "mac": "macos",
    "macos": "macos",
    "osx": "macos",
    "darwin": "macos",
    "linux": "linux",
    "android": "android",
    "apk": "android",
    "ios": "ios",
    "ipad": "ios",
}

ARCH_ALIASES = {
    "x64": "x64",
    "x86_64": "x64",
    "amd64": "x64",
    "64bit": "x64",
    "x86": "x86",
    "i386": "x86",
    "win32": "x86",
    "32bit": "x86",
    "arm64": "arm64",
    "aarch64": "arm64",
    "armv7": "armv7",
    "arm": "armv7",
    "universal": "universal",
}

CATEGORY_HINTS = {
    "official_installer": ("setup", "install", "installer", "安装"),
    "official_portable": ("portable", "绿色"),
    "third_party_portable": ("绿色版", "第三方"),
    "cracked": ("crack", "破解", "patch", "keygen"),
    "plugin": ("plugin", "插件", "addon"),
    "skin": ("skin", "皮肤", "theme", "主题"),
    "auxiliary": ("辅助", "helper", "tool"),
}


@dataclass
class ParseResult:
    product_name: str | None = None
    company: str | None = None
    version: str | None = None
    description: str | None = None
    platform: str | None = None
    arch: str | None = None
    icon_bytes: bytes | None = None
    icon_ext: str = "ico"
    confidence: float = 0.0
    category_hint: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self, *, include_icon: bool = True) -> dict[str, Any]:
        data = {
            "product_name": self.product_name,
            "company": self.company,
            "version": self.version,
            "description": self.description,
            "platform": self.platform,
            "arch": self.arch,
            "icon_ext": self.icon_ext,
            "confidence": self.confidence,
            "category_hint": self.category_hint,
            "extra": self.extra,
            "warnings": self.warnings,
        }
        if include_icon and self.icon_bytes:
            import base64

            data["icon_b64"] = base64.b64encode(self.icon_bytes).decode()
        return data

    def merge(self, other: "ParseResult") -> "ParseResult":
        """F 盘的合并语义：other（更具体的解析器）优先，同优先级取置信度高者。"""
        return ParseResult(
            product_name=other.product_name or self.product_name,
            company=other.company or self.company,
            version=other.version or self.version,
            description=other.description or self.description,
            platform=other.platform or self.platform,
            arch=other.arch or self.arch,
            category_hint=other.category_hint or self.category_hint,
            icon_bytes=other.icon_bytes or self.icon_bytes,
            icon_ext=other.icon_ext if other.icon_bytes else self.icon_ext,
            confidence=max(self.confidence, other.confidence),
            extra={**self.extra, **other.extra},
            warnings=list(dict.fromkeys([*self.warnings, *other.warnings])),
        )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ParseResult":
        icon = None
        if data.get("icon_b64"):
            import base64

            icon = base64.b64decode(data["icon_b64"])
        return cls(
            product_name=data.get("product_name"),
            company=data.get("company"),
            version=data.get("version"),
            description=data.get("description"),
            platform=data.get("platform"),
            arch=data.get("arch"),
            icon_bytes=icon,
            icon_ext=data.get("icon_ext") or "ico",
            confidence=float(data.get("confidence") or 0.0),
            category_hint=data.get("category_hint"),
            extra=data.get("extra") or {},
            warnings=data.get("warnings") or [],
        )


def normalize_platform(value: str | None, ext: str = "") -> str | None:
    if value:
        return PLATFORM_ALIASES.get(value.lower(), value.lower())
    ext = ext.lower()
    if ext in {"exe", "msi"}:
        return "windows"
    if ext in {"dmg", "pkg"}:
        return "macos"
    if ext in {"apk", "apks"}:
        return "android"
    if ext in {"deb", "rpm", "appimage"}:
        return "linux"
    return None


def normalize_arch(value: str | None) -> str | None:
    if not value:
        return None
    return ARCH_ALIASES.get(value.lower(), value.lower())