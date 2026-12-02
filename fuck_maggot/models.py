"""数据结构：Author / Item。

import 进来的东西无论原始形状多脏，都先过这两层归一化，
下游（分类、存储、执行）只认这两个类型。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from . import platforms
from .util import iso, parse_dt, short_hash


def _i(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


@dataclass
class Author:
    id: str = ""
    screen_name: str = ""
    name: str = ""
    followers: int = 0
    following: int = 0
    tweets: int = 0
    created_at: datetime | None = None
    verified: bool = False
    protected: bool = False
    default_avatar: bool = False
    bio: str = ""
    avatar: str = ""

    @classmethod
    def from_dict(cls, data: dict | None) -> "Author":
        d = data or {}
        uid = (
            d.get("id_str")
            or d.get("id")
            or d.get("user_id")
            or d.get("rest_id")
            or d.get("userId")
            or ""
        )
        sn = d.get("screen_name") or d.get("username") or d.get("handle") or d.get("userName") or ""
        img = d.get("profile_image_url_https") or d.get("profile_image_url") or d.get("avatar") or ""
        return cls(
            id=str(uid),
            screen_name=str(sn).lstrip("@"),
            name=str(d.get("name") or d.get("display_name") or ""),
            followers=_i(d.get("followers_count")),
            following=_i(d.get("friends_count") or d.get("following_count")),
            tweets=_i(d.get("statuses_count") or d.get("tweet_count")),
            created_at=parse_dt(d.get("created_at") or d.get("account_created_at")),
            verified=bool(
                d.get("verified") or d.get("is_blue_verified") or d.get("verified_type") or False
            ),
            protected=bool(d.get("protected")),
            default_avatar="default_profile" in str(img) or bool(d.get("default_profile_image")),
            bio=str(d.get("description") or d.get("bio") or ""),
            avatar="" if "default_profile" in str(img) else str(img),
        )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "screen_name": self.screen_name,
            "name": self.name,
            "followers": self.followers,
            "following": self.following,
            "tweets": self.tweets,
            "created_at": iso(self.created_at),
            "verified": self.verified,
            "protected": self.protected,
            "default_avatar": self.default_avatar,
            "bio": self.bio,
        }

    @property
    def handle(self) -> str:
        return f"@{self.screen_name}" if self.screen_name else f"(id:{self.id or '?'})"


@dataclass
class Item:
    """一条待裁决的内容：回复、@、引用、DM 都走这个结构。"""

    id: str = ""
    kind: str = "reply"
    author: Author = field(default_factory=Author)
    text: str = ""
    created_at: datetime | None = None
    url: str = ""
    in_reply_to: str = ""
    reply_to: str = ""
    lang: str = ""
    platform: str = "x"
    raw: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict | None, *, kind: str | None = None) -> "Item":
        d = data or {}
        # 作者可能在 author / user 字段里，也可能直接摊在顶层（TSV、手写 JSON 都这样）
        author_raw = d.get("author") or d.get("user") or d.get("screenUser")
        if isinstance(author_raw, str):
            author = Author(screen_name=author_raw.lstrip("@"))
        elif isinstance(author_raw, dict):
            author = Author.from_dict(author_raw)
        else:
            # 扁平格式：只捞作者相关字段，别把推文自己的 id 当成作者 id
            author = Author.from_dict(
                {
                    "screen_name": d.get("screen_name") or d.get("username") or d.get("handle"),
                    "name": d.get("name") or d.get("display_name"),
                    "followers_count": d.get("followers_count"),
                    "friends_count": d.get("friends_count") or d.get("following_count"),
                    "statuses_count": d.get("statuses_count"),
                    "created_at": d.get("author_created_at") or d.get("account_created_at"),
                    "description": d.get("bio") or d.get("description"),
                    "profile_image_url_https": d.get("profile_image_url_https"),
                }
            )
        text = (
            d.get("text")
            or d.get("full_text")
            or d.get("content")
            or d.get("body")
            or ""
        )
        item_id = d.get("id_str") or d.get("id") or d.get("tweet_id") or d.get("rest_id") or ""
        url = d.get("url") or d.get("permalink") or d.get("link") or ""
        platform = platforms.normalize(d.get("platform") or d.get("site") or "")
        if not d.get("platform") and not d.get("site"):
            platform = platforms.guess_from_url(url)
        if not url and author.screen_name and item_id and platform == "x":
            url = f"https://x.com/{author.screen_name}/status/{item_id}"
        return cls(
            id=str(item_id),
            kind=kind or d.get("kind") or d.get("type") or "reply",
            author=author,
            text=str(text),
            created_at=parse_dt(d.get("created_at") or d.get("time") or d.get("date")),
            url=str(url),
            in_reply_to=str(d.get("in_reply_to_status_id_str") or d.get("in_reply_to") or ""),
            reply_to=str(d.get("reply_to") or d.get("replying_to") or d.get("reply_to_handles") or ""),
            lang=str(d.get("lang") or ""),
            platform=platform,
            raw=d.get("raw") or d,
        )

    @property
    def key(self) -> str:
        """去重主键。

        推特沿用裸 id（老库里的记录不能动）；其它平台加 `bilibili:` 前缀，
        否则 B 站的 rpid 和推文 id 都是数字，早晚撞在一起。
        """
        if self.id:
            base = self.id
        else:
            base = short_hash(f"{self.author.id}|{self.author.screen_name}|{self.text}")
        return base if self.platform == "x" else f"{self.platform}:{base}"

    def to_row(self) -> dict:
        return {
            "id": self.key,
            "kind": self.kind,
            "author_id": self.author.id or self.author.screen_name,
            "screen_name": self.author.screen_name,
            "text": self.text,
            "created_at": iso(self.created_at),
            "url": self.url,
            "reply_to": self.reply_to,
            "lang": self.lang,
            "platform": self.platform,
        }
