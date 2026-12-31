"""应用分类（app_group）与类型标签（Tag）的词表。

AI 识别会用这两张词表约束输出，编辑资料的下拉也优先列出这里，
保证同一类东西不会一半叫「下载工具」一半叫「下载器」。
词表只是「推荐值」，用户与 AI 都可以给出词表之外的新词。
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import App, Tag

# 12 个互斥的业务分类：AI 只挑最契合的一个
APP_CATEGORIES: tuple[str, ...] = (
    "开发工具",
    "效率办公",
    "设计创作",
    "影音播放",
    "图像处理",
    "网络工具",
    "系统工具",
    "安全隐私",
    "游戏娱乐",
    "学习教育",
    "社交通讯",
    "其他",
)

# 类型标签：描述「这是什么功能的软件」，AI 至多给 3 个
APP_TAGS: tuple[str, ...] = (
    "下载器",
    "网盘",
    "浏览器",
    "VPN",
    "代理",
    "远程控制",
    "抓包",
    "终端",
    "数据库",
    "版本控制",
    "API 调试",
    "笔记",
    "思维导图",
    "待办清单",
    "邮件客户端",
    "即时通讯",
    "RSS",
    "阅读器",
    "电子书",
    "词典翻译",
    "输入法",
    "截图",
    "录屏",
    "直播",
    "视频播放",
    "视频编辑",
    "音频编辑",
    "音频播放",
    "视频转码",
    "字幕",
    "图库",
    "图片编辑",
    "看图",
    "绘画",
    "3D",
    "CAD",
    "矢量图",
    "办公套件",
    "PDF",
    "字体",
    "压缩解压",
    "卸载器",
    "清理工具",
    "系统优化",
    "驱动管理",
    "磁盘工具",
    "分区管理",
    "备份同步",
    "文件管理",
    "密码管理",
    "加密",
    "杀毒",
    "防火墙",
    "硬件检测",
    "虚拟机",
    "容器",
    "应用商店",
    "游戏",
    "模拟器",
    "OCR",
    "语音识别",
    "播放器",
)

MAX_TAGS = 3


def clean(value: str | None, *, limit: int = 16) -> str | None:
    if not value:
        return None
    text = " ".join(str(value).split())[:limit].strip()
    return text or None


def clean_tags(values: list[str] | None, *, limit: int = MAX_TAGS) -> list[str]:
    result: list[str] = []
    for item in values or []:
        name = clean(item)
        if name and name not in result:
            result.append(name)
        if len(result) >= limit:
            break
    return result


def known_categories(session: Session) -> list[str]:
    """词表 + 库里已经在用的分类（去重，词表在前）。"""
    used = session.execute(
        select(func.distinct(App.app_group)).where(App.app_group.is_not(None), App.app_group != "")
    ).scalars().all()
    ordered = list(APP_CATEGORIES)
    for name in sorted(used):
        if name not in ordered:
            ordered.append(name)
    return ordered


def known_tags(session: Session) -> list[str]:
    used = session.execute(select(Tag.name).order_by(Tag.name)).scalars().all()
    ordered: list[str] = []
    for name in APP_TAGS:
        if name not in ordered:
            ordered.append(name)
    for name in used:
        if name and name not in ordered:
            ordered.append(name)
    return ordered


def known_developers(session: Session) -> list[str]:
    rows = session.execute(
        select(App.developer, func.count(App.id))
        .where(App.developer.is_not(None), App.developer != "")
        .group_by(App.developer)
        .order_by(func.count(App.id).desc(), App.developer.asc())
    ).all()
    return [row[0] for row in rows if row[0]]