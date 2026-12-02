"""平台差异集中在这里：标签、颜色、作者主页地址、链接是否可打开。

加一个平台只改这个文件 + store 的一个列，界面和采集器都读这里的表。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # 只为了类型标注，避免和 models 循环 import
    from .models import Author

# 平台 id -> 展示信息
PLATFORMS: dict[str, dict] = {
    "x": {
        "label": "推特",
        "short": "𝕏",
        "color": "#7fb2ff",
        "bg": "rgba(59,130,246,.16)",
        "home": "https://x.com/{screen_name}",
        # 浏览器扩展在这些源上跑，往 127.0.0.1 发请求是跨域，
        # 服务端必须按 Origin 放行 —— 少一个源，那个平台上就「连不上软件」。
        "origins": (
            "https://x.com",
            "https://www.x.com",
            "https://mobile.x.com",
            "https://twitter.com",
            "https://mobile.twitter.com",
        ),
    },
    "bilibili": {
        "label": "B站",
        "short": "B",
        "color": "#ff9ec4",
        "bg": "rgba(251,114,153,.16)",
        "home": "https://space.bilibili.com/{author_id}",
        "origins": (
            "https://www.bilibili.com",
            "https://bilibili.com",
            "https://m.bilibili.com",
            "https://space.bilibili.com",
            "https://t.bilibili.com",
        ),
    },
}

DEFAULT_PLATFORM = "x"
KNOWN = tuple(PLATFORMS)


def allowed_origins() -> tuple[str, ...]:
    """所有平台允许的 Origin（服务端 CORS / 来源判定都用这一份）。"""
    out: list[str] = []
    for meta in PLATFORMS.values():
        for origin in meta.get("origins", ()):
            if origin not in out:
                out.append(origin)
    return tuple(out)


def normalize(value: str | None) -> str:
    """任何写法都收敛成已知平台 id；认不出来的一律当推特。"""
    raw = (value or "").strip().lower()
    if raw in ("bilibili", "bili", "b站", "哔哩哔哩"):
        return "bilibili"
    if raw in ("x", "twitter", "推特", "tweet"):
        return "x"
    return DEFAULT_PLATFORM


def guess_from_url(url: str) -> str:
    low = (url or "").lower()
    if "bilibili.com" in low or "b23.tv" in low or "bili2233" in low:
        return "bilibili"
    return DEFAULT_PLATFORM


def info(platform: str | None) -> dict:
    return PLATFORMS.get(normalize(platform), PLATFORMS[DEFAULT_PLATFORM])


def label(platform: str | None) -> str:
    return info(platform)["label"]


def author_url(platform: str | None, author: Author) -> str:
    """作者主页。拼不出来就返回空（界面会隐藏「作者」按钮）。"""
    template = info(platform)["home"]
    if "bilibili" in template:
        if author.id and author.id.isdigit():
            return template.format(author_id=author.id)
        return ""
    if author.screen_name:
        return template.format(screen_name=author.screen_name)
    return ""
