import json
import tempfile
import unittest
from pathlib import Path

from fuck_maggot.cookies import (
    cookie_header,
    load_cookies,
    masked,
    missing_required,
    parse_cookie_text,
    save_cookies,
)

EXTENSION_EXPORT = json.dumps(
    [
        {
            "domain": ".x.com",
            "name": "auth_token",
            "value": "aaa111",
            "path": "/",
            "secure": True,
            "httpOnly": True,
        },
        {
            "domain": ".x.com",
            "name": "ct0",
            "value": "bbb222",
            "path": "/",
            "secure": True,
            "httpOnly": False,
        },
        {"domain": "x.com", "name": "lang", "value": "zh-CN", "path": "/"},
    ]
)


class ParseTests(unittest.TestCase):
    def test_cookie_prefix_is_stripped(self):
        jar = parse_cookie_text("Cookie: auth_token=abc; ct0=def")
        self.assertEqual(jar.get("auth_token"), "abc")
        self.assertEqual(jar.get("ct0"), "def")

    def test_header_with_newlines(self):
        jar = parse_cookie_text("auth_token=abc;\nct0=def;\ntwid=u%3D1")
        self.assertEqual(jar.get("auth_token"), "abc")
        self.assertEqual(jar.get("twid"), "u%3D1")

    def test_json_object(self):
        jar = parse_cookie_text('{"auth_token": "abc", "ct0": "def"}')
        self.assertEqual(jar["auth_token"], "abc")

    def test_json_array_from_cookie_editor(self):
        jar = parse_cookie_text(
            '[{"name": "auth_token", "value": "abc"}, {"name": "ct0", "value": "def"}]'
        )
        self.assertEqual(jar["auth_token"], "abc")
        self.assertEqual(jar["ct0"], "def")

    def test_netscape_cookies_txt(self):
        text = (
            "# Netscape HTTP Cookie File\n"
            ".x.com\tTRUE\t/\tTRUE\t0\tauth_token\tabc\n"
            ".x.com\tTRUE\t/\tTRUE\t0\tct0\tdef\n"
        )
        jar = parse_cookie_text(text)
        self.assertEqual(jar["auth_token"], "abc")
        self.assertEqual(jar["ct0"], "def")

    def test_extension_json_array(self):
        jar = parse_cookie_text(EXTENSION_EXPORT)
        self.assertEqual(jar["auth_token"], "aaa111")
        self.assertEqual(jar["ct0"], "bbb222")
        self.assertEqual(jar["lang"], "zh-CN")

    def test_wrapped_in_cookies_key(self):
        jar = parse_cookie_text(json.dumps({"cookies": json.loads(EXTENSION_EXPORT)}))
        self.assertIn("auth_token", jar)

    def test_plain_dict(self):
        jar = parse_cookie_text('{"auth_token": "x", "ct0": "y"}')
        self.assertEqual(jar, {"auth_token": "x", "ct0": "y"})

    def test_netscape(self):
        text = (
            "# Netscape HTTP Cookie File\n"
            "#HttpOnly_.x.com\tTRUE\t/\tTRUE\t1829656264\tauth_token\ttok\n"
            ".x.com\tTRUE\t/\tTRUE\t1829656264\tct0\tcsrf\n"
        )
        jar = parse_cookie_text(text)
        self.assertEqual(jar["auth_token"], "tok")
        self.assertEqual(jar["ct0"], "csrf")

    def test_cookie_header(self):
        jar = parse_cookie_text("auth_token=tok; ct0=csrf; lang=zh-CN")
        self.assertEqual(jar["auth_token"], "tok")
        self.assertEqual(jar["lang"], "zh-CN")

    def test_empty(self):
        self.assertEqual(parse_cookie_text(""), {})


class RequirementTests(unittest.TestCase):
    def test_missing_required(self):
        self.assertEqual(missing_required({"auth_token": "x"}), ["ct0"])
        self.assertEqual(missing_required({"auth_token": "x", "ct0": "y"}), [])

    def test_header(self):
        self.assertEqual(cookie_header({"a": "1", "b": "2"}), "a=1; b=2")


class MaskTests(unittest.TestCase):
    def test_mask_hides_middle(self):
        secret = "d918fcaf65b50bba9c3af29213fbe55e285e60fe"
        shown = masked({"auth_token": secret})["auth_token"]
        self.assertNotIn(secret, shown)
        self.assertIn("len=", shown)


class RoundTripTests(unittest.TestCase):
    def test_save_then_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "secrets" / "cookies.json"
            save_cookies(path, {"auth_token": "x", "ct0": "y"})
            jar = load_cookies(path)
            self.assertEqual(jar["auth_token"], "x")
            self.assertEqual(jar["ct0"], "y")

    def test_missing_file_message(self):
        with self.assertRaises(SystemExit):
            load_cookies("__nope__/cookies.json")


if __name__ == "__main__":
    unittest.main()
