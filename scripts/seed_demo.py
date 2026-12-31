"""生成一套可演示的数据：文件 + 扫描 + 分组标签 + 整理 + 只读用户 + 分享。

用法（服务已启动）：
    python scripts/seed_demo.py --base http://127.0.0.1:8077 --mount .demo/mount
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

import httpx

FILES = [
    ("inbox", "JetBrains PyCharm 2024.3.1 win x64 setup.exe", 96),
    ("inbox", "Visual Studio Code 1.96.2 mac arm64.dmg", 120),
    ("inbox", "7-Zip 24.09 win x64.exe", 3),
    ("inbox", "Notion 4.2.0 win x64 Portable.exe", 88),
    ("inbox", "Figma 116.12 mac arm64.dmg", 74),
    ("inbox", "BCompare 5.0.4 win x64 破解版.exe", 12),
    ("inbox", "Everything 1.4.1.1026 win x86 setup.exe", 2),
    ("inbox", "OBS Studio 31.0.0 win x64 setup.exe", 140),
    ("inbox", "DBeaver 24.3.0 win x64 Portable.exe", 108),
    ("inbox", "Krita 5.2.6 mac arm64.dmg", 132),
    ("inbox", "VLC 3.0.21 android arm64.apk", 26),
    ("inbox", "Typora 1.9.5 win x64.exe", 92),
    ("software", "Postman 11.23.0 win x64.exe", 118),
    ("software", "Mozilla Firefox 133.0.3 win x64 setup.exe", 62),
    ("software", "OBS Studio 31.0.0 win x64 setup.exe", 140),
]

GROUPS = {
    "JetBrains PyCharm": "开发工具",
    "Visual Studio Code": "开发工具",
    "DBeaver": "开发工具",
    "Postman": "开发工具",
    "BCompare": "开发工具",
    "Figma": "设计工具",
    "Krita": "设计工具",
    "Notion": "效率办公",
    "Typora": "效率办公",
    "7-Zip": "系统工具",
    "Everything": "系统工具",
    "OBS Studio": "影音工具",
    "VLC": "影音工具",
    "Mozilla Firefox": "网络工具",
}

TAGS = {
    "JetBrains PyCharm": ["常用"],
    "Visual Studio Code": ["常用", "免费"],
    "7-Zip": ["必备"],
    "Figma": ["协作"],
    "OBS Studio": ["直播"],
}

ORGANIZE = [
    "JetBrains PyCharm", "Visual Studio Code", "7-Zip", "Figma",
    "Notion", "OBS Studio", "VLC", "Typora", "Krita",
]


def write_files(mount: Path) -> None:
    for folder, name, kb in FILES:
        directory = mount / folder
        directory.mkdir(parents=True, exist_ok=True)
        payload = (f"{name} | demo-binary\n".encode() * ((kb * 1024) // max(len(name) + 16, 1) + 1))[: kb * 1024]
        (directory / name).write_bytes(payload)
    source = mount / "inbox" / "7-Zip 24.09 win x64.exe"
    (mount / "inbox" / "7-Zip 24.09 win x64 (1).exe").write_bytes(source.read_bytes())
    print(f"写入 {len(FILES) + 1} 个演示文件 → {mount}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8077")
    parser.add_argument("--mount", default=".demo/mount")
    parser.add_argument("--user", default="admin")
    parser.add_argument("--password", default="admin12345")
    args = parser.parse_args()

    mount = Path(args.mount)
    write_files(mount)

    client = httpx.Client(base_url=f"{args.base}/api", timeout=60)
    status = client.get("/setup/status").json()
    if not status["initialized"]:
        response = client.post(
            "/setup",
            json={"username": args.user, "password": args.password, "source_path": ".", "source_name": "软件同步目录"},
        )
        response.raise_for_status()
        token = response.json()["token"]
    else:
        token = client.post("/auth/login", json={"username": args.user, "password": args.password}).json()["token"]
    client.headers["Authorization"] = f"Bearer {token}"
    print("登录成功")

    sources = client.get("/sources").json()["items"]
    source_id = sources[0]["id"] if sources else None
    client.post("/scan", json={"target": "inbox"})
    if source_id:
        client.post("/scan", json={"target": "source_id", "source_id": source_id})
    time.sleep(6)

    apps = client.get("/apps?page_size=100").json()["items"]
    for app in apps:
        group = next((value for key, value in GROUPS.items() if app["name"].startswith(key)), None)
        tags = next((value for key, value in TAGS.items() if app["name"].startswith(key)), [])
        if group or tags:
            client.patch(f"/apps/{app['id']}", json={"app_group": group, "tags": tags})
    print(f"{len(apps)} 个应用已分组打标")

    details = [client.get(f"/apps/{a['id']}").json() for a in client.get("/apps?page_size=100").json()["items"]]
    queued = 0
    for app in details:
        if any(app["name"].startswith(name) for name in ORGANIZE) and app["artifacts"]:
            if client.post(f"/artifacts/{app['artifacts'][0]['id']}/organize").status_code == 202:
                queued += 1
    time.sleep(7)
    print(f"{queued} 个产物已整理到 Z/")

    if not any(user["username"] == "family" for user in client.get("/users").json()["items"]):
        viewer = client.post(
            "/users",
            json={"username": "family", "password": "family12345", "role": "user", "permissions": {}},
        ).json()
        hidden = next((a for a in apps if "BCompare" in a["name"]), None)
        if hidden:
            client.put(f"/apps/{hidden['id']}/visibility/{viewer['id']}", json={"hidden": True})
        print("已创建只读用户 family（密码 family12345），并对其隐藏一个应用")

    shares = client.get("/shares").json()["items"]
    if not shares and details and details[0]["artifacts"]:
        share = client.post(
            "/shares",
            json={"artifact_id": details[0]["artifacts"][0]["id"], "password": "share123", "expires_hours": 168, "max_downloads": 5},
        ).json()
        print(f"分享：{args.base}/share/{share['token']}（口令 share123）")

    print("完成。账号：", args.user, "/", args.password)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())