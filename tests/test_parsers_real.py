"""真实文件回归：用 `测试文件/` 里的真实安装包验证识别质量。

解析逻辑与 F 盘项目一致（pefile / pyaxmlparser / 7z / plist），
这些文件是用户提供的样本，可能被清理，所以整体 skipif。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services.parsers import filename, registry

SAMPLES = Path(__file__).resolve().parents[1] / "测试文件"

pytestmark = pytest.mark.skipif(
    not SAMPLES.is_dir(), reason="缺少 测试文件/ 样本目录"
)


def _sample(name: str) -> Path:
    path = SAMPLES / name
    if not path.exists():
        pytest.skip(f"样本不存在: {name}")
    return path


def _parse(name: str, ext: str | None = None):
    path = _sample(name)
    return registry.parse(path, ext or path.suffix.lstrip(".").lower())


# ---------------- 文件名清洗（F 盘 clean_product_name） ----------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("CloudDrive2-1.2.0-1-windows-x64.exe", "CloudDrive2"),
        ("AppFlowy-0.11.8-windows-x86_64.exe", "AppFlowy"),
        ("JetBrains PyCharm 2024.3.1 win x64 setup.exe", "JetBrains PyCharm"),
        ("AtHome_Windows_5.2.7.zip", "AtHome"),
        ("Cinetry_0.8.1 44_windows.exe", "Cinetry"),
        ("Bartender%203.1.6.dmg", "Bartender"),
        ("Cyberduck_6.8.3_xclient.info.dmg", "Cyberduck"),
        ("Mountain Duck_2.6.7_xclient.info.dmg", "Mountain Duck"),
        ("ntfsformac15.5.10_wm.dmg", "ntfsformac"),
    ],
)
def test_filename_cleanup(raw, expected):
    result = filename.parse_filename(Path(raw))
    assert result.product_name == expected


def test_filename_version_after_underscore():
    """“_0.8.1” 必须整体识别为 0.8.1，不能变成 8.1。"""
    result = filename.parse_filename(Path("Cinetry_0.8.1 44_windows.exe"))
    assert result.version == "0.8.1"


def test_compound_suffix_removed():
    result = filename.parse_filename(Path("lucky_3.7.1_Linux_x86_64_wanji.tar.gz"))
    assert ".tar" not in (result.product_name or "")
    assert ".gz" not in (result.product_name or "")
    assert result.version == "3.7.1"


def test_plus_hash_stripped_from_version():
    """`2.1.0+e830916e...` 里的构建哈希不算版本的一部分。"""
    result = _parse("Filee-2.1.0-win-Setup.exe")
    assert result.version and "+" not in result.version


# ---------------- PE ----------------


def test_exe_reads_real_metadata():
    result = _parse("CloudDrive2-1.2.0-1-windows-x64.exe")
    assert result.product_name == "CloudDrive2"
    assert result.company == "Waytech Inc."
    assert result.version == "1.2.0.1"
    assert result.platform == "windows"
    assert result.arch == "x64"
    assert result.icon_bytes


def test_inno_setup_metadata():
    """Inno Setup 把字符串条目的 wType 写成 0，pefile 路径能正常读出。"""
    result = _parse("Mountain Duck Installer-4.7.0.18302 (1).exe")
    assert result.product_name == "Mountain Duck"
    assert result.company == "iterate GmbH"
    assert result.version == "4.7.0.18302"


def test_marketing_sentence_not_used_as_name():
    """Electron 把营销语塞进 ProductName，valid() 要拒掉。"""
    result = _parse("Logseq-win-x64-0.10.15.exe")
    assert result.product_name == "Logseq"
    assert result.company == "Logseq"


def test_large_exe_still_parsed():
    """218MB 的安装包也要能解析（pefile + 资源目录）。"""
    result = _parse("Anytype Setup 0.55.4.exe")
    assert result.product_name
    assert result.platform == "windows"


# ---------------- APK ----------------


def test_apk_reads_real_name_and_icon():
    result = _parse("BaoMiHua-TV-2.6.20.apk")
    assert result.product_name == "网易爆米花"
    assert result.version == "2.6.20"
    assert result.platform == "android"
    assert result.icon_bytes


def test_apk_generic_filename():
    result = _parse("app-release.apk")
    assert result.product_name == "OPlus工具箱"


# ---------------- 归档 ----------------


def test_zip_picks_main_exe_not_bundled_tool():
    """DownKyi 包里最大的 exe 是 ffmpeg，不能把 ffmpeg 当产品名。"""
    result = _parse("DownKyi-1.0.23-1.win-x64.zip")
    assert result.product_name == "DownKyi"
    assert result.version == "1.0.23"


def test_zip_reads_portable_apps_ini():
    result = _parse("AtHome_Windows_5.2.7.zip")
    assert result.product_name
    assert result.version == "5.2.7"
    assert result.icon_bytes


def test_truncated_zip_salvaged():
    """下载不完整的 zip（没有中央目录）也要能给出平台/架构。"""
    result = _parse("CAXAPLM2024安装包.zip")
    assert result.platform == "windows"
    assert result.arch == "x64"


def test_deb_reads_control():
    result = _parse("mihomo-linux-amd64-v2-v1.19.33.deb")
    assert result.product_name == "mihomo"
    assert result.version == "1.19.33"
    assert result.platform == "linux"


def test_fpk_reads_manifest_and_icon():
    result = _parse("fndepot.v0.4.6.fpk")
    assert result.product_name
    assert result.icon_bytes


# ---------------- DMG ----------------


@pytest.mark.parametrize(
    "name,expected",
    [
        ("PopClip 2019.9.1.dmg", "PopClip"),
        ("TotalFinder 1.12.0.dmg", "TotalFinder"),
        ("One Switch 1.7.1.dmg", "One Switch"),
        ("CleanMyMac X 4.4.7 fixed.dmg", "CleanMyMac X"),
        ("Wifi Scanner 2.7.4.dmg", "WiFi Scanner"),
        ("iStat Menus 6.31.dmg", "iStat Menus"),
        ("scrt-sfx-9.0.2-2496.osx_x64.dmg", "SecureCRT"),
    ],
)
def test_dmg_reads_plist_and_icon(name, expected):
    result = _parse(name)
    assert result.product_name == expected
    assert result.platform == "macos"


def test_dmg_ntfsformac_keeps_icon():
    """镜像里只有 FSInstaller.app，名字用文件名，但图标必须留着。"""
    result = _parse("ntfsformac15.5.10_wm.dmg")
    assert result.product_name == "ntfsformac"
    # 7z 抽出来的是 .icns，原生解析路径给的是 PNG，两者都算有效图标
    assert result.icon_bytes
    assert result.icon_bytes[:4] in {b"\x89PNG", b"icns"}


def test_encrypted_dmg_falls_back_to_filename():
    """encrcdsa 私有加密容器：名字只能来自文件名，不能假装读到。"""
    for name in ("Cyberduck_6.8.3_xclient.info.dmg", "Mountain Duck_2.6.7_xclient.info.dmg"):
        result = _parse(name)
        assert result.product_name
        assert result.icon_bytes is None
        assert result.platform == "macos"


# ---------------- MSI ----------------


def test_msi_falls_back_when_property_encrypted():
    """MSI 的 Property 表被私有编码时，名字/版本仍由文件名给出。"""
    result = _parse("inkscape-1.4.3.msi")
    assert result.product_name == "inkscape"
    assert result.version == "1.4.3"
    assert result.platform == "windows"


# ---------------- 整体 ----------------


def test_no_sample_crashes():
    """全部样本跑一遍，解析器不能抛异常。"""
    for path in sorted(SAMPLES.iterdir()):
        if not path.is_file():
            continue
        result = registry.parse(path, path.suffix.lstrip(".").lower())
        assert result is not None, path.name

def test_uninstaller_is_not_suffix_stripped():
    """「XXX Uninstaller」是产品名的一部分，不能被当成安装器后缀剥成 "XXX Un"。"""
    assert filename.clean_product_name("HiBitUninstaller") == "HiBitUninstaller"
    assert filename.clean_product_name("Geek-Uninstaller") == "Geek Uninstaller"

    hibit = _parse("HiBitUninstaller-v4.0.10-CN.exe")
    assert hibit.product_name == "HiBit Uninstaller"
    geek = _parse("GeekUninstaller-1.5.4.180.exe")
    assert geek.product_name == "Geek-Uninstaller"
