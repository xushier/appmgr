"""给已有应用生成图标（演示用）。

设计上图标来自 exe 资源；本机没有真实安装包，这里用 Pillow 生成一组
色彩区分度高的图标，写入 /data/icons 并回填 apps.icon_path。
这样前端的“从图标取色”就有真实颜色可采样。

用法：python scripts/make_icons.py --base http://127.0.0.1:8077
"""

from __future__ import annotations

import argparse
import hashlib
import math
from pathlib import Path

import httpx
from PIL import Image, ImageDraw

# 按应用名映射一组有辨识度的主色（H, S, L）
PALETTE = {
    "JetBrains PyCharm": (160, 55, 42),
    "Visual Studio Code": (205, 78, 52),
    "7-Zip": (35, 80, 50),
    "Notion": (0, 0, 30),
    "Figma": (280, 62, 55),
    "BCompare": (12, 72, 50),
    "DBeaver": (25, 60, 46),
    "Everything": (48, 90, 50),
    "Krita": (200, 65, 50),
    "Mozilla Firefox": (22, 88, 52),
    "OBS Studio": (250, 45, 45),
    "Typora": (215, 20, 40),
    "VLC": (18, 85, 48),
    "Postman": (18, 82, 50),
    "FileZilla": (200, 60, 48),
    "Git": (12, 80, 50),
}


def hsl_to_rgb(h: float, s: float, l: float) -> tuple[int, int, int]:
    s /= 100
    l /= 100
    c = (1 - abs(2 * l - 1)) * s
    x = c * (1 - abs((h / 60) % 2 - 1))
    m = l - c / 2
    if h < 60:
        r, g, b = c, x, 0
    elif h < 120:
        r, g, b = x, c, 0
    elif h < 180:
        r, g, b = 0, c, x
    elif h < 240:
        r, g, b = 0, x, c
    elif h < 300:
        r, g, b = x, 0, c
    else:
        r, g, b = c, 0, x
    return (int((r + m) * 255), int((g + m) * 255), int((b + m) * 255))


def draw_icon(name: str, size: int = 256) -> Image.Image:
    hue, sat, light = PALETTE.get(name, (int(hashlib.md5(name.encode()).hexdigest()[:4], 16) % 360, 58, 50))
    top = hsl_to_rgb(hue, min(sat + 12, 92), min(light + 16, 62))
    bottom = hsl_to_rgb((hue + 26) % 360, sat, max(light - 12, 24))

    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    # 垂直渐变
    gradient = Image.new("RGB", (1, size))
    for y in range(size):
        t = y / (size - 1)
        gradient.putpixel(
            (0, y),
            (
                int(top[0] + (bottom[0] - top[0]) * t),
                int(top[1] + (bottom[1] - top[1]) * t),
                int(top[2] + (bottom[2] - top[2]) * t),
            ),
        )
    gradient = gradient.resize((size, size))

    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size - 1, size - 1], radius=56, fill=255)
    image.paste(gradient, (0, 0), mask)

    draw = ImageDraw.Draw(image, "RGBA")
    # 顶部高光
    draw.ellipse([-size * 0.35, -size * 0.55, size * 0.95, size * 0.28], fill=(255, 255, 255, 26))

    # 与名字哈希相关的几何图形，保证每个图标可区分
    seed = int(hashlib.md5(name.encode()).hexdigest()[:6], 16)
    shape = seed % 3
    cx, cy, r = size * 0.5, size * 0.52, size * 0.21
    if shape == 0:
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(255, 255, 255, 232))
        draw.ellipse([cx - r * 0.45, cy - r * 0.45, cx + r * 0.45, cy + r * 0.45], fill=(*bottom, 240))
    elif shape == 1:
        draw.rounded_rectangle([cx - r, cy - r, cx + r, cy + r], radius=int(r * 0.42), fill=(255, 255, 255, 232))
        draw.rounded_rectangle(
            [cx - r * 0.42, cy - r * 0.42, cx + r * 0.42, cy + r * 0.42],
            radius=int(r * 0.22),
            fill=(*top, 245),
        )
    else:
        points = [
            (cx + math.cos(math.radians(90 + i * 120)) * r * 1.15, cy - math.sin(math.radians(90 + i * 120)) * r * 1.15)
            for i in range(3)
        ]
        draw.polygon(points, fill=(255, 255, 255, 230))
        draw.polygon(
            [(cx + (x - cx) * 0.45, cy + (y - cy) * 0.45) for x, y in points],
            fill=(*bottom, 235),
        )

    return image


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8077")
    parser.add_argument("--user", default="admin")
    parser.add_argument("--password", default="admin12345")
    parser.add_argument("--icons", default=".demo/data/icons", help="icons 目录（容器内 /data/icons）")
    args = parser.parse_args()

    icons_dir = Path(args.icons).resolve()
    icons_dir.mkdir(parents=True, exist_ok=True)

    client = httpx.Client(base_url=f"{args.base}/api", timeout=30)
    token = client.post("/auth/login", json={"username": args.user, "password": args.password}).json()["token"]
    client.headers["Authorization"] = f"Bearer {token}"

    apps = client.get("/apps?page_size=200").json()["items"]
    print(f"应用 {len(apps)} 个 → 图标目录 {icons_dir}")

    written = []
    for app in apps:
        image = draw_icon(app["name"])
        rel = f"{app['id']}/{hashlib.md5(app['name'].encode()).hexdigest()[:12]}.png"
        target = icons_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        image.save(target)
        written.append((app["name"], rel))

    # 直接改库（演示脚本，避开没有 icon 上传接口的问题）
    import sqlite3

    db = Path(args.icons).resolve().parent / "db" / "appmanager.db"
    conn = sqlite3.connect(db)
    for name, rel in written:
        conn.execute("UPDATE apps SET icon_path = ? WHERE name = ?", (rel, name))
    conn.commit()
    conn.close()
    print("已回填 icon_path：", ", ".join(name for name, _ in written))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())