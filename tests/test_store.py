import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from fuck_maggot.classify import Verdict
from fuck_maggot.models import Author, Item
from fuck_maggot.store import Store


def make_item(item_id="1", uid="u1", text="hi", screen_name=None, created_at=None):
    return Item(
        id=item_id,
        text=text,
        author=Author(id=uid, screen_name=screen_name or uid, followers=10, following=20),
        created_at=created_at,
    )


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "t.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_add_and_dedupe(self):
        self.assertTrue(self.store.add_item(make_item()))
        self.assertFalse(self.store.add_item(make_item()))
        self.assertEqual(self.store.stats()["items"], 1)

    def test_accounts_created(self):
        self.store.add_item(make_item(uid="u9", screen_name="nine"))
        account = self.store.account("u9")
        self.assertIsNotNone(account)
        self.assertEqual(account["screen_name"], "nine")

    def test_save_verdict_and_queue(self):
        self.store.add_item(make_item())
        self.store.save_verdict(
            Verdict(item_id="1", score=7.0, harassment=7.0, suggested="block",
                    categories=["slur"], opinion_only=False)
        )
        rows = self.store.queue(2.0)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["suggested"], "block")
        self.assertEqual(rows[0]["score"], 7.0)

    def test_queue_respects_threshold(self):
        self.store.add_item(make_item())
        self.store.save_verdict(Verdict(item_id="1", score=1.0, suggested="ignore"))
        self.assertEqual(len(self.store.queue(2.0)), 0)
        self.assertEqual(len(self.store.queue(0.0)), 1)

    def test_ignored_items_leave_queue(self):
        self.store.add_item(make_item())
        self.store.save_verdict(Verdict(item_id="1", score=5.0, suggested="review"))
        self.assertEqual(len(self.store.queue(0.0)), 1)
        self.store.set_item_status("1", "ignored")
        self.assertEqual(len(self.store.queue(0.0)), 0)

    def test_kept_items_stay_in_queue(self):
        self.store.add_item(make_item())
        self.store.save_verdict(Verdict(item_id="1", score=5.0, suggested="review"))
        self.store.set_item_status("1", "kept")
        self.assertEqual(len(self.store.queue(0.0)), 1)

    def test_prior_hostile_counts_only_scored(self):
        self.store.add_item(make_item(item_id="a"))
        self.store.add_item(make_item(item_id="b"))
        self.store.add_item(make_item(item_id="c"))
        self.store.save_verdict(Verdict(item_id="a", score=4.0, harassment=4.0, suggested="review"))
        self.store.save_verdict(Verdict(item_id="b", score=1.0, harassment=1.0, suggested="ignore"))
        self.assertEqual(self.store.prior_hostile("u1"), 1)
        self.assertEqual(self.store.prior_hostile("u1", exclude="a"), 0)

    def test_prior_hostile_only_counts_earlier_items(self):
        early = datetime(2026, 11, 29, 1, 0, tzinfo=timezone.utc)
        late = datetime(2026, 11, 29, 2, 0, tzinfo=timezone.utc)
        self.store.add_item(make_item(item_id="early", created_at=early))
        self.store.add_item(make_item(item_id="late", created_at=late))
        self.store.save_verdict(
            Verdict(item_id="late", score=5.0, harassment=5.0, suggested="review")
        )
        # 早的那条不该看到晚的
        self.assertEqual(
            self.store.prior_hostile("u1", exclude="early", before="2026-11-29T01:00:00+00:00"), 0
        )
        self.store.save_verdict(
            Verdict(item_id="early", score=5.0, harassment=5.0, suggested="review")
        )
        self.assertEqual(
            self.store.prior_hostile("u1", exclude="late", before="2026-11-29T02:00:00+00:00"), 1
        )

    def test_best_item(self):
        self.store.add_item(make_item(item_id="low"))
        self.store.add_item(make_item(item_id="high"))
        self.store.save_verdict(Verdict(item_id="low", score=1.0, harassment=1.0))
        self.store.save_verdict(Verdict(item_id="high", score=9.0, harassment=9.0))
        self.assertEqual(self.store.best_item("u1")["id"], "high")

    def test_find_account(self):
        self.store.add_item(make_item(uid="42", screen_name="fortytwo"))
        self.assertIsNotNone(self.store.find_account("@fortytwo"))
        self.assertIsNotNone(self.store.find_account("42"))
        self.assertIsNone(self.store.find_account("nobody"))

    def test_archive_and_restore(self):
        self.store.add_item(make_item())
        self.store.save_verdict(
            Verdict(item_id="1", score=7.0, harassment=7.0, suggested="block")
        )
        self.assertTrue(self.store.delete_item("1"))
        self.assertIsNone(self.store.item("1"))
        self.assertTrue(self.store.is_deleted("1"))
        self.assertEqual(len(self.store.archived_list()), 1)

        self.assertTrue(self.store.restore_item("1"))
        row = self.store.item("1")
        self.assertIsNotNone(row)
        self.assertEqual(row["score"], 7.0)
        self.assertEqual(row["status"], "new")
        self.assertFalse(self.store.is_deleted("1"))
        self.assertEqual(len(self.store.archived_list()), 0)

    def test_ignore_safe_skips_locked(self):
        self.store.add_item(make_item(item_id="a"))
        self.store.add_item(make_item(item_id="b"))
        self.store.save_verdict(Verdict(item_id="a", score=0.0, suggested="ignore"))
        self.store.save_verdict(
            Verdict(item_id="b", score=3.0, harassment=3.0, suggested="review", locked=True)
        )
        self.assertEqual(self.store.count_ignorable(), 1)
        self.assertEqual(self.store.ignore_safe(), 1)
        self.assertIsNotNone(self.store.item("b"))

    def test_account_avatar_roundtrip(self):
        self.store.add_item(
            Item(
                id="av1",
                text="x",
                author=Author(
                    id="u9", screen_name="nine", name="九号",
                    avatar="https://pbs.twimg.com/profile_images/1/a.jpg",
                ),
            )
        )
        row = self.store.conn.execute(
            "SELECT name, avatar FROM accounts WHERE user_id = 'u9'"
        ).fetchone()
        self.assertEqual(row["name"], "九号")
        self.assertIn("profile_images", row["avatar"])
        listed = self.store.classifiable()
        self.assertEqual(listed[0]["a_name"], "九号")
        self.assertIn("profile_images", listed[0]["a_avatar"])

    def test_empty_avatar_does_not_clear_existing(self):
        self.store.add_item(
            Item(id="a", text="x", author=Author(id="u8", screen_name="h", avatar="http://x/a.jpg"))
        )
        self.store.add_item(
            Item(id="b", text="y", author=Author(id="u8", screen_name="h", avatar=""))
        )
        row = self.store.conn.execute(
            "SELECT avatar FROM accounts WHERE user_id = 'u8'"
        ).fetchone()
        self.assertEqual(row["avatar"], "http://x/a.jpg")

    def test_bogus_level_icon_avatar_is_purged(self):
        """旧版扩展把 B 站等级图标当头像存了，重开库时要把这种脏数据清掉。"""
        good = "https://i2.hdslb.com/bfs/face/abc.jpg@160w_160h_1c"
        bad = "https://i0.hdslb.com/bfs/seed/jinkela/short/webui/user-profile/img/level_6.svg"
        for uid, avatar in (("u_good", good), ("u_bad", bad)):
            self.store.add_item(
                Item(id=uid, text="x", author=Author(id=uid, screen_name=uid, avatar=avatar))
            )
        self.store.close()
        # 重新打开 = 软件下次启动，迁移会跑一遍
        self.store = Store(Path(self.tmp.name) / "t.db")
        rows = {
            r["user_id"]: r["avatar"]
            for r in self.store.conn.execute("SELECT user_id, avatar FROM accounts")
        }
        self.assertEqual(rows["u_good"], good)
        self.assertEqual(rows["u_bad"], "")

    def test_bili_url_is_cleaned_and_gets_reply_anchor(self):
        """B 站链接：去掉 spm_id_from 那些参数，主键是 rpid 的补 #reply。"""
        self.store.add_item(
            Item(
                id="321942584897",
                text="一条评论",
                platform="bilibili",
                url="https://www.bilibili.com/video/BV1v9ykzGEx2/?spm_id_from=333.337&vd_source=abc",
                author=Author(id="123", screen_name="123"),
            )
        )
        self.store.close()
        self.store = Store(Path(self.tmp.name) / "t.db")
        row = self.store.item("bilibili:321942584897")
        self.assertEqual(
            row["url"],
            "https://www.bilibili.com/video/BV1v9ykzGEx2/#reply321942584897",
        )

    def test_hash_item_upgrades_to_rpid_instead_of_duplicating(self):
        """老数据只有正文哈希主键；再采到同一条（现在有 rpid）就地升级，不多一条。"""
        old = Item(
            id="h63bc2e01",
            text="有内海，有海峡，是罗马",
            platform="bilibili",
            url="https://www.bilibili.com/video/BV1ER1XzLEWP/",
            author=Author(id="662281422", screen_name="662281422"),
        )
        self.store.add_item(old)
        self.assertEqual(self.store.item("bilibili:h63bc2e01")["text"], old.text)

        fresh = Item(
            id="325614671856",
            text="有内海，有海峡，是罗马",
            platform="bilibili",
            url="https://www.bilibili.com/video/BV1ER1XzLEWP/#reply325614671856",
            author=Author(id="662281422", screen_name="662281422"),
        )
        self.assertFalse(self.store.add_item(fresh))  # 不是新条目
        self.assertIsNone(self.store.item("bilibili:h63bc2e01"))  # 老主键没了
        upgraded = self.store.item("bilibili:325614671856")
        self.assertIsNotNone(upgraded)
        self.assertIn("#reply325614671856", upgraded["url"])

    def test_hash_item_upgrades_even_with_reply_prefix(self):
        """老版本会把「回复 @某人 :」算进正文，新版本去掉了 —— 也要认成同一条。"""
        self.store.add_item(
            Item(
                id="hdeadbeef",
                text="回复 @兰利抽象工作室 :火星了。而且当时跟他关系比较近的人也很多",
                platform="bilibili",
                url="https://www.bilibili.com/video/BV1v9ykzGEx2/",
                author=Author(id="407445239", screen_name="407445239"),
            )
        )
        fresh = Item(
            id="325657118800",
            text="火星了。而且当时跟他关系比较近的人也很多",
            platform="bilibili",
            url="https://www.bilibili.com/video/BV1v9ykzGEx2/#reply325657118800",
            author=Author(id="407445239", screen_name="407445239"),
        )
        self.assertFalse(self.store.add_item(fresh))
        self.assertIsNone(self.store.item("bilibili:hdeadbeef"))
        self.assertIsNotNone(self.store.item("bilibili:325657118800"))

    def test_delete_nolink_covers_both_platforms(self):
        """没有原帖定位链接的都算：推特没 /status/、B 站没 #reply。"""
        self.store.add_item(
            Item(id="t_ok", text="x", url="https://x.com/a/status/123", author=Author(id="a1"))
        )
        self.store.add_item(Item(id="t_bad", text="y", url="https://x.com/a", author=Author(id="a2")))
        self.store.add_item(
            Item(
                id="1",
                text="有 rpid 的评论",
                platform="bilibili",
                url="https://www.bilibili.com/video/BV1xx/#reply321",
                author=Author(id="b1"),
            )
        )
        self.store.add_item(
            Item(
                id="h1234",
                text="老评论",
                platform="bilibili",
                url="https://www.bilibili.com/video/BV1xx/",
                author=Author(id="b2"),
            )
        )
        self.assertEqual(self.store.count_nolink(), 2)
        self.assertEqual(self.store.delete_nolink(), 2)
        left = {r["id"] for r in self.store.conn.execute("SELECT id FROM items")}
        self.assertIn("t_ok", left)
        self.assertIn("bilibili:1", left)
        self.assertNotIn("t_bad", left)
        self.assertNotIn("bilibili:h1234", left)

    def test_my_handles(self):
        self.store.set_my_handles(["main_one", "alt_one"])
        self.assertEqual(self.store.me(), "main_one")
        self.assertEqual(self.store.my_handles(), {"main_one", "alt_one"})
        self.assertFalse(self.store.add_my_handle("ALT_ONE"))
        self.assertTrue(self.store.add_my_handle("alt_two"))
        self.assertIn("alt_two", self.store.my_handles())

    def test_delete_by_authors(self):
        self.store.add_item(make_item(item_id="a", uid="u1", screen_name="me_x"))
        self.store.add_item(make_item(item_id="b", uid="u2", screen_name="other"))
        self.assertEqual(self.store.delete_by_authors({"me_x"}), 1)
        self.assertIsNone(self.store.item("a"))
        self.assertIsNotNone(self.store.item("b"))

    def test_actions_ledger(self):
        self.store.record_action("u1", "mute", dry_run=True)
        self.store.record_action("u1", "block", dry_run=False)
        self.assertEqual(self.store.stats()["actions_dry"], 1)
        self.assertEqual(self.store.stats()["actions_real"], 1)
        self.assertEqual(self.store.real_actions_since("1970-01-01T00:00:00+00:00"), 1)

    def test_classifiable_includes_author_stats(self):
        self.store.add_item(make_item())
        rows = self.store.classifiable()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["a_followers"], 10)
        self.assertEqual(rows[0]["a_following"], 20)

    def test_classifiable_skips_scored(self):
        self.store.add_item(make_item())
        self.store.save_verdict(Verdict(item_id="1", score=1.0, suggested="ignore"))
        self.assertEqual(len(self.store.classifiable()), 0)
        self.assertEqual(len(self.store.classifiable(redo=True)), 1)


if __name__ == "__main__":
    unittest.main()
