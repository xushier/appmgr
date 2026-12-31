"""用真实 PE 文件重建演示数据，验证元数据与图标识别。

从系统目录复制真实 exe（带 VERSIONINFO 与图标）到演示挂载点，再扫描入库。
这样界面上看到的名字/公司/版本/图标都是解析出来的，不是脚本编的。

用法：python scripts/seed_real.py --base http://127.0.0.1:8077 --mount .demo/mount
"""

from __future__ import annotations

import argparse
import shutil
import sys
import zipfile
from pathlib import Path

import httpx

# (源文件, 目标目录, 目标文件名)
REAL_FILES = [
    ("C:/Windows/System32/notepad.exe", "inbox", "notepad.exe"),
    ("C:/Windows/System32/calc.exe", "inbox", "calc.exe"),
    ("C:/Windows/System32/mspaint.exe", "inbox", "mspaint.exe"),
    ("C:/Windows/System32/mstsc.exe", "inbox", "mstsc.exe"),
    ("C:/Windows/System32/mmc.exe", "inbox", "mmc.exe"),
    ("C:/Windows/System32/dxdiag.exe", "inbox", "dxdiag.exe"),
    ("C:/Windows/System32/cmd.exe", "inbox", "cmd.exe"),
    ("C:/Program Files/Google/Chrome/Application/chrome.exe", "software", "chrome.exe"),
]

# PortableApps 风格的 zip：验证 zip 走标准库解析 appinfo.ini
PORTABLE = [
    ("inbox", "Krita Portable.zip", "KritaPortable", "Krita Portable", "5.2.6"),
    ("software", "InkscapePortable.zip", "InkscapePortable", "Inkscape Portable", "1.3.2"),
]


def _make_portable(mount: Path) -> list[tuple[str, str, int]]:
    made: list[tuple[str, str, int]] = []
    for folder, filename, app_dir, name, version in PORTABLE:
        target = mount / folder / filename
        ini = (
            "[AppInfo]\n"
            f"Name={name}\n"
            f"Version={version}\n"
            "\n"
            "[Version]\n"
            f"PackageVersion={version}\n"
        )
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(f"{app_dir}/App/AppInfo/appinfo.ini", ini)
            archive.writestr(f"{app_dir}/App/README.txt", f"{name} {version}\n便携版\n")
            archive.writestr(f"{app_dir}/App/{app_dir}.exe", b"MZ" + bytes(200))
        made.append((folder, filename, target.stat().st_size))
    return made


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8077")
    parser.add_argument("--mount", default=".demo/mount")
    args = parser.parse_args()

    mount = Path(args.mount)
    copied: list[tuple[str, str, int]] = []
    for source, folder, name in REAL_FILES:
        src = Path(source)
        if not src.exists():
            print(f"跳过（不存在）: {src}")
            continue
        target = mount / folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)
        copied.append((folder, name, src.stat().st_size))
    copied.extend(_make_portable(mount))
    print(f"准备 {len(copied)} 个文件 → {mount}")

    client = httpx.Client(base_url=f"{args.base}/api", timeout=60)
    login = client.post("/auth/login", json={"username": "admin", "password": "admin12345"})
    if login.status_code != 200:
        print("登录失败，请先初始化：", login.text)
        return 1
    client.headers["Authorization"] = f"Bearer {login.json()['token']}"

    client.post("/scan", json={"target": "inbox"})
    for source in client.get("/sources").json()["items"]:
        client.post("/scan", json={"target": "source_id", "source_id": source["id"]})

    for _ in range(60):
        pending = client.get("/jobs?status=pending&page_size=20").json()["items"]
        if not pending:
            break
        for job in pending:
            client.post(f"/jobs/{job['id']}/run")

    apps = client.get("/apps?page_size=200").json()["items"]
    print(f"\n识别结果（{len(apps)} 个应用）：")
    for app in sorted(apps, key=lambda item: item["name"]):
        icon = "有图标" if app.get("icon_path") else "无图标"
        print(
            f"  {app['name']:<36} 公司={app.get('developer') or '-':<24} "
            f"版本={app.get('latest_version_label') or '-':<16} {icon}"
        )
    no_icon = [app["name"] for app in apps if not app.get("icon_path")]
    if no_icon:
        print(f"\n无图标（这些 exe 本身没有图标资源）: {no_icon}")
    return 0


if __name__ == "__main__":
    sys.exit(main())