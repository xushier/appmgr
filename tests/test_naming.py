"""命名与版本排序（P1-5 / C-20）。"""

from __future__ import annotations

from app.services import naming


def test_version_sort_order():
    keys = {label: naming.version_sort_key(label) for label in ["1.9", "1.10", "2.0", "1.9.1"]}
    assert keys["1.10"] > keys["1.9"]
    assert keys["2.0"] > keys["1.10"]
    assert keys["1.9.1"] > keys["1.9"]


def test_version_unknown_sorts_last():
    assert naming.version_sort_key("未知") == "zzzzzzzz"
    assert naming.version_sort_key(None) == "zzzzzzzz"
    assert naming.version_sort_key("未知") > naming.version_sort_key("9.9.9")


def test_build_filename_does_not_duplicate_extension():
    ctx = naming.build_context(
        app_name="Foo", developer="Foo Inc", app_group=None, version="1.2.3",
        platform="windows", arch="x64", item_name=None, category="official_installer", ext="exe",
    )
    name = naming.build_filename("official_installer", ctx)
    assert name.endswith(".exe")
    assert name.count(".exe") == 1
    assert name.startswith("Foo_1.2.3_windows_x64")


def test_build_filename_appends_extension_when_template_omits_it():
    ctx = naming.build_context(
        app_name="Foo", developer=None, app_group=None, version="2.0", platform=None,
        arch=None, item_name=None, category="skin", ext="msi",
    )
    name = naming.build_filename("skin", ctx, template="{app}_{item}")
    assert name == "Foo.msi"


def test_ext_and_ext_dot_are_distinct():
    ctx = naming.build_context(
        app_name="Foo", developer=None, app_group=None, version=None, platform=None,
        arch=None, item_name=None, category="other", ext="zip",
    )
    assert naming.build_filename("other", ctx, template="{app}.{ext}") == "Foo.zip"
    assert naming.build_filename("other", ctx, template="{app}{ext_dot}") == "Foo.zip"


def test_sanitize_and_reserved_names():
    assert naming.sanitize_component('bad<>:"/\\|?*name') == "badname"
    assert naming.sanitize_component("CON") == "_CON"
    assert naming.sanitize_component("  .  ") == "未命名"


def test_long_name_truncated():
    ctx = naming.build_context(
        app_name="A" * 200, developer=None, app_group=None, version="1.0", platform=None,
        arch=None, item_name=None, category="other", ext="exe",
    )
    name = naming.build_filename("other", ctx)
    assert len(name) <= naming.MAX_SEGMENT
    assert name.endswith(".exe")


def test_app_root_dedup_uses_developer_not_id():
    first = naming.app_root("Foo", None, "Acme", set())
    second = naming.app_root("Foo", None, "Acme", {first})
    third = naming.app_root("Foo", None, "Acme", {first, second})
    # 默认软件库目录名是「软件库」（见 app/config.py）
    assert first == "软件库/Foo"
    assert second.startswith("软件库/Foo")
    assert "Acme" in second
    assert third.endswith("(2)")


def test_build_dir_skips_empty_segments():
    ctx = naming.build_context(
        app_name="Foo", developer=None, app_group=None, version=None, platform=None,
        arch=None, item_name="Pack", category="plugin",
    )
    directory = naming.build_dir("plugin", "Z/Tools/Foo", ctx)
    assert directory == "Z/Tools/Foo/插件/Pack"