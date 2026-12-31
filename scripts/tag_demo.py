"""给演示数据打「软件类型」标签（模拟 AI 结果，便于看筛选与卡片效果）。

真实环境里这一步由 AI 完成：应用详情 → 编辑 → 类型标签 → AI 建议。
这里用关键词规则代替，只为演示。

用法：python scripts/tag_demo.py --base http://127.0.0.1:8077
"""

from __future__ import annotations

import argparse

import httpx

# 关键词 → 类型标签，命中即打
RULES: list[tuple[tuple[str, ...], str]] = [
    (("cursor", "code", "jetbrains", "pycharm", "vscode", "sublime", "zed"), "开发工具"),
    (("kiro", "affine", "anytype", "notion", "obsidian", "logseq", "siyuan", "joplin"), "笔记"),
    (("termius", "shell", "terminal", "putty", "xshell", "mobaxterm"), "终端"),
    (("dbever", "navicat", "datagrip", "mysql", "sqlite"), "数据库"),
    (("postman", "apifox", "insomnia", "httpie"), "开发工具"),
    (("github", "gitlab", "gitkraken", "fork"), "开发工具"),
    (("downkyi", "idm", "motrix", "aria2", "qbittorrent", "transmission"), "下载器"),
    (("baidunetdisk", "aliyundrive", "clouddrive", "onedrive", "nextcloud"), "网盘"),
    (("chrome", "firefox", "edge", "brave", "safari", "chromium"), "浏览器"),
    (("vlc", "potplayer", "iina", "mpv", "avplay", "emby", "jellyfin"), "播放器"),
    (("music", "spotify", "netease", "qqmusic", "foobar", "iease"), "音乐"),
    (("obs", "bandicam", "obsstudio", "camtasia", "ffmpeg"), "录屏"),
    (("photos", "gallery", "album", "picasa", "xnview", "相册"), "相册"),
    (("krita", "inkscape", "figma", "photoshop", "illustrator", "gimp"), "设计"),
    (("blender", "creo", "caxa", "autocad", "freecad", "sketchup"), "3D"),
    (("wireshark", "fiddler", "charles", "tcpdump"), "抓包"),
    (("vpn", "wiresock", "wireguard", "openvpn", "clash", "mihomo", "v2ray"), "VPN"),
    (("transmit", "cyberduck", "filezilla", "mountainduck", "winscp"), "文件传输"),
    (("cleanmymac", "ccleaner", "cleaner", "uninstall", "卸载"), "清理工具"),
    (("7-zip", "winrar", "bandizip", "keka", "peazip"), "压缩解压"),
    (("everything", "listary", "total commander", "finder"), "文件管理"),
    (("transdroid", "transmission"), "下载器"),
    (("gym", "学习", "单词", "词典", "有道"), "教育"),
    (("market", "store", "apps"), "应用商店"),
    (("tv", "影院", "影视", "电视", "爆米花", "emby"), "影视"),
    (("shortcut", "popclip", "istat", "switcher", "totalfinder"), "系统优化"),
    (("remote", "rdp", "anydesk", "teamviewer", "向日葵"), "远程控制"),
    (("pdf", "reader", "calibre", "ebook"), "阅读器"),
    (("penpot", "canva", "scratch"), "设计"),
]

# 中文名与常见品类再补一批（真实环境由 AI 判断，这里只为演示好看）
RULES += [
    (("红白机", "忍者", "纪念碑", "街机", "game", "模拟器", "nes", "nes emulator"), "游戏"),
    (("爆米花", "短剧", "影院", "电视", "tvbox", "tv"), "影视"),
    (("物联", "iot", "智能家居", "home assistant"), "智能家居"),
    (("当贝", "市场", "store", "安智", "apkpure"), "应用商店"),
    (("输入法", "ime", "搜狗", "rime"), "输入法"),
    (("翻译", "translate", "词典", "dict"), "翻译"),
    (("截图", "snipaste", "shot"), "截图"),
    (("ocr", "扫描", "scan"), "OCR"),
]

FALLBACK = "其他软件"

# 类型标签 → 业务分类（App.app_group），给左侧「分类」索引用
GROUP_OF_TAG: dict[str, str] = {
    "开发工具": "开发工具",
    "笔记": "效率办公",
    "终端": "开发工具",
    "数据库": "开发工具",
    "抓包": "开发工具",
    "3D": "设计创作",
    "设计": "设计创作",
    "VPN": "网络工具",
    "下载器": "网络工具",
    "网盘": "网络工具",
    "浏览器": "网络工具",
    "文件传输": "网络工具",
    "远程控制": "网络工具",
    "播放器": "影音工具",
    "录屏": "影音工具",
    "影视": "影音工具",
    "音乐": "影音工具",
    "游戏": "影音工具",
    "清理工具": "系统工具",
    "系统优化": "系统工具",
    "压缩解压": "系统工具",
    "文件管理": "系统工具",
    "应用商店": "系统工具",
    "智能家居": "系统工具",
    "截图": "系统工具",
    "输入法": "效率办公",
    "翻译": "效率办公",
    "OCR": "效率办公",
    "阅读器": "效率办公",
}


def group_for(tags: list[str]) -> str:
    for tag in tags:
        if tag in GROUP_OF_TAG:
            return GROUP_OF_TAG[tag]
    return "其他软件"


def tags_for(name: str, developer: str | None) -> list[str]:
    haystack = f"{name} {developer or ''}".lower()
    hits: list[str] = []
    for keywords, tag in RULES:
        if any(word in haystack for word in keywords) and tag not in hits:
            hits.append(tag)
        if len(hits) >= 2:
            break
    return hits or [FALLBACK]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8077")
    parser.add_argument("--username", default="admin")
    parser.add_argument("--password", default="admin12345")
    args = parser.parse_args()

    client = httpx.Client(base_url=f"{args.base}/api", timeout=60)
    token = client.post(
        "/auth/login", json={"username": args.username, "password": args.password}
    ).json()["token"]
    client.headers["Authorization"] = f"Bearer {token}"

    apps = client.get("/apps?page_size=200").json()["items"]
    tagged = 0
    for app in apps:
        tags = tags_for(app["name"], app["developer"])
        group = group_for(tags)
        if app.get("tags") == tags and app.get("app_group") == group:
            continue
        client.patch(f"/apps/{app['id']}", json={"tags": tags, "app_group": group})
        tagged += 1
    print(f"已为 {tagged}/{len(apps)} 个应用打标签")
    summary = client.get("/tags").json()["items"]
    print([(item["name"], item["count"]) for item in summary[:12]])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())