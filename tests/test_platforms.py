"""多平台：推特 + B站。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fuck_maggot import platforms
from fuck_maggot.config import load_config
from fuck_maggot.gui import _payload, collect_items
from fuck_maggot.lexicon import parse_entries
from fuck_maggot.models import Author, Item
from fuck_maggot.store import Store


class PlatformTests(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(platforms.normalize("bilibili"), "bilibili")
        self.assertEqual(platforms.normalize("B站"), "bilibili")
        self.assertEqual(platforms.normalize("BILI"), "bilibili")
        self.assertEqual(platforms.normalize("twitter"), "x")
        self.assertEqual(platforms.normalize(""), "x")
        self.assertEqual(platforms.normalize("weibo"), "x")  # 认不出来当推特

    def test_guess_from_url(self):
        self.assertEqual(
            platforms.guess_from_url("https://www.bilibili.com/video/BV1xx"), "bilibili"
        )
        self.assertEqual(platforms.guess_from_url("https://b23.tv/abc"), "bilibili")
        self.assertEqual(platforms.guess_from_url("https://x.com/a/status/1"), "x")

    def test_author_url_per_platform(self):
        self.assertEqual(
            platforms.author_url("x", Author(id="1", screen_name="bob")), "https://x.com/bob"
        )
        self.assertEqual(
            platforms.author_url("bilibili", Author(id="9527", screen_name="9527")),
            "https://space.bilibili.com/9527",
        )
        # B 站 uid 不是数字就拼不出来
        self.assertEqual(platforms.author_url("bilibili", Author(screen_name="中文名")), "")

    def test_item_platform_and_key(self):
        x = Item.from_dict({"id": "111", "text": "hi", "author": {"screen_name": "a"}})
        self.assertEqual((x.platform, x.key), ("x", "111"))
        b = Item.from_dict({"id": "222", "text": "yo", "platform": "bilibili"})
        self.assertEqual((b.platform, b.key), ("bilibili", "bilibili:222"))
        # 只给 URL 也能认出平台
        c = Item.from_dict({"id": "333", "url": "https://www.bilibili.com/video/BV1xx"})
        self.assertEqual(c.platform, "bilibili")

    def test_key_does_not_collide_across_platforms(self):
        """B 站的 rpid 和推文 id 都是数字，不能撞在一起。"""
        x = Item(id="999", text="x", author=Author(screen_name="a"))
        b = Item(id="999", text="b", platform="bilibili", author=Author(name="b"))
        self.assertNotEqual(x.key, b.key)


class StorePlatformTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = load_config(self.tmp.name)
        self.store = Store(self.cfg.db_path)
        self.store.init()
        self.store.add_item(
            Item(
                id="t1",
                text="跨畜 就是该 阉了",
                author=Author(id="u1", screen_name="bad_guy", name="坏人"),
                url="https://x.com/bad_guy/status/1900000000000000001",
            )
        )
        self.store.add_item(
            Item(
                id="b1",
                platform="bilibili",
                text="这种跨畜就该去死",
                author=Author(id="9527", screen_name="9527", name="B站用户"),
                url="https://www.bilibili.com/video/BV1xx#reply1900000001",
            )
        )

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_platform_column_roundtrip(self):
        rows = {r["id"]: r["platform"] for r in self.store.browse()}
        self.assertEqual(rows["t1"], "x")
        self.assertEqual(rows["bilibili:b1"], "bilibili")

    def test_browse_filters_by_platform(self):
        self.assertEqual([r["id"] for r in self.store.browse(platform="x")], ["t1"])
        self.assertEqual(
            [r["id"] for r in self.store.browse(platform="bilibili")], ["bilibili:b1"]
        )
        self.assertEqual(len(self.store.browse()), 2)

    def test_payload_has_platform_fields(self):
        entries, _ = parse_entries([])
        rows = {r["id"]: r for r in self.store.browse()}
        tz = __import__("zoneinfo").ZoneInfo("Asia/Shanghai")
        x = _payload(rows["t1"], entries, "", tz)
        b = _payload(rows["bilibili:b1"], entries, "", tz)
        self.assertEqual(x["platform"], "x")
        self.assertEqual(x["platform_label"], "推特")
        self.assertEqual(x["author_url"], "https://x.com/bad_guy")
        self.assertEqual(b["platform"], "bilibili")
        self.assertEqual(b["platform_label"], "B站")
        self.assertEqual(b["author_url"], "https://space.bilibili.com/9527")

    def test_collect_items_can_filter(self):
        entries, _ = parse_entries([])
        tz = __import__("zoneinfo").ZoneInfo("Asia/Shanghai")
        only_x = collect_items(self.cfg, entries, "pending", "", tz, "score", "x")
        only_b = collect_items(self.cfg, entries, "pending", "", tz, "score", "bilibili")
        self.assertEqual([p["platform"] for p in only_x], ["x"])
        self.assertEqual([p["platform"] for p in only_b], ["bilibili"])


if __name__ == "__main__":
    unittest.main()
