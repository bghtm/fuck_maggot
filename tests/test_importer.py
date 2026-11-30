import unittest
from pathlib import Path

from fuck_maggot.importer import fix_author_from_url, load_items, parse_text, url_handle

FIXTURE = Path(__file__).parent / "fixtures" / "sample_capture.json"


class JsonImportTests(unittest.TestCase):
    def test_userscript_export(self):
        items = load_items(FIXTURE)
        self.assertEqual(len(items), 7)
        first = items[0]
        self.assertEqual(first.id, "1900000000000000001")
        self.assertEqual(first.author.screen_name, "kua_ma_12345678")
        self.assertEqual(first.author.followers, 0)
        self.assertEqual(first.author.following, 812)
        self.assertTrue(first.author.default_avatar)
        self.assertIsNotNone(first.author.created_at)
        self.assertIsNotNone(first.created_at)
        self.assertTrue(first.url.startswith("https://x.com/"))

    def test_bare_list(self):
        items = parse_text('[{"text": "hi", "screen_name": "bob", "id": "1"}]', suffix=".json")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].author.screen_name, "bob")

    def test_url_is_derived_when_missing(self):
        items = parse_text(
            '[{"id": "42", "screen_name": "bob", "text": "hi"}]', suffix=".json"
        )
        self.assertEqual(items[0].url, "https://x.com/bob/status/42")


class OtherFormatTests(unittest.TestCase):
    def test_jsonl(self):
        text = '{"id": "1", "text": "a", "screen_name": "x"}\n{"id": "2", "text": "b", "screen_name": "y"}\n'
        items = parse_text(text, suffix=".jsonl")
        self.assertEqual(len(items), 2)

    def test_tsv_with_header(self):
        text = "screen_name\ttext\tcreated_at\nbob\t你好\t2026-11-01\namy\thi\t2026-11-02\n"
        items = parse_text(text, suffix=".tsv")
        self.assertEqual([i.author.screen_name for i in items], ["bob", "amy"])

    def test_plain_lines_with_tab(self):
        items = parse_text("@bob\t你说得对\n@amy\t确实", suffix=".txt")
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].author.screen_name, "bob")
        self.assertEqual(items[0].text, "你说得对")

    def test_plain_lines_with_colon(self):
        items = parse_text("@bob: 你说得对", suffix=".txt")
        self.assertEqual(items[0].author.screen_name, "bob")
        self.assertEqual(items[0].text, "你说得对")

    def test_comments_and_blanks_skipped(self):
        items = parse_text("# 注释\n\n@bob\t内容\n", suffix=".txt")
        self.assertEqual(len(items), 1)


class AuthorFromUrlTests(unittest.TestCase):
    """链接里的 handle 才是作者，别信 DOM 猜的。"""

    def test_url_handle(self):
        self.assertEqual(
            url_handle("https://x.com/bad_guy/status/1900000000000000001"), "bad_guy"
        )
        self.assertEqual(url_handle("https://x.com/bad_guy"), "")

    def test_fix_overrides_wrong_author(self):
        items = parse_text(
            '[{"id":"1","text":"hi","screen_name":"wrong",'
            '"url":"https://x.com/right_one/status/1"}]',
            suffix=".json",
        )
        item = items[0]
        self.assertTrue(fix_author_from_url(item))
        self.assertEqual(item.author.screen_name, "right_one")

    def test_fix_keeps_correct_author(self):
        items = parse_text(
            '[{"id":"1","text":"hi","screen_name":"same",'
            '"url":"https://x.com/same/status/1"}]',
            suffix=".json",
        )
        self.assertFalse(fix_author_from_url(items[0]))
        self.assertEqual(items[0].author.screen_name, "same")

    def test_no_url_is_noop(self):
        items = parse_text('[{"id":"1","text":"hi","screen_name":"bob"}]', suffix=".json")
        self.assertFalse(fix_author_from_url(items[0]))


class DedupeTests(unittest.TestCase):
    def test_duplicate_ids_collapse(self):
        text = '{"id": "1", "text": "a", "screen_name": "x"}\n{"id": "1", "text": "a", "screen_name": "x"}\n'
        items = parse_text(text, suffix=".jsonl")
        self.assertEqual(len(items), 1)

    def test_missing_id_hashes_content(self):
        text = '[{"text": "same", "screen_name": "x"}, {"text": "same", "screen_name": "x"}]'
        items = parse_text(text, suffix=".json")
        self.assertEqual(len(items), 1)
        self.assertTrue(items[0].key)


if __name__ == "__main__":
    unittest.main()
