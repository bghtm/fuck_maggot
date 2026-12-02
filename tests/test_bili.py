"""B 站那两条写接口的单元测试（全部用假的 _request，不碰网络、不动账号）。"""

import unittest

from fuck_maggot import bili


class FakeCfg:
    def __init__(self, jar):
        self._jar = jar

    def cookies_path_for(self, platform):
        return f"__nope__/{platform}.json"


class BiliTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.replies = []
        self._orig_request = bili._request
        self._orig_load = bili.load_bili_cookies

        def fake_request(url, jar, data=None):
            self.calls.append((url, dict(jar), data))
            return self.replies.pop(0) if self.replies else {"code": 0}

        bili._request = fake_request

    def tearDown(self):
        bili._request = self._orig_request
        bili.load_bili_cookies = self._orig_load

    def _cfg(self, jar=None):
        bili.load_bili_cookies = lambda cfg: jar if jar is not None else {
            "SESSDATA": "s",
            "bili_jct": "csrf123",
        }
        return FakeCfg(jar)

    def test_bvid_of(self):
        self.assertEqual(
            bili.bvid_of("https://www.bilibili.com/video/BV1v9ykzGEx2/#reply1"), "BV1v9ykzGEx2"
        )
        self.assertEqual(bili.bvid_of("https://example.com/x"), "")

    def test_report_payload(self):
        """举报走 x/v2/reply/report：type=1、oid=aid、rpid、reason、csrf 都要对。"""
        self.replies = [
            {"code": 0, "data": {"aid": 115835972620067}},
            {"code": 0, "data": {"toast": "已为您隐藏该评论，举报已受理"}},
        ]
        res = bili.report_many(
            self._cfg(),
            [("bilibili:287526555568", "https://www.bilibili.com/video/BV1daijBwEyv/")],
        )
        self.assertTrue(res["ok"], res)
        self.assertIn("举报已受理", res["message"])
        url, _jar, data = self.calls[1]
        self.assertIn("/x/v2/reply/report", url)
        self.assertIn(b"type=1", data)
        self.assertIn(b"oid=115835972620067", data)
        self.assertIn(b"rpid=287526555568", data)
        self.assertIn(b"reason=4", data)
        self.assertIn(b"csrf=csrf123", data)
        self.assertIn(b"add_blacklist=false", data)

    def test_report_without_cookies(self):
        res = bili.report_many(self._cfg(jar={}), [("bilibili:1", "https://x/BV1y")])
        self.assertFalse(res["ok"])
        self.assertIn("cookie", res["message"])
        self.assertEqual(self.calls, [])

    def test_report_error_code_is_translated(self):
        self.replies = [
            {"code": 0, "data": {"aid": 1}},
            {"code": -403, "message": "no"},
        ]
        res = bili.report_many(
            self._cfg(),
            [("bilibili:123", "https://www.bilibili.com/video/BV1v9ykzGEx2/")],
        )
        self.assertFalse(res["ok"])
        self.assertIn("没有权限", res["message"])

    def test_block_uses_bili_api_not_x(self):
        """拉黑 B 站用户必须打 B 站的 relation/modify，而不是 x.com 那套。"""
        res = bili.block_many(self._cfg(), ["1716981905"])
        self.assertTrue(res["ok"], res)
        url, jar, data = self.calls[0]
        self.assertIn("api.bilibili.com/x/relation/modify", url)
        self.assertIn(b"fid=1716981905", data)
        self.assertIn(b"act=5", data)  # 5 = 加入黑名单
        self.assertIn(b"csrf=csrf123", data)
        self.assertEqual(jar.get("SESSDATA"), "s")

    def test_block_without_cookies(self):
        res = bili.block_many(self._cfg(jar={}), ["1"])
        self.assertFalse(res["ok"])
        self.assertIn("cookie", res["message"])
        self.assertEqual(self.calls, [])

    def test_block_bad_mid(self):
        res = bili.block_many(self._cfg(), ["not-a-uid"])
        self.assertFalse(res["ok"])
        self.assertEqual(self.calls, [])

    def test_delete_many_resolves_aid_then_deletes(self):
        self.replies = [
            {"code": 0, "data": {"aid": 117676919817924}},  # view
            {"code": 0},  # del
        ]
        res = bili.delete_many(
            self._cfg(),
            [("bilibili:321942584897", "https://www.bilibili.com/video/BV1v9ykzGEx2/")],
        )
        self.assertTrue(res["ok"], res)
        self.assertEqual(len(self.calls), 2)
        self.assertIn("web-interface/view", self.calls[0][0])
        url, _jar, data = self.calls[1]
        self.assertIn("/x/v2/reply/del", url)
        self.assertIn(b"oid=117676919817924", data)
        self.assertIn(b"rpid=321942584897", data)
        self.assertIn(b"type=1", data)

    def test_delete_skips_hash_keyed_rows(self):
        res = bili.delete_many(
            self._cfg(),
            [("bilibili:h63bc2e01", "https://www.bilibili.com/video/BV1v9ykzGEx2/")],
        )
        self.assertFalse(res["ok"])
        self.assertIn("rpid", res["message"])
        self.assertEqual(self.calls, [])

    def test_delete_reports_permission_error(self):
        self.replies = [
            {"code": 0, "data": {"aid": 1}},
            {"code": -403, "message": "no"},
        ]
        res = bili.delete_many(
            self._cfg(), [("bilibili:123", "https://www.bilibili.com/video/BV1v9ykzGEx2/")]
        )
        self.assertFalse(res["ok"])
        self.assertIn("没有权限", res["message"])


if __name__ == "__main__":
    unittest.main()
