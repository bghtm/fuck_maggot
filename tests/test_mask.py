import unittest

from fuck_maggot.lexicon import parse_entries
from fuck_maggot.mask import mask_evidence, mask_text


def make_entries(*specs):
    got, warnings = parse_entries(list(specs))
    assert not warnings, warnings
    return got


ENTRIES = make_entries(
    {"id": "a", "category": "transphobia", "tier": "harassment",
     "kind": "substring", "pattern": "跨畜", "weight": 5.0},
    {"id": "b", "category": "slur", "tier": "harassment",
     "kind": "word", "pattern": "tranny", "weight": 5.0},
    {"id": "c", "category": "threat", "tier": "harassment",
     "kind": "regex", "pattern": "去死", "weight": 4.0},
    # mask=True：权重低于打码线也打码
    {"id": "d", "category": "transphobia", "tier": "harassment",
     "kind": "substring", "pattern": "男的", "weight": 1.5, "mask": True},
    {"id": "e", "category": "transphobia", "tier": "harassment",
     "kind": "regex", "pattern": "(?:男的)?变不成女人", "weight": 5.0},
)


class MaskTests(unittest.TestCase):
    def test_links_are_not_masked(self):
        """链接整段不脱敏：URL 里不该出现星号，链接还得能点。"""
        cases = [
            "你是在找 https://bghtm.github.io/guichu/#/work/gc08",
            "bghtm.github.io/guichu/#/work/gc08",
            "看 www.example.com/tranny 这个",
        ]
        for text in cases:
            self.assertEqual(mask_text(text, ENTRIES), text, text)

        # 链接外的照样打码
        self.assertEqual(
            mask_text("跨畜 https://x.com/a/status/1 去死", ENTRIES),
            "跨* https://x.com/a/status/1 去*",
        )

    def test_chinese_keeps_first_char(self):
        self.assertEqual(mask_text("你这个跨畜", ENTRIES), "你这个跨*")

    def test_english_keeps_two_chars(self):
        self.assertEqual(mask_text("you tranny", ENTRIES), "you tr****")

    def test_regex_is_masked(self):
        self.assertEqual(mask_text("赶紧去死", ENTRIES), "赶紧去*")

    def test_mask_flag_masks_regardless_of_weight(self):
        """「男的」权重只有 1.5（低于打码线 2.0），但 mask 词条照样整词打掉。"""
        self.assertEqual(mask_text("我是男的，所以懂", ENTRIES), "我是**，所以懂")
        self.assertEqual(mask_text("男的都这样", ENTRIES), "**都这样")

    def test_mask_flag_absorbs_longer_hits(self):
        """硬打码的词落在更长的命中里时，整段都打掉（不留「男的」两个字）。"""
        out = mask_text("男的变不成女人", ENTRIES)
        self.assertNotIn("男", out)
        self.assertIn("*", out)

    def test_loose_spacing_is_masked(self):
        for text in ("跨 畜 吧", "跨.畜", "跨*畜", "跨\u200b畜"):
            out = mask_text(text, ENTRIES)
            self.assertNotIn("畜", out, text)
            self.assertIn("*", out, text)

    def test_no_hit_untouched(self):
        text = "谢谢你的分享"
        self.assertEqual(mask_text(text, ENTRIES), text)

    def test_empty(self):
        self.assertEqual(mask_text("", ENTRIES), "")

    def test_evidence_is_masked(self):
        self.assertEqual(
            mask_evidence("[transphobia] 跨畜", ENTRIES), "[transphobia] 跨*"
        )

    def test_evidence_keeps_category_label(self):
        # 类别名里也可能含命中词（反跨侮辱 vs 反跨），不能把类别打码
        labelled = make_entries(
            {"id": "op.fankua", "category": "opinion", "tier": "opinion",
             "kind": "substring", "pattern": "反跨", "weight": 2.0}
        )
        self.assertEqual(
            mask_evidence("[反跨侮辱] 跨畜 + [威胁] 去死", labelled),
            "[反跨侮辱] 跨畜 + [威胁] 去死",
        )

    def test_idempotent(self):
        once = mask_text("跨畜 和 tranny", ENTRIES)
        self.assertEqual(mask_text(once, ENTRIES), once)

    def test_multiple_hits(self):
        out = mask_text("跨畜 还 tranny 去死", ENTRIES)
        for word in ("畜", "tranny", "死"):
            self.assertNotIn(word, out)

    def test_empty_entry_list(self):
        self.assertEqual(mask_text("跨畜", []), "跨畜")

    def test_weak_entries_are_not_masked(self):
        weak = make_entries(
            {"id": "w", "category": "transphobia", "tier": "harassment",
             "kind": "substring", "pattern": "跨出", "weight": 1.0}
        )
        # 1.0 分的词不打码，否则「跨出一步」会被打成「跨**一步」
        self.assertEqual(mask_text("勇敢跨出一步", weak), "勇敢跨出一步")


if __name__ == "__main__":
    unittest.main()
