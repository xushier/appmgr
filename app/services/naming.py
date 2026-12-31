"""命名模板与目录模板（设计 §6）。"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
import unicodedata
from pathlib import PurePosixPath

MAX_SEGMENT = 120
MAX_PATH = 240
_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_SEP_RUN = re.compile(r"[_\-\s]{2,}")
_ARTICLES = re.compile(r"^(the|a|an)\s+", re.IGNORECASE)
_VERSION_SPLIT = re.compile(r"[.\-_+ ]+")

DEFAULT_FILENAME_TEMPLATES: dict[str, str] = {
    "official_installer": "{app}_{version}_{platform}_{arch}{ext_dot}",
    "official_portable": "{app}_{version}_{platform}_Portable{ext_dot}",
    "third_party_portable": "{app}_{version}_{platform}_{origin}_绿色版{ext_dot}",
    "cracked": "{app}_{version}_{platform}_{credit}_{variant}{ext_dot}",
    "plugin": "{app}_{item}_{version}{ext_dot}",
    "skin": "{app}_{item}{ext_dot}",
    "auxiliary": "{app}_{item}{ext_dot}",
    "other": "{app}_{version}{ext_dot}",
}

DEFAULT_DIR_TEMPLATES: dict[str, str] = {
    "official_installer": "安装包/{platform}/{version}/{arch}",
    "official_portable": "官方绿色/{platform}/{version}/{arch}",
    "third_party_portable": "第三方绿色/{platform}/{version}/{arch}",
    "cracked": "破解/{platform}/{version}",
    "plugin": "插件/{item}/{version}",
    "skin": "皮肤/{item}",
    "auxiliary": "辅助/{item}",
    "other": "其他",
}

# 软件库的根模板：{library} 取自当前配置的软件库目录名（默认 软件库）
APP_ROOT_TEMPLATE = "{library}/{app_group?}/{app}"


def normalize_name(name: str) -> str:
    """排序名：去冠词、小写、压缩空白。"""
    stripped = unicodedata.normalize("NFKC", name or "").strip()
    stripped = _ARTICLES.sub("", stripped)
    stripped = re.sub(r"\s+", " ", stripped)
    return stripped.lower()


def version_sort_key(label: str | None) -> str:
    """版本归一化，见设计 §3.2 versions。

    1.10 -> n00000001n00000010...，保证 1.10 > 1.9；未知排最后。
    """
    if not label:
        return "zzzzzzzz"
    text = unicodedata.normalize("NFKC", str(label)).strip().lower()
    if text in {"未知", "unknown", "n/a"}:
        return "zzzzzzzz"
    parts = [p for p in _VERSION_SPLIT.split(text) if p][:6]
    if not parts:
        return "zzzzzzzz"
    chunks: list[str] = []
    for part in parts:
        if part.isdigit():
            chunks.append("n" + part.zfill(8))
        else:
            chunks.append("s" + part)
    while len(chunks) < 6:
        chunks.append("n00000000")
    return "".join(chunks)


def sanitize_component(value: str, *, fallback: str = "未命名") -> str:
    """清洗单个文件名/目录名片段。"""
    text = unicodedata.normalize("NFKC", value or "")
    text = _ILLEGAL.sub("", text)
    text = _SEP_RUN.sub(lambda m: m.group(0)[0], text)
    text = text.strip(" ._-")
    if not text:
        return fallback
    if text.upper().split(".")[0] in _RESERVED:
        text = "_" + text
    return text


def collapse(text: str) -> str:
    """折叠模板产生的空占位符痕迹。"""
    text = _ILLEGAL.sub("", text)
    text = _SEP_RUN.sub(lambda m: m.group(0)[0], text)
    text = re.sub(r"([_\-])\1+", r"\1", text)
    return text.strip(" ._-")


def _placeholder_keys(template: str) -> set[str]:
    return {m.group(1) for m in re.finditer(r"\{([a-z_]+)\??\}", template)}


def render(template: str, context: dict[str, str | None]) -> str:
    """渲染占位符；空值替换为空串，未知占位符为空串。"""

    def _sub(match: re.Match[str]) -> str:
        key = match.group(1)
        value = context.get(key)
        return "" if value is None else str(value)

    return re.sub(r"\{([a-z_]+)\??\}", _sub, template or "")


def build_filename(category: str, context: dict[str, str | None], template: str | None = None) -> str:
    """按模板生成文件名（含扩展名处理与长度截断）。"""
    ctx = dict(context)
    ctx.setdefault("ext", (ctx.get("ext_original") or "").lstrip("."))
    ctx["ext_dot"] = ("." + ctx["ext"]) if ctx.get("ext") else ""

    tpl = template or DEFAULT_FILENAME_TEMPLATES.get(category, DEFAULT_FILENAME_TEMPLATES["other"])
    keys = _placeholder_keys(tpl)
    if not ({"ext", "ext_dot"} & keys):
        tpl = tpl + "{ext_dot}"

    rendered = collapse(render(tpl, ctx))
    if not rendered:
        rendered = sanitize_component(ctx.get("app") or "未命名")

    path = PurePosixPath(rendered)
    stem, suffix = path.stem, path.suffix
    stem = sanitize_component(stem, fallback="未命名")
    suffix = suffix if re.fullmatch(r"\.[A-Za-z0-9]{1,12}", suffix or "") else ""
    name = f"{stem}{suffix}"
    if len(name) > MAX_SEGMENT:
        digest = hashlib.sha1(name.encode()).hexdigest()[:6]
        name = f"{stem[: MAX_SEGMENT - len(suffix) - 7]}_{digest}{suffix}"
    return name


def build_dir(
    category: str,
    app_root: str,
    context: dict[str, str | None],
    template: str | None = None,
) -> str:
    """生成相对 mount_root 的目标目录（POSIX）。"""
    tpl = template if template is not None else DEFAULT_DIR_TEMPLATES.get(category, "其他")
    parts = [sanitize_component(p) for p in tpl.split("/") if p.strip()]
    rendered = [collapse(render(p, context)) for p in parts]
    segments = [sanitize_component(s) for s in rendered if s]
    base = PurePosixPath(app_root)
    joined = base.joinpath(*segments) if segments else base
    rel = joined.as_posix()
    if len(rel) > MAX_PATH:
        rel = rel[: MAX_PATH - 9].rstrip("/") + "-" + hashlib.sha1(rel.encode()).hexdigest()[:6]
    return rel


def render_path_template(template: str, context: dict[str, str | None]) -> str:
    """按 `/` 分段渲染，避免整体 collapse 时把分隔符当非法字符删掉。"""
    segments: list[str] = []
    for part in (template or "").split("/"):
        rendered = collapse(render(part, context))
        if rendered:
            segments.append(sanitize_component(rendered))
    return "/".join(segments)


def _library_name() -> str:
    """当前配置的软件库目录名（APP_LIBRARY_DIR，默认「软件库」）。"""
    from ..config import get_settings

    return get_settings().library_name


def app_root(
    app_name: str,
    app_group: str | None,
    developer: str | None,
    taken: set[str],
    template: str | None = None,
) -> str:
    """App 根目录，见 §6.2：同名冲突用开发者短名 + 序号。"""
    library = _library_name()
    ctx = {
        "app": sanitize_component(app_name),
        "app_group": sanitize_component(app_group) if app_group else "",
        "library": library,
    }
    tpl = template or APP_ROOT_TEMPLATE
    base = render_path_template(tpl, ctx) or f"{library}/{ctx['app']}"
    if base not in taken:
        return base
    tail = sanitize_component((developer or "unknown")[:12])
    candidate = f"{base} - {tail}"
    if candidate not in taken:
        return candidate
    for index in range(2, 100):
        numbered = f"{candidate} ({index})"
        if numbered not in taken:
            return numbered
    raise OSError("无法生成唯一 App 目录")


def build_context(
    *,
    app_name: str,
    developer: str | None,
    app_group: str | None,
    version: str | None,
    platform: str | None,
    arch: str | None,
    item_name: str | None,
    category: str,
    credit: str | None = None,
    origin: str | None = None,
    variant: str | None = None,
    note: str | None = None,
    ext: str = "",
    year: int | None = None,
) -> dict[str, str | None]:
    return {
        "library": _library_name(),
        "app": app_name,
        "developer": developer,
        "app_group": app_group,
        "version": version,
        "platform": platform,
        "arch": arch,
        "item": item_name,
        "category": category,
        "credit": credit,
        "origin": origin,
        "variant": variant,
        "note": note,
        "ext": (ext or "").lstrip("."),
        "ext_original": ext,
        "year": str(year or dt.datetime.now().year),
    }


KNOWN_PLACEHOLDERS = {
    "library",
    "app",
    "developer",
    "app_group",
    "version",
    "platform",
    "arch",
    "item",
    "category",
    "credit",
    "origin",
    "variant",
    "note",
    "ext",
    "ext_dot",
    "year",
}

_PLACEHOLDER = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)(?::[^}]*)?\}")


def lint_template(*templates: str) -> list[str]:
    """指出模板里不认识的占位符，前端预览直接显示，避免保存了才发现名字缺一块。"""
    unknown: list[str] = []
    for template in templates:
        for match in _PLACEHOLDER.finditer(template or ""):
            name = match.group(1)
            if name not in KNOWN_PLACEHOLDERS and name not in unknown:
                unknown.append(name)
    if not unknown:
        return []
    return ["未知占位符: " + ", ".join("{" + name + "}" for name in unknown)]
