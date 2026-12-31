"""真实 PE 元数据识别（不依赖 pefile）。

包含两部分：
1. 用代码构造一个最小 PE32（只有 VERSIONINFO），验证解析器本身不依赖环境；
2. 用 Windows 自带的真实 exe 验证「名字/公司/版本/图标」确实被解析出来，
   而不是悄悄退化成了文件名解析。
"""

from __future__ import annotations

import os
import struct
from pathlib import Path

import pytest

from app.services.parsers import pe, registry

NUL2 = bytes(2)  # 空字符，避免源码里出现转义写法

CANDIDATES = [
    ("C:/Windows/System32/calc.exe", "calc"),
    ("C:/Program Files/Google/Chrome/Application/chrome.exe", "chrome"),
    ("C:/Windows/System32/notepad.exe", "notepad"),
]


def _first_existing() -> Path | None:
    for path, _ in CANDIDATES:
        candidate = Path(path)
        if candidate.exists() and candidate.stat().st_size > 64 * 1024:
            return candidate
    return None


REAL_EXE = _first_existing()

requires_real_exe = pytest.mark.skipif(
    REAL_EXE is None or os.name != "nt",
    reason="需要 Windows 上真实的 PE 文件",
)


def _utf16z(text: str) -> bytes:
    return text.encode("utf-16-le") + NUL2


def _block(key: str, value: bytes, value_len: int, vtype: int) -> bytes:
    """按 VS_VERSIONINFO 的规则拼一个块：6 字节头 + key + 4 字节对齐 + value。"""
    head = 6 + len(_utf16z(key))
    pad = (-head) % 4
    total = head + pad + len(value)
    return struct.pack("<HHH", total, value_len, vtype) + _utf16z(key) + bytes(pad) + value


def build_minimal_pe(product: str, company: str, version: str, arch: int = 0x8664) -> bytes:
    """只带 VERSIONINFO 的最小 PE32。"""
    fixed = struct.pack(
        "<13I",
        0xFEEF04BD,  # signature
        0x00010000,
        (1 << 16) | 2,  # FileVersion 1.2.0.0
        0,
        (1 << 16) | 2,
        0,
        0x3F,
        0,
        4,
        1,
        0,
        0,
        0,
    )

    strings = b"".join(
        [
            _block("CompanyName", _utf16z(company), len(company) + 1, 1),
            _block("ProductName", _utf16z(product), len(product) + 1, 1),
            _block("ProductVersion", _utf16z(version), len(version) + 1, 1),
        ]
    )
    table = _block("040904B0", strings, 0, 1)
    sfi = _block("StringFileInfo", table, 0, 1)

    root_head = 6 + len(_utf16z("VS_VERSION_INFO"))
    pad = (-(root_head + 52)) % 4
    vs = (
        struct.pack("<HHH", root_head + 52 + pad + len(sfi), 52, 0)
        + _utf16z("VS_VERSION_INFO")
        + fixed
        + bytes(pad)
        + sfi
    )

    # 资源树：根 → type(16) → name(1) → lang(1033) → 数据项
    section_rva = 0x1000
    tree = bytearray()
    tree += struct.pack("<IIHHHH", 0, 0, 0, 0, 0, 1) + struct.pack("<II", 16, 0x80000000 | 24)
    tree += struct.pack("<IIHHHH", 0, 0, 0, 0, 0, 1) + struct.pack("<II", 1, 0x80000000 | 48)
    tree += struct.pack("<IIHHHH", 0, 0, 0, 0, 0, 1) + struct.pack("<II", 1033, 72)
    data_offset = len(tree) + 16
    tree += struct.pack("<IIII", section_rva + data_offset, len(vs), 0, 0)
    tree += vs

    raw_ptr = 0x200
    blob = bytes(tree)
    assert len(blob) <= raw_ptr

    coff = bytearray(20)
    struct.pack_into("<HHIIIHH", coff, 0, arch, 1, 0, 0, 0, 224, 0x0102)

    optional = bytearray(224)
    struct.pack_into("<H", optional, 0, 0x10B)
    struct.pack_into("<I", optional, 32, 0x1000)
    struct.pack_into("<I", optional, 36, 0x200)
    struct.pack_into("<HH", optional, 40, 4, 0)
    struct.pack_into("<I", optional, 56, 0x2000)
    struct.pack_into("<I", optional, 60, raw_ptr)
    struct.pack_into("<H", optional, 68, 2)
    struct.pack_into("<I", optional, 92, 16)
    struct.pack_into("<II", optional, 96 + 2 * 8, section_rva, len(blob))

    section = bytearray(40)
    section[0:5] = b".rsrc"
    struct.pack_into("<IIII", section, 8, len(blob), section_rva, len(blob), raw_ptr)

    dos = bytearray(0x40)
    dos[0:2] = b"MZ"
    struct.pack_into("<I", dos, 0x3C, 0x40)

    head = bytes(dos) + b"PE" + NUL2 + bytes(coff) + bytes(optional) + bytes(section)
    assert len(head) <= raw_ptr, f"头部 {len(head)} 字节，超过 raw_ptr={raw_ptr}"
    return head + bytes(raw_ptr - len(head)) + blob


@pytest.mark.parametrize("arch,expected", [(0x8664, "x64"), (0x014C, "x86"), (0xAA64, "arm64")])
def test_versioninfo_parsed_from_synthetic_pe(tmp_path, arch, expected):
    path = tmp_path / "Sample App 3.4.5.exe"
    path.write_bytes(build_minimal_pe("Sample App", "Sample Corp", "3.4.5", arch))

    result = registry.parse(path, "exe")
    assert result.product_name == "Sample App"
    assert result.company == "Sample Corp"
    assert result.version == "3.4.5"
    assert result.arch == expected
    assert result.confidence >= 0.8
    assert result.extra.get("parser") in {"exe", "exe-stdlib"}


def test_platform_name_falls_back_to_filename(tmp_path):
    """ProductName 是系统平台名时，不能把它当应用名。"""
    path = tmp_path / "Whatever Tool.exe"
    path.write_bytes(build_minimal_pe("Microsoft® Windows® Operating System", "Microsoft Corporation", "10.0.1"))
    result = registry.parse(path, "exe")
    assert "Operating System" not in result.product_name
    assert result.company == "Microsoft Corporation"


@requires_real_exe
def test_real_exe_metadata():
    result = registry.parse(REAL_EXE, "exe")
    assert result.product_name, "真实 exe 应解析出产品名"
    assert result.company, "真实 exe 应解析出公司"
    assert result.version, "真实 exe 应解析出版本"
    assert result.confidence > 0.5
    assert result.extra.get("parser") in {"exe", "exe-stdlib"}


@requires_real_exe
def test_real_exe_icon_is_valid_ico():
    icon = pe.parse(REAL_EXE).get("icon")
    if not icon:
        pytest.skip("该文件没有图标资源")
    assert icon[:4] == bytes([0, 0, 1, 0])
    assert struct.unpack_from("<H", icon, 4)[0] >= 1


def test_broken_pe_falls_back_to_filename(tmp_path):
    path = tmp_path / "Owner Tool 4.5.6 win x64 portable.exe"
    path.write_bytes(b"MZ" + bytes(64))
    result = registry.parse(path, "exe")
    assert result.product_name == "Owner Tool"
    assert result.platform == "windows"
    # 没有 PE 元数据时，结果应完全来自文件名（置信度封顶 0.72）
    assert result.extra.get("parser") == "filename" or result.extra.get("name_from_filename") is True
    assert result.confidence <= 0.75, "来自文件名的结果不应高置信"


def test_inno_setup_writes_strings_with_type_zero():
    """Inno Setup 把字符串条目写成 wType=0（规范是 1），必须仍然能读出来。

    这类包曾经只读到一个 InternalName，其余全丢，导致回退文件名。
    """
    from app.services.parsers import registry
    from pathlib import Path
    import pytest

    sample = Path(__file__).resolve().parents[1] / "测试文件"
    target = sample / "Mountain Duck Installer-4.7.0.18302 (1).exe"
    if not target.exists():
        pytest.skip("缺少 Inno Setup 样本")

    result = registry.parse(target, "exe")
    assert result.product_name == "Mountain Duck"
    assert result.company == "iterate GmbH"
    assert result.version.startswith("4.7.0")
    assert result.icon_bytes
    assert result.extra.get("parser") in {"exe", "exe-stdlib"}
