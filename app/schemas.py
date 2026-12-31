"""请求 DTO（响应直接用 dict 组装，前端类型由 OpenAPI 生成）。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, field_validator


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class PasswordIn(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8, max_length=256)


class SetupIn(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=8, max_length=256)
    source_path: str = "."
    source_name: str = "默认来源"
    auto_scan: bool = True


class SourceIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    path: str = "."
    auto_rename: bool = False
    auto_organize: bool = False
    confidence_threshold: float = 0.75
    category_filters: list[str] = Field(default_factory=list)
    auto_scan: bool = True
    scan_interval_minutes: int = Field(default=0, ge=0, le=10080)
    watch_enabled: bool = False
    stability_seconds: int = Field(default=20, ge=0, le=3600)


class SourcePatch(BaseModel):
    name: str | None = None
    path: str | None = None
    is_active: bool | None = None
    auto_rename: bool | None = None
    auto_organize: bool | None = None
    confidence_threshold: float | None = None
    category_filters: list[str] | None = None
    auto_scan: bool | None = None
    scan_interval_minutes: int | None = Field(default=None, ge=0, le=10080)
    watch_enabled: bool | None = None
    stability_seconds: int | None = Field(default=None, ge=0, le=3600)


class NamingPreviewIn(BaseModel):
    """模板实时预览：模板 + 一组示例字段，不落库、不动文件。"""

    category: str = "official_installer"
    filename_template: str | None = None
    dir_template: str | None = None
    app_root_template: str | None = None
    app: str = "示例应用"
    developer: str = ""
    app_group: str = ""
    version: str = "1.2.3"
    platform: str = "windows"
    arch: str = "x64"
    item: str = ""
    credit: str = ""
    origin: str = ""
    variant: str = ""
    note: str = ""
    ext: str = "exe"
    year: str = "2026"


class AppPatch(BaseModel):
    name: str | None = None
    developer: str | None = None
    app_group: str | None = None
    description: str | None = None
    note: str | None = None
    tags: list[str] | None = None


class ArtifactPatch(BaseModel):
    category: str | None = None
    platform: str | None = None
    arch: str | None = None
    item_name: str | None = None
    credit: str | None = None
    origin: str | None = None
    variant: str | None = None
    version_label: str | None = None
    note: str | None = None
    source_url: str | None = None
    metadata: dict[str, Any] | None = None


class ArtifactCreate(BaseModel):
    app_id: int
    version_label: str | None = None
    source_url: str
    category: str = "other"
    platform: str | None = None
    arch: str | None = None
    item_name: str | None = None
    note: str | None = None


class UploadCreate(BaseModel):
    file_name: str = Field(min_length=1, max_length=512)
    size: int = Field(gt=0)
    # chunk_size 直接决定单次请求体的内存占用，必须封顶（否则可被用作内存 DoS）
    chunk_size: int = Field(default=8 * 1024 * 1024, gt=0, le=64 * 1024 * 1024)


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=8, max_length=256)
    role: str = "user"
    permissions: dict[str, bool] = Field(default_factory=dict)


class UserPatch(BaseModel):
    role: str | None = None
    permissions: dict[str, bool] | None = None
    password: str | None = None
    is_active: bool | None = None


class ShareCreate(BaseModel):
    artifact_id: int
    password: str | None = None
    expires_hours: int | None = 168
    max_downloads: int | None = None


class ShareUnlock(BaseModel):
    password: str | None = None


class BatchIn(BaseModel):
    action: str
    artifact_ids: list[int] = Field(default_factory=list)
    tag: str | None = None


class ScanIn(BaseModel):
    target: str = "inbox"
    source_id: int | None = None


class TagIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    color: str | None = None


class VisibilityIn(BaseModel):
    hidden: bool = True


class LinkIn(BaseModel):
    app_id: int
    name: str
    url: str
    mode: str = "direct"
    json_path_version: str | None = None
    json_path_url: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    interval_minutes: int = 1440
    enabled: bool = True

    @field_validator("mode")
    @classmethod
    def _mode(cls, value: str) -> str:
        if value not in {"direct", "json"}:
            raise ValueError("mode 只能是 direct 或 json")
        return value


class SettingsIn(BaseModel):
    values: dict[str, Any]