import tempfile
import unittest
from pathlib import Path

from fuck_maggot.act import ActionRefused, Executor
from fuck_maggot.classify import Verdict
from fuck_maggot.config import load_config
from fuck_maggot.http import AuthError
from fuck_maggot.models import Author, Item
from fuck_maggot.store import Store


class ActBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = load_config(self.root)
        self.store = Store(self.cfg.db_path)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def seed(self, uid, item_id, harassment=8.0, opinion_only=False, score=None, opinion=0.0):
        self.store.add_item(Item(id=item_id, text="x", author=Author(id=uid, screen_name=uid)))
        self.store.save_verdict(
            Verdict(
                item_id=item_id,
                score=score if score is not None else harassment,
                harassment=harassment,
                opinion=opinion,
                suggested="block" if harassment >= 6 else "review",
                opinion_only=opinion_only,
            )
        )


class GateTests(ActBase):
    def test_mute_is_gone(self):
        """静音按用户要求移除了。"""
        with self.assertRaises(ActionRefused):
            Executor(self.cfg, self.store).plan("mute")

    def test_report_action_is_refused(self):
        with self.assertRaises(ActionRefused):
            Executor(self.cfg, self.store).plan("report")

    def test_unknown_action_is_refused(self):
        with self.assertRaises(ActionRefused):
            Executor(self.cfg, self.store).plan("dox")

    def test_block_skips_opinion_only(self):
        """程序自己按规则扫的时候，立场词不封人。"""
        self.seed("u1", "i1")
        self.seed("u2", "i2", harassment=0.0, opinion_only=True, score=8.0, opinion=8.0)
        plan = Executor(self.cfg, self.store).plan("block")
        self.assertEqual([r["author_id"] for r in plan.rows], ["u1"])
        self.assertEqual(len(plan.skipped), 1)
        self.assertIn("立场词", plan.skipped[0]["why"])

    def test_manual_pick_ignores_opinion_gate(self):
        """人手点的那条，立场词也照拉 —— 人已经看过内容了。"""
        self.seed("u2", "i2", harassment=0.0, opinion_only=True, score=8.0, opinion=8.0)
        plan = Executor(self.cfg, self.store).plan_items("block", ["i2"])
        self.assertEqual([r["author_id"] for r in plan.rows], ["u2"])
        self.assertEqual(plan.skipped, [])

    def test_manual_pick_still_respects_daily_cap(self):
        self.seed("u3", "i3")
        cfg = self.cfg.with_actions(daily_cap=0)
        plan = Executor(cfg, self.store).plan_items("block", ["i3"])
        self.assertEqual(plan.rows, [])

    def test_duplicate_users_collapse_to_best_row(self):
        self.store.add_item(Item(id="a", text="x", author=Author(id="u1", screen_name="u1")))
        self.store.add_item(Item(id="b", text="y", author=Author(id="u1", screen_name="u1")))
        self.store.save_verdict(Verdict(item_id="a", score=8.0, harassment=8.0, suggested="block"))
        self.store.save_verdict(Verdict(item_id="b", score=9.0, harassment=9.0, suggested="block"))
        plan = Executor(self.cfg, self.store).plan("block")
        self.assertEqual(len(plan.rows), 1)
        self.assertEqual(plan.rows[0]["id"], "b")

    def test_daily_cap_truncates(self):
        for i in range(5):
            self.seed(f"u{i}", f"i{i}")
        cfg = self.cfg.with_actions(daily_cap=2)
        plan = Executor(cfg, self.store).plan("block")
        self.assertEqual(len(plan.rows), 2)
        self.assertTrue(plan.notes)

    def test_disabled_action_is_refused(self):
        cfg = self.cfg.with_actions(allow_block=False)
        with self.assertRaises(ActionRefused):
            Executor(cfg, self.store).plan("block")

    def test_requires_confirmation(self):
        self.seed("u1", "i1")
        executor = Executor(self.cfg, self.store)
        plan = executor.plan("block")
        with self.assertRaises(ActionRefused):
            executor.execute(plan, confirm=False)


class ExecutionTests(ActBase):
    def test_dry_run_never_touches_api(self):
        self.seed("u1", "i1")
        self.seed("u2", "i2")

        class Boom:
            def block(self, uid, screen_name=None):
                raise AssertionError("干跑不该调用 API")

        executor = Executor(self.cfg.with_actions(dry_run=True), self.store, Boom())
        plan = executor.plan("block")
        results = executor.execute(plan, confirm=True)
        self.assertEqual(len(results), 2)
        self.assertTrue(all(r["dry_run"] for r in results))
        self.assertEqual(self.store.stats()["actions_dry"], 2)
        self.assertEqual(self.store.stats()["actions_real"], 0)

    def test_live_calls_api_with_screen_name(self):
        self.seed("u1", "i1")
        calls = []

        class FakeApi:
            def block(self, uid, screen_name=None):
                calls.append((uid, screen_name))

        cfg = self.cfg.with_actions(dry_run=False, rate_limit_seconds=0)
        executor = Executor(cfg, self.store, FakeApi())
        plan = executor.plan("block")
        results = executor.execute(plan, confirm=True)
        self.assertEqual(calls, [("u1", "u1")])  # 采集器只有 handle，必须走 screen_name
        self.assertTrue(results[0]["ok"])
        self.assertEqual(self.store.account("u1")["status"], "blocked")
        self.assertEqual(self.store.stats()["actions_real"], 1)

    def test_auth_error_stops_everything(self):
        self.seed("u1", "i1")
        self.seed("u2", "i2")

        class DeadApi:
            def block(self, uid, screen_name=None):
                raise AuthError("401")

        cfg = self.cfg.with_actions(dry_run=False, rate_limit_seconds=0)
        executor = Executor(cfg, self.store, DeadApi())
        plan = executor.plan("block")
        with self.assertRaises(ActionRefused):
            executor.execute(plan, confirm=True)
        self.assertEqual(self.store.stats()["actions_real"], 0)
        self.assertEqual(self.store.stats()["actions_failed"], 1)

    def test_rate_limit_sleeps_between_actions(self):
        self.seed("u1", "i1")
        self.seed("u2", "i2")
        slept = []

        class FakeApi:
            def block(self, uid, screen_name=None):
                return {}

        cfg = self.cfg.with_actions(dry_run=False, rate_limit_seconds=6.0)
        executor = Executor(cfg, self.store, FakeApi(), sleeper=slept.append)
        executor.execute(executor.plan("block"), confirm=True)
        self.assertEqual(slept, [6.0])  # 两个人之间只睡一次


class TargetTests(ActBase):
    def test_explicit_user_ids(self):
        self.seed("u1", "i1")
        plan = Executor(self.cfg, self.store).plan("block", user_ids=["u1"])
        self.assertEqual(len(plan.rows), 1)

    def test_unknown_handle_is_skipped(self):
        plan = Executor(self.cfg, self.store).plan("block", user_ids=["@nobody"])
        self.assertEqual(plan.rows, [])
        self.assertEqual(plan.skipped[0]["who"], "@nobody")


if __name__ == "__main__":
    unittest.main()
