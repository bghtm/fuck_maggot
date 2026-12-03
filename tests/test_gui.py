import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from fuck_maggot.classify import Signal, Verdict
from fuck_maggot.config import load_config
from fuck_maggot.gui import make_server
from fuck_maggot.models import Author, Item
from fuck_maggot.store import Store

TOKEN = "testtoken"


def seed(store: Store, me: str = "me_user") -> None:
    """固定三条：t1 建议拉黑、t2 立场待复核、t3 安全（建议忽略）。"""
    store.conn.execute("DELETE FROM deleted")  # 清墓碑，让 seed 能重来
    store.conn.commit()
    store.set_meta("me", me)
    store.add_item(
        Item(
            id="t1",
            text="跨畜 就是该 阉了",
            author=Author(id="u1", screen_name="bad_guy"),
            url="https://x.com/bad_guy/status/1900000000000000001",
            reply_to=me,
        )
    )
    store.save_verdict(
        Verdict(
            item_id="t1",
            score=8.0,
            harassment=8.0,
            suggested="block",
            categories=["transphobia"],
            labels=["顺蛆"],
            signals=[
                Signal(
                    "lex:zh.kuachu",
                    5.0,
                    "[transphobia] 跨畜",
                    "transphobia",
                    "harassment",
                )
            ],
        )
    )
    store.add_item(
        Item(
            id="t2",
            text="劳保跨那套说法站不住",
            author=Author(id="u2", screen_name="talker"),
            url="https://x.com/talker/status/1900000000000000002",
        )
    )
    store.save_verdict(
        Verdict(item_id="t2", score=3.0, opinion=3.0,
                suggested="review", opinion_only=True)
    )
    store.add_item(
        Item(
            id="t3",
            text="谢谢分享",
            author=Author(id="u3", screen_name="nice"),
            url="https://x.com/nice/status/1900000000000000003",
        )
    )
    store.save_verdict(Verdict(item_id="t3", score=0.0, suggested="ignore"))


class FakeApi:
    """界面默认真执行，测试里把 X 换掉，别真打网络。"""

    def __init__(self):
        self.blocked = []

    def block(self, ref, screen_name=None):
        self.blocked.append((ref, screen_name))
        return {}

    def own_user_id(self):
        return "999"

    def preflight(self):
        return None


class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.cfg = load_config(cls.tmp.name).with_actions(rate_limit_seconds=0)
        with Store(cls.cfg.db_path) as store:
            seed(store)

        cls.httpd = make_server(cls.cfg, port=0, token=TOKEN)
        cls.fake = FakeApi()
        cls.httpd.app.api_override = cls.fake
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.tmp.cleanup()

    # —— 工具 ——
    def url(self, path: str) -> str:
        sep = "&" if "?" in path else "?"
        return f"http://127.0.0.1:{self.port}{path}{sep}t={TOKEN}"

    def get(self, path: str) -> dict:
        with urllib.request.urlopen(self.url(path), timeout=5) as resp:
            return json.loads(resp.read().decode())

    def post(self, path: str, payload: dict) -> dict:
        req = urllib.request.Request(
            self.url(path),
            data=json.dumps(payload).encode(),
            headers={"content-type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode())

    # —— 页面 ——
    def test_page_served(self):
        with urllib.request.urlopen(self.url("/"), timeout=5) as resp:
            body = resp.read().decode()
        self.assertIn("蛆除打辱", body)
        self.assertIn(TOKEN, body)

    def test_page_requires_token(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(f"http://127.0.0.1:{self.port}/", timeout=5)
        self.assertEqual(ctx.exception.code, 403)

    def test_api_requires_token(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(
                f"http://127.0.0.1:{self.port}/api/items", timeout=5
            )
        self.assertEqual(ctx.exception.code, 403)

    # —— 列表 ——
    def test_items_are_masked(self):
        data = self.get("/api/items?only=all")
        self.assertTrue(data["ok"])
        first = next(i for i in data["items"] if i["id"] == "t1")
        self.assertNotIn("跨畜", first["text"])
        self.assertIn("跨*", first["text"])
        self.assertNotIn("跨畜", first["evidence"])
        self.assertEqual(first["screen_name"], "bad_guy")  # handle 不脱敏
        self.assertEqual(
            first["url"], "https://x.com/bad_guy/status/1900000000000000001"
        )

    def test_own_thread_flag(self):
        data = self.get("/api/items?only=all")
        t1 = next(i for i in data["items"] if i["id"] == "t1")
        t2 = next(i for i in data["items"] if i["id"] == "t2")
        self.assertTrue(t1["own_thread"])
        self.assertFalse(t2["own_thread"])

    def test_filter_block_only(self):
        data = self.get("/api/items?only=block")
        self.assertEqual([i["id"] for i in data["items"]], ["t1"])

    def test_search(self):
        data = self.get("/api/items?only=all&q=talker")
        self.assertEqual([i["id"] for i in data["items"]], ["t2"])

    def test_raw_is_not_masked(self):
        data = self.get("/api/raw?id=t1")
        self.assertIn("跨畜", data["text"])

    def test_state(self):
        data = self.get("/api/state")
        self.assertTrue(data["ok"])
        self.assertEqual(data["me"], "me_user")
        self.assertGreaterEqual(data["items"], 3)

    # —— 动作 ——
    def test_block_executes(self):
        """界面默认真执行：confirm=true 就直接调 API。"""
        before = len(self.fake.blocked)
        res = self.post(
            "/api/action",
            {"item_id": "t1", "action": "block", "confirm": True},
        )
        self.assertTrue(res["ok"], res)
        self.assertIn("拉黑成功", res["message"])
        self.assertEqual(len(self.fake.blocked), before + 1)
        self.assertEqual(self.fake.blocked[-1][1], "bad_guy")  # 走 screen_name

    def test_manual_block_ignores_opinion_gate(self):
        """界面上点拉黑 = 人已经看过内容了，立场词也照拉。"""
        res = self.post(
            "/api/action", {"item_id": "t2", "action": "block", "confirm": True}
        )
        self.assertTrue(res["ok"], res)
        self.assertIn("拉黑成功", res["message"])

    def test_mute_is_gone(self):
        res = self.post("/api/action", {"item_id": "t2", "action": "mute", "live": False})
        self.assertFalse(res["ok"])

    def test_ignore_archives_and_restores(self):
        res = self.post("/api/action", {"item_id": "t3", "action": "ignore"})
        self.assertTrue(res["ok"], res)
        with Store(self.cfg.db_path) as store:
            self.assertIsNone(store.item("t3"))
            self.assertTrue(store.is_deleted("t3"))
            self.assertEqual([a["id"] for a in store.archived_list()], ["t3"])

        # 「已处理」里能看到它，并且能恢复回待处理
        data = self.get("/api/items?only=handled")
        archived = [i for i in data["items"] if i["archived"]]
        self.assertEqual([i["id"] for i in archived], ["t3"])

        res = self.post("/api/action", {"item_id": "t3", "action": "restore"})
        self.assertTrue(res["ok"], res)
        with Store(self.cfg.db_path) as store:
            self.assertIsNotNone(store.item("t3"))
            self.assertFalse(store.is_deleted("t3"))
            seed(store)

    def test_locked_items_survive_ignore_safe(self):
        with Store(self.cfg.db_path) as store:
            store.add_item(
                Item(id="lk", text="跨区 傻逼", author=Author(id="u9", screen_name="lock"))
            )
            store.save_verdict(
                Verdict(item_id="lk", score=3.0, harassment=3.0,
                        suggested="review", locked=True)
            )
        self.post("/api/ignore_safe", {})
        with Store(self.cfg.db_path) as store:
            self.assertIsNotNone(store.item("lk"))
            seed(store)

    def test_ignore_safe_endpoint(self):
        with Store(self.cfg.db_path) as store:
            before = store.count_ignorable()
        res = self.post("/api/ignore_safe", {})
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["deleted"], before)
        with Store(self.cfg.db_path) as store:
            self.assertIsNotNone(store.item("t1"))  # 高危的还在
            seed(store)

    def test_block_runs_without_confirm(self):
        """用户要求：软件里点了就执行，不再要二次确认。"""
        res = self.post(
            "/api/action", {"item_id": "t1", "action": "block", "confirm": False}
        )
        # 不再因为"没确认"被挡回来（这里靠 mock 的 X API 决定成败）
        self.assertNotIn("确认", str(res.get("message") or ""))

    def test_bili_delete_without_bili_items(self):
        """选中的不是 B 站条目时，别去碰 B 站接口，直接说清楚。"""
        res = self.post("/api/bili_delete", {"ids": ["t1"]})
        self.assertFalse(res["ok"])
        self.assertIn("B 站", res["message"])

    def test_bili_delete_without_cookies(self):
        """B 站条目在，但没存 B 站 cookie —— 给出能操作的提示，而不是崩。"""
        with Store(self.cfg.db_path) as store:
            store.add_item(
                Item(
                    id="321942584897",
                    text="随便一条",
                    platform="bilibili",
                    url="https://www.bilibili.com/video/BV1v9ykzGEx2/#reply321942584897",
                    author=Author(id="123", screen_name="123"),
                )
            )
        res = self.post("/api/bili_delete", {"ids": ["bilibili:321942584897"]})
        self.assertFalse(res["ok"])
        self.assertIn("cookie", res["message"])

    # —— 采集上报 ——
    def _ingest(self, payload, headers=None):
        req = urllib.request.Request(
            self.url("/api/ingest"),
            data=json.dumps(payload).encode(),
            headers={"content-type": "application/json", **(headers or {})},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode())

    def test_ping_without_token(self):
        with urllib.request.urlopen(
            f"http://127.0.0.1:{self.port}/api/ping", timeout=5
        ) as resp:
            data = json.loads(resp.read().decode())
        self.assertTrue(data["ok"])
        self.assertFalse(data["auth"])  # 没带口令

    def test_ping_reports_token_state(self):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/ping",
            headers={"X-Maggot-Token": "maggot-local"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode())
        self.assertTrue(data["auth"])

        bad = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/ping",
            headers={"X-Maggot-Token": "wrong"},
        )
        with urllib.request.urlopen(bad, timeout=5) as resp:
            data = json.loads(resp.read().decode())
        self.assertFalse(data["auth"])

    def test_ingest_with_bridge_token(self):
        res = self._ingest(
            {"items": [{"id": "ing1", "text": "谢谢你的分享", "screen_name": "friend"}]},
            {"X-Maggot-Token": "maggot-local"},
        )
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["added"], 1)
        self.assertEqual(res["classified"], 1)
        with Store(self.cfg.db_path) as store:
            item = store.item("ing1")
        self.assertIsNotNone(item)
        self.assertEqual(item["suggested"], "ignore")

    def test_ingest_rejects_untrusted(self):
        # 不带 Origin、不带口令、也不带界面 token
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/ingest",
            data=json.dumps({"items": []}).encode(),
            headers={"content-type": "application/json"},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(ctx.exception.code, 403)

    def test_bili_report_marks_handled_and_logs(self):
        """举报成功后：条目进「已处理」，处理记录写「已举报」。"""
        from unittest import mock

        with Store(self.cfg.db_path) as store:
            store.add_item(
                Item(
                    id="321942584897",
                    text="辱骂内容",
                    platform="bilibili",
                    url="https://www.bilibili.com/video/BV1v9ykzGEx2/#reply321942584897",
                    author=Author(id="123", screen_name="123"),
                )
            )
        fake = {
            "ok": True,
            "reported": 1,
            "failed": 0,
            "message": "已举报 1 条：举报已受理",
            "results": [{"id": "bilibili:321942584897", "ok": True, "message": "举报已受理"}],
        }
        with mock.patch("fuck_maggot.gui.bili.report_many", return_value=fake):
            res = self.post("/api/bili_report", {"ids": ["bilibili:321942584897"]})
        self.assertTrue(res["ok"], res)
        self.assertIn("已归入已处理", res["message"])
        # 条目已从待处理里收走（进回收站，可恢复）
        with Store(self.cfg.db_path) as store:
            self.assertIsNone(store.item("bilibili:321942584897"))
        # 处理记录里有一条 action=report、原因「已举报」
        log = self.get("/api/actions")
        self.assertTrue(log["ok"])
        reports = [x for x in log["items"] if x["action"] == "report"]
        self.assertTrue(reports, log["items"][:3])
        self.assertEqual(reports[0]["reason"], "已举报")
        self.assertIn("人身攻击", reports[0]["detail"])
        self.assertTrue(reports[0]["ok"])

    # —— 大模型 ——
    def test_llm_state_and_config_roundtrip(self):
        before = self.get("/api/llm")
        self.assertTrue(before["ok"])
        self.assertFalse(before["llm"]["ready"])  # 默认没配

        res = self.post(
            "/api/llm_config",
            {
                "enabled": True,
                "base_url": "https://example.com/v1",
                "api_key": "sk-test-123456",
                "model": "demo-model",
                "auto_per_ingest": 3,
            },
        )
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["llm"]["enabled"])
        self.assertTrue(res["llm"]["has_key"])
        self.assertEqual(res["llm"]["model"], "demo-model")
        # 打开设置能看到保存的 key（用户要求）
        self.assertEqual(res["llm"]["api_key"], "sk-test-123456")

        after = self.get("/api/llm")
        self.assertEqual(after["llm"]["base_url"], "https://example.com/v1")
        self.assertEqual(after["llm"]["api_key"], "sk-test-123456")
        self.assertTrue((self.cfg.root / "secrets" / "llm.json").exists())
        # 关掉并清 key，别影响后面别的用例
        self.post("/api/llm_config", {"enabled": False, "clear_key": True})

    def test_llm_models_endpoint(self):
        from unittest import mock

        with mock.patch(
            "fuck_maggot.gui.llm_mod.list_models",
            return_value=["deepseek-chat", "deepseek-reasoner"],
        ):
            res = self.post(
                "/api/llm_models", {"base_url": "https://example.com/v1", "api_key": "sk-x"}
            )
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["models"], ["deepseek-chat", "deepseek-reasoner"])
        self.assertIn("2 个模型", res["message"])

    def test_llm_classify_works_on_archived_items(self):
        """已处理（回收站里）的条目也能 AI 判定 —— 之前报「没有要判定的条目」。"""
        from unittest import mock

        with Store(self.cfg.db_path) as store:
            self.assertTrue(store.delete_item("t1"))  # 收进回收站
        self._enable_llm()
        try:
            fake = {"labels": ["仇恨"], "score": 8.0, "reason": "辱骂"}
            with mock.patch("fuck_maggot.gui.llm_mod.classify", return_value=fake):
                res = self.post("/api/llm_classify", {"ids": ["t1"]})
            self.assertTrue(res["ok"], res)
            self.assertIn("AI 判定", res["message"])
            self.assertNotIn("只看结果", res["message"])
            handled = self.get("/api/items?only=handled")
            row = next(i for i in handled["items"] if i["id"] == "t1")
            self.assertEqual(row["llm_score"], 8.0)
            self.assertEqual(row["llm_reason"], "辱骂")
        finally:
            self._restore_llm()
            with Store(self.cfg.db_path) as store:
                store.restore_item("t1")

    def test_llm_deepseek_domain_gets_v1(self):
        """只填到域名时自动补 /v1，少一个坑。"""
        res = self.post(
            "/api/llm_config",
            {"base_url": "https://api.deepseek.com", "api_key": "sk-1", "model": "m"},
        )
        self.assertEqual(res["llm"]["base_url"], "https://api.deepseek.com/v1")
        self.post("/api/llm_config", {"enabled": False, "clear_key": True})

    def _enable_llm(self):
        """把 app 的 cfg 临时换成「大模型已就绪」，测试里不打真网络。"""
        from dataclasses import replace

        from fuck_maggot.config import Llm

        app = self.httpd.app  # type: ignore[attr-defined]
        if not getattr(app, "_llm_backup", None):
            app._llm_backup = app.cfg
        app.cfg = replace(
            app.cfg,
            llm=Llm(enabled=True, base_url="https://example.com/v1", api_key="sk-x", model="m"),
        )

    def _restore_llm(self):
        app = self.httpd.app  # type: ignore[attr-defined]
        backup = getattr(app, "_llm_backup", None)
        if backup is not None:
            app.cfg = backup
            app._llm_backup = None

    def test_llm_classify_only_records_result(self):
        """AI 判定只写 llm_* 字段，不动分数/归属（用户要求「先别执行操作」）。"""
        from unittest import mock

        self._enable_llm()
        try:
            fake = {"labels": ["顺蛆"], "score": 6.5, "reason": "测试用"}
            with mock.patch("fuck_maggot.gui.llm_mod.classify", return_value=fake):
                res = self.post("/api/llm_classify", {"ids": ["t3"]})
            self.assertTrue(res["ok"], res)
            self.assertIn("AI 判定", res["message"])
            data = self.get("/api/items?only=all")
            row = next(i for i in data["items"] if i["id"] == "t3")
            self.assertEqual(row["llm_score"], 6.5)
            self.assertIn("顺蛆", row["llm_labels"])
            # 规则分数和归属没被改
            self.assertEqual(row["score"], 0.0)
            self.assertEqual(row["suggested"], "ignore")
            self.assertEqual(row["labels"], [])
        finally:
            self._restore_llm()

    def test_llm_attack_returns_text(self):
        from unittest import mock

        self._enable_llm()
        try:
            with mock.patch("fuck_maggot.gui.llm_mod.attack", return_value="你这话站不住脚"):
                res = self.post("/api/llm_attack", {"text": "跨畜就是该阉"})
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["text"], "你这话站不住脚")
        finally:
            self._restore_llm()

    def test_x_reply_copies_and_opens(self):
        """推特没有发送接口：复制文本 + 打开推文。"""
        with Store(self.cfg.db_path) as store:
            store.add_item(
                Item(
                    id="1900000000000000777",
                    text="来看看这个",
                    url="https://x.com/someone/status/1900000000000000777",
                    author=Author(id="u9", screen_name="someone"),
                )
            )
        from unittest import mock

        with mock.patch("fuck_maggot.gui.copy_text", return_value=True) as copied, mock.patch(
            "fuck_maggot.gui.Handler._open_url",
            return_value={"ok": True, "message": "已用系统浏览器打开"},
        ):
            res = self.post(
                "/api/bili_reply",
                {"item_id": "1900000000000000777", "content": "你这话没道理"},
            )
        self.assertTrue(res["ok"], res)
        self.assertTrue(res.get("opened"))
        self.assertIn("Ctrl+V", res["message"])
        copied.assert_called_once_with("你这话没道理")
        # 推特不会写「已回复」的动作记录（那是 B 站真发送才写的）
        log = self.get("/api/actions")
        self.assertFalse(
            [x for x in log["items"] if x.get("tweet_id") == "1900000000000000777"]
        )

    def test_bili_reply_records_action(self):
        from unittest import mock

        with Store(self.cfg.db_path) as store:
            store.add_item(
                Item(
                    id="321942584897",
                    text="要回复的评论",
                    platform="bilibili",
                    url="https://www.bilibili.com/video/BV1v9ykzGEx2/#reply321942584897",
                    author=Author(id="123", screen_name="123"),
                )
            )
        with mock.patch(
            "fuck_maggot.gui.bili.reply_to", return_value={"ok": True, "message": "已发送"}
        ):
            res = self.post(
                "/api/bili_reply", {"item_id": "bilibili:321942584897", "content": "说两句"}
            )
        self.assertTrue(res["ok"], res)
        log = self.get("/api/actions")
        replies = [x for x in log["items"] if x["action"] == "reply"]
        self.assertTrue(replies)
        self.assertEqual(replies[0]["reason"], "已回复")

    def test_cookies_endpoint_prefills_saved(self):
        """设置弹窗的默认文本 = 上次保存的那份 ck。"""
        from fuck_maggot.cookies import save_cookies

        save_cookies(
            self.cfg.cookies_path_for("bilibili"),
            {"SESSDATA": "abc", "bili_jct": "xyz"},
        )
        data = self.get("/api/cookies?platform=bilibili")
        self.assertTrue(data["ok"])
        self.assertIn("SESSDATA=abc", data["text"])
        self.assertIn("bili_jct=xyz", data["text"])
        # 没存过的平台返回空，不报错
        other = self.get("/api/cookies?platform=x")
        self.assertTrue(other["ok"])

    def test_ingest_reports_script_version(self):
        """扩展上报版本号 —— 顶栏靠它显示「页面上跑的是哪一版」。

        这个字段曾经因为 gui.py 少 import iso 直接 500，
        表现就是「采集器连不上软件」，所以专门钉一条测试。
        """
        res = self._ingest(
            {
                "items": [{"id": "v1", "text": "版本测试", "screen_name": "u"}],
                "script_version": "2.0.9",
                "platform": "bilibili",
            },
            {"X-Maggot-Token": "maggot-local"},
        )
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["added"], 1)
        state = self.get("/api/state")
        self.assertEqual(state["collector"], "2.0.9")

    def test_ingest_from_x_origin(self):
        res = self._ingest(
            {"items": [{"id": "ing2", "text": "路过看看", "screen_name": "passer"}]},
            {"Origin": "https://x.com"},
        )
        self.assertTrue(res["ok"], res)

    def test_ingest_from_bilibili_origin(self):
        """B 站页面是独立的源，服务端按 Origin 放行时漏了它 = 那个平台连不上软件。"""
        res = self._ingest(
            {
                "items": [
                    {
                        "id": "bil1",
                        "platform": "bilibili",
                        "text": "谢谢分享",
                        "screen_name": "1900002",
                    }
                ]
            },
            {"Origin": "https://www.bilibili.com"},
        )
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["added"], 1, res)
        with Store(self.cfg.db_path) as store:
            # 非 X 平台的主键带平台前缀（B 站 rpid 和推文 id 都是数字，会撞）
            self.assertIsNotNone(store.item("bilibili:bil1"))

    def test_cors_allows_bilibili_origin(self):
        """预检和响应都要带 Access-Control-Allow-Origin，否则浏览器直接拦掉。"""
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/ping",
            headers={"Origin": "https://www.bilibili.com", "X-Maggot-Token": "maggot-local"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            self.assertEqual(
                resp.headers.get("Access-Control-Allow-Origin"), "https://www.bilibili.com"
            )
        pre = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/ingest",
            method="OPTIONS",
            headers={
                "Origin": "https://www.bilibili.com",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type, x-maggot-token",
            },
        )
        with urllib.request.urlopen(pre, timeout=5) as resp:
            self.assertEqual(resp.status, 204)
            self.assertEqual(
                resp.headers.get("Access-Control-Allow-Origin"), "https://www.bilibili.com"
            )

    def test_cors_rejects_unknown_origin(self):
        # 注意用不带 token 的 URL：带上界面 token 就等于「本机脚本」，那当然放行
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/ingest",
            data=json.dumps({"items": [{"id": "evil1", "text": "x", "screen_name": "e"}]}).encode(),
            headers={"content-type": "application/json", "Origin": "https://evil.example"},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(ctx.exception.code, 403)

    def test_ingest_sets_me(self):
        try:
            res = self._ingest(
                {"items": [], "me": "ingest_me"},
                {"X-Maggot-Token": "maggot-local"},
            )
            self.assertTrue(res["ok"], res)
            with Store(self.cfg.db_path) as store:
                self.assertEqual(store.me(), "ingest_me")
        finally:
            with Store(self.cfg.db_path) as store:
                store.set_meta("me", "me_user")

    def test_ingest_dedupes(self):
        payload = {"items": [{"id": "dup1", "text": "重复", "screen_name": "x"}]}
        first = self._ingest(payload, {"X-Maggot-Token": "maggot-local"})
        second = self._ingest(payload, {"X-Maggot-Token": "maggot-local"})
        self.assertEqual(first["added"], 1)
        self.assertEqual(second["added"], 0)

    def test_tags_and_author_url(self):
        data = self.get("/api/items?only=all")
        t1 = next(i for i in data["items"] if i["id"] == "t1")
        self.assertTrue(t1["tags"])
        labels = [t["label"] for t in t1["tags"]]
        self.assertTrue(any("跨" in label for label in labels), labels)
        # 标签里也不能出现原文
        self.assertFalse(any("跨畜" in label for label in labels), labels)
        self.assertEqual(t1["author_url"], "https://x.com/bad_guy")

    def test_sort_by_time_uses_imported_at(self):
        """按收入时间排：后采到的老推文也要排在上面。"""
        data = self.get("/api/items?only=all&sort=time")
        stamps = [i["imported_raw"] for i in data["items"]]
        self.assertEqual(stamps, sorted(stamps, reverse=True), data["items"])

    def test_sort_by_posted_time(self):
        data = self.get("/api/items?only=all&sort=posted")
        stamps = [i["ts"] or "" for i in data["items"]]
        self.assertEqual(stamps, sorted(stamps, reverse=True))

    def test_sort_by_level(self):
        data = self.get("/api/items?only=all&sort=level")
        ranks = [i["level_rank"] for i in data["items"]]
        self.assertEqual(ranks, sorted(ranks, reverse=True))

    def test_items_carry_labels_and_level(self):
        data = self.get("/api/items?only=all")
        t1 = next(i for i in data["items"] if i["id"] == "t1")
        self.assertIn("labels", t1)
        self.assertIn(t1["level"], ("低", "中", "高"))
        self.assertIn("name", t1)
        self.assertIn("avatar", t1)

    # —— 处理记录 ——
    def test_action_log_records_evidence(self):
        self.post("/api/action", {"item_id": "t1", "action": "block", "confirm": True})
        data = self.get("/api/actions")
        self.assertTrue(data["ok"], data)
        entry = next((i for i in data["items"] if i["tweet_id"] == "t1"), None)
        self.assertIsNotNone(entry)
        self.assertEqual(entry["screen_name"], "bad_guy")
        self.assertEqual(entry["score"], 8.0)
        self.assertIn("顺蛆", entry["labels"])
        self.assertIn("跨", entry["reason"])      # 原因里带命中的词
        self.assertIn("跨", entry["text"])        # 言论（打码后）
        self.assertFalse(entry["dry_run"])        # 默认真执行
        self.assertGreaterEqual(data["stats"]["blocked_times"], 1)

    def test_action_log_masks_text(self):
        self.post("/api/action", {"item_id": "t1", "action": "block", "confirm": True})
        data = self.get("/api/actions")
        entry = next(i for i in data["items"] if i["tweet_id"] == "t1")
        self.assertNotIn("跨畜", entry["text"])

    # —— 清空 ——
    def test_clear_safe_keeps_actionable(self):
        with Store(self.cfg.db_path) as store:
            before = store.stats()["items"]
            safe = store.count_ignorable()
        res = self.post("/api/clear", {"scope": "safe"})
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["deleted"], safe)
        with Store(self.cfg.db_path) as store:
            self.assertEqual(store.stats()["items"], before - safe)
            # 建议拉黑 / 待复核 的还在
            self.assertIsNotNone(store.item("t1"))
            seed(store)

    def test_clear_all(self):
        res = self.post("/api/clear", {"scope": "all"})
        self.assertTrue(res["ok"], res)
        with Store(self.cfg.db_path) as store:
            self.assertEqual(store.stats()["items"], 0)
            self.assertEqual(store.stats()["accounts"], 0)
            seed(store)  # 后面的用例还要用

    def test_clear_rejects_bad_scope(self):
        res = self.post("/api/clear", {"scope": "everything"})
        self.assertFalse(res["ok"])

    def test_items_carry_import_time(self):
        data = self.get("/api/items?only=all")
        self.assertTrue(all("imported" in i for i in data["items"]))

    # —— 粘贴导入 ——
    def test_paste_import(self):
        payload = {
            "text": '{"items":[{"id":"p1","text":"无脑爱国 大是大非","screen_name":"pink"}]}'
        }
        res = self.post("/api/paste", payload)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["parsed"], 1)
        self.assertEqual(res["added"], 1)
        self.assertEqual(res["classified"], 1)

        again = self.post("/api/paste", payload)
        self.assertTrue(again["ok"], again)
        self.assertEqual(again["added"], 0)
        self.assertEqual(again["duplicate"], 1)

    def test_paste_tab_separated(self):
        res = self.post("/api/paste", {"text": "@bob\t你说得对\n@amy\t确实"})
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["parsed"], 2)
        self.assertEqual(res["added"], 2)

    def test_paste_empty(self):
        res = self.post("/api/paste", {"text": "   "})
        self.assertFalse(res["ok"])

    # —— 词库 ——
    def test_lexicon_add_and_delete(self):
        add = self.post(
            "/api/lexicon",
            {
                "action": "add",
                "entry": {
                    "pattern": "测试专用词",
                    "category": "custom",
                    "tier": "harassment",
                    "kind": "substring",
                    "weight": 3.0,
                },
            },
        )
        self.assertTrue(add["ok"], add)

        state = self.get("/api/lexicon")
        patterns = [e["pattern"] for e in state["custom"]]
        self.assertIn("测试专用词", patterns)
        entry_id = next(e["id"] for e in state["custom"] if e["pattern"] == "测试专用词")

        removed = self.post("/api/lexicon", {"action": "delete", "id": entry_id})
        self.assertTrue(removed["ok"], removed)
        state = self.get("/api/lexicon")
        self.assertNotIn("测试专用词", [e["pattern"] for e in state["custom"]])

    def test_lexicon_add_changes_scores(self):
        self.post(
            "/api/paste",
            {"text": '{"items":[{"id":"lex1","text":"这是我的测试暗号别乱传","screen_name":"x"}]}'},
        )
        with Store(self.cfg.db_path) as store:
            before = store.item("lex1")["score"]

        add = self.post(
            "/api/lexicon",
            {
                "action": "add",
                "entry": {
                    "pattern": "测试暗号",
                    "category": "custom",
                    "tier": "harassment",
                    "kind": "substring",
                    "weight": 5.0,
                },
            },
        )
        self.assertTrue(add["ok"], add)
        with Store(self.cfg.db_path) as store:
            after = store.item("lex1")["score"]
        self.assertGreater(after, before)
        self.assertGreaterEqual(after, 4.5)

        state = self.get("/api/lexicon")
        for entry in state["custom"]:
            self.post("/api/lexicon", {"action": "delete", "id": entry["id"]})

    def test_lexicon_rejects_empty_word(self):
        res = self.post("/api/lexicon", {"action": "add", "entry": {"pattern": "   "}})
        self.assertFalse(res["ok"])

    # —— 自己的发言 ——
    def test_ingest_skips_my_own_posts(self):
        res = self._ingest(
            {"items": [{"id": "self1", "text": "我自己的话", "screen_name": "me_user"}]},
            {"X-Maggot-Token": "maggot-local"},
        )
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["added"], 0)
        self.assertEqual(res["skipped_self"], 1)
        with Store(self.cfg.db_path) as store:
            self.assertIsNone(store.item("self1"))

    def test_paste_skips_my_own_posts(self):
        res = self.post("/api/paste", {"text": "@me_user\t我自己的回复"})
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["skipped_self"], 1)

    def test_ingest_skips_all_my_accounts(self):
        with Store(self.cfg.db_path) as store:
            store.set_my_handles(["me_user", "alt_one"])
        try:
            res = self._ingest(
                {"items": [{"id": "alt1", "text": "我的小号发的", "screen_name": "alt_one"}]},
                {"X-Maggot-Token": "maggot-local"},
            )
            self.assertEqual(res["skipped_self"], 1)
            self.assertEqual(res["added"], 0)
        finally:
            with Store(self.cfg.db_path) as store:
                store.set_my_handles(["me_user"])

    def test_paste_skips_all_my_accounts(self):
        with Store(self.cfg.db_path) as store:
            store.set_my_handles(["me_user", "alt_two"])
        try:
            res = self.post("/api/paste", {"text": "@alt_two\t我的小号"})
            self.assertEqual(res["skipped_self"], 1)
        finally:
            with Store(self.cfg.db_path) as store:
                store.set_my_handles(["me_user"])

    def test_restore_actioned_item(self):
        self.post("/api/action", {"item_id": "t1", "action": "block", "confirm": True})
        with Store(self.cfg.db_path) as store:
            self.assertEqual(store.item("t1")["status"], "actioned")
        res = self.post("/api/action", {"item_id": "t1", "action": "restore"})
        self.assertTrue(res["ok"], res)
        with Store(self.cfg.db_path) as store:
            self.assertEqual(store.item("t1")["status"], "new")

    def test_restore_ignored_item(self):
        self.post("/api/action", {"item_id": "t2", "action": "ignore"})
        res = self.post("/api/action", {"item_id": "t2", "action": "restore"})
        self.assertTrue(res["ok"], res)
        with Store(self.cfg.db_path) as store:
            self.assertIsNotNone(store.item("t2"))

    def test_handled_tab_marks_items_restorable(self):
        self.post("/api/action", {"item_id": "t2", "action": "ignore"})
        try:
            data = self.get("/api/items?only=handled")
            row = next(i for i in data["items"] if i["id"] == "t2")
            self.assertTrue(row["restorable"])
        finally:
            # 别把 t2 留在回收站里，后面的用例还要用它
            self.post("/api/action", {"item_id": "t2", "action": "restore"})

    # —— 首次设置 cookie ——
    def test_setup_saves_cookies(self):
        res = self.post(
            "/api/setup",
            {"cookies": "auth_token=abc; ct0=def; twid=u%3D1234567", "handle": "me_user"},
        )
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["user_id"], "1234567")
        self.assertTrue(Path(self.cfg.cookies_path).exists())
        with Store(self.cfg.db_path) as store:
            self.assertIn("me_user", store.my_handles())

    def test_setup_rejects_incomplete_cookie(self):
        res = self.post("/api/setup", {"cookies": "auth_token=abc"})
        self.assertFalse(res["ok"])
        self.assertIn("ct0", res["message"])

    def test_setup_rejects_empty(self):
        res = self.post("/api/setup", {"cookies": "  "})
        self.assertFalse(res["ok"])

    def test_state_carries_me_profile(self):
        self._ingest(
            {
                "items": [],
                "me": "me_user",
                "me_profile": {
                    "name": "阿我",
                    "avatar": "https://pbs.twimg.com/profile_images/1/a.jpg",
                    "screen_name": "me_user",
                },
            },
            {"X-Maggot-Token": "maggot-local"},
        )
        s = self.get("/api/state")
        self.assertEqual(s["me_name"], "阿我")
        self.assertIn("profile_images", s["me_avatar"])
        for key in ("me_id", "needs_cookies", "nolink"):
            self.assertIn(key, s)

    def test_purge_nolink(self):
        with Store(self.cfg.db_path) as store:
            store.add_item(
                Item(
                    id="nolink1",
                    text="没有推文链接的条目",
                    author=Author(id="u_nl", screen_name="nl_guy"),
                    url="https://x.com/nl_guy",
                )
            )
        res = self.post("/api/purge_nolink", {})
        self.assertTrue(res["ok"], res)
        with Store(self.cfg.db_path) as store:
            self.assertIsNone(store.item("nolink1"))
            # 有 status 链接的不动
            self.assertIsNotNone(store.item("t1"))

    def test_batch_restore_ignored(self):
        self.post("/api/action", {"item_id": "t3", "action": "ignore"})
        with Store(self.cfg.db_path) as store:
            self.assertIsNone(store.item("t3"))
        res = self.post("/api/batch", {"action": "restore", "ids": ["t3"]})
        self.assertTrue(res["ok"], res)
        with Store(self.cfg.db_path) as store:
            self.assertIsNotNone(store.item("t3"))
            self.assertEqual(store.item("t3")["status"], "new")

    def test_batch_restore_actioned(self):
        self.post("/api/action", {"item_id": "t1", "action": "block", "confirm": True})
        res = self.post("/api/batch", {"action": "restore", "ids": ["t1"]})
        self.assertTrue(res["ok"], res)
        with Store(self.cfg.db_path) as store:
            self.assertEqual(store.item("t1")["status"], "new")

    # —— 用系统浏览器打开链接 ——
    def test_openable_only_allows_x_links(self):
        from fuck_maggot.gui import _openable

        self.assertTrue(_openable("https://x.com/bad_guy/status/123"))
        self.assertTrue(_openable("https://x.com/bad_guy/status/123#maggot-report"))
        self.assertTrue(_openable("https://twitter.com/a/status/1"))
        self.assertTrue(_openable("https://pbs.twimg.com/media/x.jpg"))
        for bad in (
            "https://evil.com/x",
            "https://x.com.evil.com/x",
            "file:///C:/Windows/System32/calc.exe",
            "javascript:alert(1)",
            "",
            "x.com/bad_guy",
        ):
            self.assertFalse(_openable(bad), bad)

    def test_open_endpoint_rejects_foreign_url(self):
        res = self.post("/api/open", {"url": "file:///C:/Windows/System32/calc.exe"})
        self.assertFalse(res["ok"])

    # —— 就地打分（采集器把标签画到推文上）——
    def test_score_endpoint(self):
        req = urllib.request.Request(
            self.url("/api/score"),
            data=json.dumps(
                {
                    "items": [
                        {"key": "k1", "text": "跨畜 就是该 阉了，去死吧"},
                        {"key": "k2", "text": "谢谢分享"},
                    ]
                },
                ensure_ascii=False,
            ).encode("utf-8"),
            headers={"content-type": "application/json", "X-Maggot-Token": TOKEN},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.load(resp)
        self.assertTrue(data["ok"], data)
        bad = data["results"]["k1"]
        self.assertGreaterEqual(bad["score"], 6.0)
        self.assertEqual(bad["suggested"], "block")
        self.assertNotIn("跨畜", bad["masked"])  # 已经打码
        self.assertIn("跨", bad["masked"])
        good = data["results"]["k2"]
        self.assertEqual(good["score"], 0.0)
        self.assertEqual(good["masked"], "谢谢分享")

    def test_score_requires_token(self):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/score",
            data=json.dumps({"items": [{"key": "k", "text": "x"}]}).encode(),
            headers={"content-type": "application/json"},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(ctx.exception.code, 403)

    def test_mock_page_is_served(self):
        with urllib.request.urlopen(self.url("/notifications"), timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            body = resp.read().decode("utf-8")
        self.assertIn('data-testid="tweetText"', body)

    # —— 批量 ——
    def test_batch_ignore_deletes(self):
        res = self.post("/api/batch", {"action": "ignore", "ids": ["t1", "t2"]})
        self.assertTrue(res["ok"])
        with Store(self.cfg.db_path) as store:
            self.assertIsNone(store.item("t1"))
            self.assertIsNone(store.item("t2"))
            seed(store)

    def test_batch_block_runs_in_background(self):
        res = self.post(
            "/api/batch", {"action": "block", "ids": ["t1", "t2"], "confirm": True}
        )
        self.assertTrue(res["ok"], res)
        self.assertTrue(res.get("async"))
        deadline = time.time() + 10
        job = None
        while time.time() < deadline:
            job = self.get("/api/job")["job"]
            if job and not job["running"]:
                break
            time.sleep(0.05)
        self.assertIsNotNone(job)
        self.assertFalse(job["running"])
        # 批量也是人勾的，两条都该真拉（t2 只有立场词也照拉）
        self.assertGreaterEqual(job["ok"], 2)
        self.assertEqual(job["skipped"], 0)

    def test_batch_requires_selection(self):
        res = self.post("/api/batch", {"action": "mute", "ids": []})
        self.assertFalse(res["ok"])


if __name__ == "__main__":
    unittest.main()
