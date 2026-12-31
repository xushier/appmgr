"""把一个真实目录挂到演示库里（硬链接，绝不复制/移动到源目录）。

硬链接让同一个 inode 出现在两处：扫描、整理、改名都只动演示目录里的那条链接，
原始文件一个字节都不会被改。跨卷时才退化成复制。

用法：python scripts/seed_dir.py 测试文件 --base http://127.0.0.1:8077
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

import httpx

SUPPORTED = {
    "exe", "msi", "zip", "7z", "rar", "tar", "gz", "xz", "iso", "dmg", "pkg",
    "apk", "apks", "deb", "rpm", "fpk",
}


def link_or_copy(source: Path, target: Path) -> str:
    if target.exists():
        return "exists"
    try:
        os.link(source, target)
        return "hardlink"
    except OSError:
        shutil.copy2(source, target)
        return "copy"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("directory")
    parser.add_argument("--base", default="http://127.0.0.1:8077")
    parser.add_argument("--mount", default=".demo/mount")
    parser.add_argument("--target-dir", default="software")
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    root = Path(args.directory)
    if not root.is_dir():
        print(f"目录不存在: {root}")
        return 1

    dest = Path(args.mount) / args.target_dir
    dest.mkdir(parents=True, exist_ok=True)

    files = sorted(
        (item for item in root.rglob("*") if item.is_file() and item.suffix.lstrip(".").lower() in SUPPORTED),
        key=lambda item: item.name.lower(),
    )
    if args.limit:
        files = files[: args.limit]

    modes: dict[str, int] = {}
    for source in files:
        mode = link_or_copy(source, dest / source.name)
        modes[mode] = modes.get(mode, 0) + 1
    print(f"挂载 {len(files)} 个文件 → {dest}  {modes}")

    client = httpx.Client(base_url=f"{args.base}/api", timeout=120)
    login = client.post("/auth/login", json={"username": "admin", "password": "admin12345"})
    if login.status_code != 200:
        print("登录失败，请先初始化：", login.text)
        return 1
    client.headers["Authorization"] = f"Bearer {login.json()['token']}"

    client.post("/scan", json={"target": "source_id", "source_id": 1})
    for _ in range(400):
        pending = client.get("/jobs?status=pending&page_size=20").json()["items"]
        if not pending:
            break
        for job in pending:
            client.post(f"/jobs/{job['id']}/run")

    stats = client.get("/apps/stats").json()
    apps = client.get("/apps?page_size=200").json()["items"]
    print(f"\n入库 {stats['apps']} 个应用 / {stats['artifacts']} 个产物，占用 {stats['total_size'] / 1024 / 1024:.1f} MB")
    named = sum(1 for app in apps if app["name"])
    versioned = sum(1 for app in apps if app["latest_version_label"])
    iconed = sum(1 for app in apps if app["icon_path"])
    print(f"有名字 {named}｜有版本 {versioned}｜有图标 {iconed}")
    return 0


if __name__ == "__main__":
    sys.exit(main())