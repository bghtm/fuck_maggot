import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fuck_maggot.classify import (
    DEFAULT_WEIGHTS,
    Classifier,
    aggression,
    bot_heuristics,
    normalize,
    squeeze,
)
from fuck_maggot.config import load_config
from fuck_maggot.lexicon import DEFAULT_ENTRIES, load_for, parse_entries
from fuck_maggot.models import Author, Item

REPO_ROOT = Path(__file__).resolve().parents[1]

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)


def entries(*specs):
    got, warnings = parse_entries(list(specs))
    assert not warnings, warnings
    return got


def make_item(text, author=None, item_id="t1"):
    return Item(
        id=item_id,
        text=text,
        author=author or Author(id="u1", screen_name="u1"),
        created_at=NOW,
    )


class ShippedLexiconTests(unittest.TestCase):
    """磁盘上的 lexicon.toml 才是真正生效的那份，不能跟内置词表脱节。"""

    def test_descriptive_nouns_are_not_in_shipped_lexicon(self):
        cfg = load_config(REPO_ROOT)
        entries, _ = load_for(cfg)
        patterns = {e.pattern for e in entries}
        for word in ("自恨跨", "truscum", "transmed"):
            self.assertNotIn(word, patterns, f"{word} 不应该还在词表里")

    def test_animal_and_filth_insults(self):
        """野狗 / 吃屎 / 磕药 这一类也要判。"""
        cfg = load_config(REPO_ROOT)
        entries, _ = load_for(cfg)
        clf = Classifier(
            entries, weights=cfg.weights, min_score_review=2.0, min_score_block=6.0
        )
        cases = {
            "你这个野狗": "野狗",
            "疯狗一样": "疯狗",
            "你这种狗东西": "狗东西",
            "畜生": "畜生",
            "去吃屎吧": "吃屎",
            "你又磕药了": "磕药",
            "你又嗑药了": "嗑药",
        }
        for text, hint in cases.items():
            verdict = clf.classify(Item(id="x", text=text, author=Author(id="u", screen_name="a")))
            self.assertIn("仇恨", verdict.labels, f"{text}（{hint}）没命中")
            self.assertGreaterEqual(verdict.score, 2.0, text)

    def test_misgendering_directed_at_someone(self):
        """「你是男的」这类误称要判，但自述「我是男的」不能被误杀。"""
        cfg = load_config(REPO_ROOT)
        entries, _ = load_for(cfg)
        clf = Classifier(
            entries, weights=cfg.weights, min_score_review=2.0, min_score_block=6.0
        )
        for text in ("你是男的", "你就是个男的", "他其实是男的", "你装女的吧"):
            verdict = clf.classify(Item(id="x", text=text, author=Author(id="u", screen_name="a")))
            self.assertIn("顺蛆", verdict.labels, text)
            self.assertGreaterEqual(verdict.score, 3.0, text)
            self.assertNotEqual(verdict.suggested, "ignore", text)

        # 自述/泛泛而谈：打标签但不要求处理
        for text in ("我是男的，所以懂", "男的都这样"):
            verdict = clf.classify(Item(id="x", text=text, author=Author(id="u", screen_name="a")))
            self.assertLess(verdict.score, 2.0, text)
            self.assertEqual(verdict.suggested, "ignore", text)

    def test_identity_denial_is_high_sensitivity(self):
        """「你永远是男的」「变不成女人」这类身份否定 —— 用户点名要高敏感。"""
        cfg = load_config(REPO_ROOT)
        entries, _ = load_for(cfg)
        clf = Classifier(
            entries, weights=cfg.weights, min_score_review=2.0, min_score_block=6.0
        )
        for text in (
            "你永远是男的，变不成女人",
            "男的变不成女人",
            "永远都是个男的",
            "改不了性别",
            "你不可能变成真正的女人",
            "永远不可能成为真正的女人",
            "成不了真正的女人",
        ):
            verdict = clf.classify(make_item(text))
            self.assertIn("顺蛆", verdict.labels, text)
            self.assertGreaterEqual(verdict.score, 4.0, text)
            self.assertNotEqual(verdict.suggested, "ignore", text)

        # 「不可能成为女性主义者」是在说立场，不是否定身份，别误伤
        verdict = clf.classify(make_item("她不可能成为女性主义者"))
        self.assertEqual(verdict.labels, [])

    def test_male_word_is_masked_but_not_queued(self):
        """「男的」要被糊成 `**`，但自述不该被拉进复核队列。"""
        cfg = load_config(REPO_ROOT)
        entries, _ = load_for(cfg)
        clf = Classifier(
            entries, weights=cfg.weights, min_score_review=2.0, min_score_block=6.0
        )
        verdict = clf.classify(make_item("我是男的，所以懂"))
        self.assertEqual(verdict.suggested, "ignore")
        self.assertLess(verdict.score, 2.0)
        from fuck_maggot.mask import mask_text

        self.assertEqual(mask_text("我是男的，所以懂", entries), "我是**，所以懂")

    def test_new_words_are_hit(self):
        """这一批是用户点名要加的词，别在后续整理里被删掉。"""
        cfg = load_config(REPO_ROOT)
        entries, _ = load_for(cfg)
        clf = Classifier(
            entries, weights=cfg.weights, min_score_review=2.0, min_score_block=6.0
        )
        cases = {
            "你就是个烂屁股": "slur",
            "张开你的屁眼": "slur",
            "你还没我家狗活的长": "threat",
            "你还没我家狗活得长": "threat",
            "你们这种人活不过30岁": "threat",
            "还能活几年啊": "threat",
            "跨÷又在跳": "transphobia",
            "跨➗ 滚": "transphobia",
        }
        for text, category in cases.items():
            verdict = clf.classify(Item(id="x", text=text, author=Author(id="u", screen_name="a")))
            got = {s.category for s in verdict.signals}
            self.assertIn(category, got, f"{text} 应该命中 {category}，实际 {got}")
            self.assertGreater(verdict.score, 0, text)

    def test_gun_chuguo_stays_opinion_only(self):
        """「滚出国」跟「滚出中国」同级：打标签，但不单独触发拉黑。"""
        cfg = load_config(REPO_ROOT)
        entries, _ = load_for(cfg)
        clf = Classifier(
            entries, weights=cfg.weights, min_score_review=2.0, min_score_block=6.0
        )
        verdict = clf.classify(
            Item(id="x", text="不爱就滚出国", author=Author(id="u", screen_name="a"))
        )
        self.assertIn("粉蛆", verdict.labels)
        self.assertEqual(verdict.suggested, "review")

    def test_shipped_lexicon_matches_builtin_count(self):
        from fuck_maggot.config import load_config
        from fuck_maggot.lexicon import DEFAULT_ENTRIES, load_lexicon

        cfg = load_config(REPO_ROOT)
        # 只比**内置那份**（lexicon.toml）；lexicon.custom.toml 是用户自己加的，
        # 数量本来就会变，不该让它把这条测试顶掉
        entries, _ = load_lexicon(cfg.lexicon_path)
        self.assertEqual(
            len(entries),
            len(DEFAULT_ENTRIES),
            "lexicon.toml 跟内置词表不同步，跑一下 lexicon reset",
        )


class AggressionTests(unittest.TestCase):
    """弱黑话（跨出/跨区）+ 攻击语气 → 直接进建议拉黑；正常讨论不受影响。

    注意：这里用**内置默认词表**，不读项目根目录的 lexicon.toml ——
    那是用户自己的配置（比如把「跨出」权重从 1.0 调到 4.5），
    拿它测引擎行为会一改词表就红。
    """

    def setUp(self):
        ents, _ = parse_entries(list(DEFAULT_ENTRIES))
        self.clf = Classifier(
            ents,
            weights=dict(DEFAULT_WEIGHTS),
            min_score_review=2.0,
            min_score_block=6.0,
        )

    def test_attacking_dogwhistle_reaches_block(self):
        for text in (
            "跨出你这种恶心东西",
            "跨出狗别叫了",
            "跨区都给我滚",
            "跨出蛆就是欠骂",
        ):
            verdict = self.clf.classify(make_item(text))
            self.assertEqual(verdict.suggested, "block", f"{text} → {verdict.score}")
            self.assertTrue(verdict.locked, text)

    def test_neutral_dogwhistle_stays_low(self):
        for text in (
            "跨出舒适区你才能成长",
            "跨区通勤很累",
            "跨区作业要注意安全",
            "这个跨出政策我不认同",
        ):
            verdict = self.clf.classify(make_item(text))
            self.assertNotEqual(verdict.suggested, "block", f"{text} → {verdict.score}")
            self.assertFalse(verdict.locked, text)

    def test_aggression_helper(self):
        self.assertGreaterEqual(aggression("跨出你这种恶心东西")[0], 1.5)
        self.assertLess(aggression("跨出舒适区你才能成长")[0], 1.5)
        self.assertEqual(aggression("跨区通勤很累")[0], 0)


class NormalizeTests(unittest.TestCase):
    def test_squeeze_removes_padding(self):
        self.assertEqual(squeeze(normalize("跨 畜")), "跨畜")
        self.assertEqual(squeeze(normalize("跨.畜")), "跨畜")
        self.assertEqual(squeeze(normalize("跨\u200b畜")), "跨畜")
        self.assertEqual(squeeze(normalize("跨*畜")), "跨畜")

    def test_nfkc_lowercases(self):
        self.assertEqual(normalize("TRANNy"), "tranny")
        self.assertEqual(normalize("ＡＢＣ"), "abc")


class LexiconMatchTests(unittest.TestCase):
    def setUp(self):
        self.entries = entries(
            {
                "id": "zh.kuachu",
                "category": "transphobia",
                "tier": "harassment",
                "kind": "substring",
                "pattern": "跨畜",
                "weight": 5.0,
            },
            {
                "id": "en.rope",
                "category": "threat",
                "tier": "harassment",
                "kind": "word",
                "pattern": "rope",
                "weight": 3.0,
            },
        )
        self.clf = Classifier(self.entries)

    def test_substring_hit(self):
        verdict = self.clf.classify(make_item("你们这些跨畜"))
        self.assertEqual(verdict.harassment, 5.0)
        self.assertEqual(verdict.suggested, "review")

    def test_obfuscated_still_hits(self):
        for text in ("跨 畜", "跨.畜", "跨\u200b畜", "跨*畜"):
            verdict = self.clf.classify(make_item(text))
            self.assertGreaterEqual(verdict.harassment, 5.0, text)

    def test_obfuscated_gets_bonus(self):
        clean = self.clf.classify(make_item("跨畜"))
        dotted = self.clf.classify(make_item("跨.畜"))
        self.assertGreater(dotted.harassment, clean.harassment)

    def test_word_boundary_no_false_positive(self):
        # europe 里含 rope，但按词边界不该命中
        verdict = self.clf.classify(make_item("I lived in Europe for a year"))
        self.assertEqual(verdict.harassment, 0.0)

    def test_word_hit(self):
        verdict = self.clf.classify(make_item("go rope yourself"))
        self.assertGreaterEqual(verdict.harassment, 3.0)

    def test_benign_is_zero(self):
        verdict = self.clf.classify(make_item("谢谢你的分享，学到了"))
        self.assertEqual(verdict.score, 0.0)
        self.assertEqual(verdict.suggested, "ignore")
        self.assertEqual(verdict.signals, [])


class OpinionTierTests(unittest.TestCase):
    def setUp(self):
        self.entries = entries(
            {
                "id": "op.laobao",
                "category": "opinion",
                "tier": "opinion",
                "kind": "substring",
                "pattern": "劳保跨",
                "weight": 3.0,
            }
        )

    def test_opinion_lands_in_review(self):
        verdict = Classifier(self.entries).classify(make_item("我觉得劳保跨那套说法站不住"))
        self.assertEqual(verdict.harassment, 0.0)
        self.assertGreater(verdict.opinion, 0.0)
        self.assertEqual(verdict.suggested, "review")
        self.assertTrue(verdict.opinion_only)

    def test_opinion_can_never_suggest_block(self):
        huge = entries(
            {
                "id": "op.big",
                "category": "opinion",
                "tier": "opinion",
                "kind": "substring",
                "pattern": "自恨跨",
                "weight": 20.0,
            }
        )
        verdict = Classifier(huge).classify(make_item("自恨跨 自恨跨 自恨跨"))
        self.assertEqual(verdict.harassment, 0.0)
        self.assertGreater(verdict.score, 6.0)
        # 分够了，但只因为它来自观点词 —— 依旧不许建议拉黑
        self.assertEqual(verdict.suggested, "review")


class ScoreStackingTests(unittest.TestCase):
    def test_multi_category_bonus(self):
        ents = entries(
            {"id": "a", "category": "slur", "tier": "harassment",
             "kind": "substring", "pattern": "跨畜", "weight": 2.0},
            {"id": "b", "category": "threat", "tier": "harassment",
             "kind": "substring", "pattern": "去死", "weight": 2.0},
        )
        verdict = Classifier(ents).classify(make_item("跨畜去死"))
        self.assertAlmostEqual(verdict.harassment, 5.2, places=2)  # 4.0 + 1.2 加成
        self.assertIn("multi_category", verdict.codes)

    def test_repeat_offender_bonus(self):
        ents = entries(
            {"id": "a", "category": "slur", "tier": "harassment",
             "kind": "substring", "pattern": "人妖", "weight": 4.0}
        )
        clf = Classifier(ents)
        first = clf.classify(make_item("人妖"), prior_hostile=0)
        third = clf.classify(make_item("人妖"), prior_hostile=2)
        self.assertAlmostEqual(first.harassment, 4.0, places=2)
        self.assertAlmostEqual(third.harassment, 4.0 + 3.6, places=2)  # repeat 1.8 × 2
        self.assertIn("repeat", third.codes)

    def test_repeat_bonus_capped(self):
        ents = entries(
            {"id": "a", "category": "slur", "tier": "harassment",
             "kind": "substring", "pattern": "人妖", "weight": 1.0}
        )
        clf = Classifier(ents)
        capped = clf.classify(make_item("人妖"), prior_hostile=50)
        expected = 1.0 + 1.8 * 3
        self.assertAlmostEqual(capped.harassment, expected, places=2)


class BotHeuristicTests(unittest.TestCase):
    def test_fresh_empty_account_scores(self):
        author = Author(
            id="1",
            screen_name="abc12345678",
            followers=0,
            following=900,
            tweets=2,
            created_at=NOW - timedelta(days=5),
            default_avatar=True,
        )
        score, reasons = bot_heuristics(author, NOW)
        self.assertGreaterEqual(score, 0.6)
        self.assertTrue(reasons)

    def test_established_account_is_clean(self):
        author = Author(
            id="2",
            screen_name="someone_nice",
            followers=1200,
            following=300,
            tweets=5000,
            created_at=datetime(2015, 1, 1, tzinfo=timezone.utc),
            bio="hi",
        )
        score, reasons = bot_heuristics(author, NOW)
        self.assertEqual(score, 0.0)
        self.assertEqual(reasons, [])

    def test_unknown_author_is_not_penalized(self):
        score, reasons = bot_heuristics(Author(id="3", screen_name="x"), NOW)
        self.assertEqual(score, 0.0)
        self.assertEqual(reasons, [])


class ThresholdTests(unittest.TestCase):
    def test_custom_thresholds(self):
        ents = entries(
            {"id": "a", "category": "slur", "tier": "harassment",
             "kind": "substring", "pattern": "跨畜", "weight": 3.0}
        )
        low = Classifier(ents, min_score_review=1.0, min_score_block=3.0)
        high = Classifier(ents, min_score_review=5.0, min_score_block=9.0)
        self.assertEqual(low.classify(make_item("跨畜")).suggested, "block")
        self.assertEqual(high.classify(make_item("跨畜")).suggested, "ignore")


class NationalismTests(unittest.TestCase):
    def test_default_lexicon_ships_nationalism_as_opinion(self):
        from fuck_maggot.lexicon import default_entries

        entries = default_entries()
        nat = [e for e in entries if e.category == "nationalism"]
        self.assertTrue(nat, "词表里应该有 nationalism 类别")
        self.assertTrue(all(e.tier == "opinion" for e in nat))

    def test_nationalism_never_blocks(self):
        from fuck_maggot.lexicon import default_entries

        clf = Classifier(default_entries())
        item = make_item("无脑爱国 大是大非 屁股歪 递刀子 非蠢即坏")
        verdict = clf.classify(item)
        self.assertEqual(verdict.harassment, 0.0)
        self.assertGreater(verdict.opinion, 0.0)
        self.assertEqual(verdict.suggested, "review")
        self.assertTrue(verdict.opinion_only)

    def test_slur_tier_still_can_stack(self):
        """汉奸/卖国贼 是扣帽子式辱骂，属行为层，能叠加但有上限。"""
        from fuck_maggot.lexicon import default_entries

        clf = Classifier(default_entries())
        verdict = clf.classify(make_item("你就是个汉奸卖国贼"))
        self.assertGreater(verdict.harassment, 0.0)
        self.assertNotEqual(verdict.suggested, "block")  # 单条不够 6 分


class KuaAndProfanityTests(unittest.TestCase):
    """「跨」前缀黑话 + 中文骂人词。重点是别把正常用法误伤。"""

    def setUp(self):
        from fuck_maggot.lexicon import default_entries

        self.clf = Classifier(default_entries())

    def test_kua_pinyin_obfuscation(self):
        for text in ("跨chu", "跨 chù", "这个跨chu又来了"):
            verdict = self.clf.classify(make_item(text))
            self.assertGreaterEqual(verdict.harassment, 4.5, text)

    def test_kua_suffix_slur(self):
        for text in ("这个跨子又来了", "跨蛆滚", "跨➗"):
            verdict = self.clf.classify(make_item(text))
            self.assertGreaterEqual(verdict.harassment, 4.5, text)

    def test_kuaqu_is_only_weak_evidence(self):
        verdict = self.clf.classify(make_item("明天跨区搬家，东西有点多"))
        self.assertLess(verdict.score, 2.0)
        self.assertEqual(verdict.suggested, "ignore")

    def test_kuachu_is_only_weak_evidence(self):
        verdict = self.clf.classify(make_item("勇敢跨出舒适区"))
        self.assertLess(verdict.score, 2.0)

    def test_profanity_each_reaches_review(self):
        cases = {"婊子": 4.0, "傻逼": 3.5, "傻b": 3.5, "脑残": 3.0, "死妈": 4.0}
        for text, floor in cases.items():
            verdict = self.clf.classify(make_item(text))
            self.assertGreaterEqual(verdict.harassment, floor, text)
            self.assertEqual(verdict.suggested, "review", text)

    def test_profanity_cluster_is_capped_per_category(self):
        verdict = self.clf.classify(make_item("傻逼 婊子 死妈"))
        self.assertAlmostEqual(verdict.harassment, 4.5, places=2)
        self.assertEqual(verdict.suggested, "review")

    def test_profanity_plus_transphobia_blocks(self):
        verdict = self.clf.classify(make_item("跨畜 傻逼"))
        self.assertGreaterEqual(verdict.harassment, 6.0)
        self.assertEqual(verdict.suggested, "block")

    def test_nt_is_weak_because_of_windows_nt(self):
        verdict = self.clf.classify(make_item("Windows NT 内核"))
        self.assertLess(verdict.score, 2.0)


class LabelTests(unittest.TestCase):
    """可疑标签：粉蛆 / 劳保 / 自恨 / 仇恨。"""

    def setUp(self):
        from fuck_maggot.lexicon import default_entries

        self.clf = Classifier(default_entries())

    def test_nationalist_slur_is_pink(self):
        verdict = self.clf.classify(make_item("你这个汉奸"))
        self.assertEqual(verdict.labels, ["粉蛆"])

    def test_nationalism_marker_gets_pink_only(self):
        verdict = self.clf.classify(make_item("大是大非面前你站哪边"))
        self.assertEqual(verdict.labels, ["粉蛆"])
        self.assertEqual(verdict.harassment, 0.0)

    def test_just_dont_betray_the_country_is_pink(self):
        """「只要不叛国就行」这类底线话术 —— 把爱国降成唯一标准，标签打粉蛆。"""
        for text in (
            "不叛国就行",
            "只要不叛国就行",
            "不反华就行吧",
            "不繁华就行",          # 反华的拼音错别字
            "只要不辱华就可以了",
            "不卖国就成",
        ):
            verdict = self.clf.classify(make_item(text))
            self.assertIn("粉蛆", verdict.labels, text)
            self.assertGreaterEqual(verdict.score, 2.0, text)

    def test_bottom_line_phrase_needs_the_tail(self):
        """光有「叛国」这两个字不算 —— 得是「不 X 就行」那个句式。"""
        verdict = self.clf.classify(make_item("叛国罪的量刑挺重的"))
        self.assertNotIn("粉蛆", verdict.labels)

    def test_henguo_and_fenlie(self):
        """「恨国」「分裂」这类扣帽用语 → 粉蛆。"""
        for text in ("你这恨国党", "又在分裂国家了"):
            verdict = self.clf.classify(make_item(text))
            self.assertIn("粉蛆", verdict.labels, text)
        # 「分裂」单用歧义大，但也要进复核队列
        verdict = self.clf.classify(make_item("这个圈子早就分裂成两派了"))
        self.assertGreaterEqual(verdict.score, 2.0)

    def test_maiyin_is_slur(self):
        verdict = self.clf.classify(make_item("你他妈就是出来卖淫的"))
        self.assertGreaterEqual(verdict.score, 2.0)
        self.assertIn("仇恨", verdict.labels)

    def test_chou_needs_a_target(self):
        """「丑」只在冲着人说的语境里算，正常用词不该被标。"""
        for text in ("你长得真丑", "丑八怪一个"):
            verdict = self.clf.classify(make_item(text))
            self.assertGreaterEqual(verdict.score, 2.0, text)
        for text in ("小丑竟是我自己", "丑陋的嘴脸", "丑时三刻", "出丑了"):
            verdict = self.clf.classify(make_item(text))
            self.assertLess(verdict.score, 2.0, text)

    def test_antitrans_slur_is_shun(self):
        """反跨辱骂 → 顺蛆（不再额外叠仇恨）。"""
        verdict = self.clf.classify(make_item("跨畜"))
        self.assertEqual(verdict.labels, ["顺蛆"])
        self.assertGreater(verdict.harassment, 0.0)

    def test_laobao_label(self):
        verdict = self.clf.classify(make_item("劳保跨那套说法站不住"))
        self.assertEqual(verdict.labels, ["劳保"])

    def test_selfhate_nouns_are_not_sensitive(self):
        """自恨跨 / truscum 这类只是描述性名词，不该当成敏感词。"""
        for text in ("truscum 又来指导了", "自恨跨又在跳", "transmed 那套说法"):
            verdict = self.clf.classify(make_item(text))
            self.assertEqual(verdict.score, 0.0, text)
            self.assertEqual(verdict.labels, [], text)
            self.assertNotEqual(verdict.suggested, "block", text)

    def test_generic_profanity_is_hate(self):
        verdict = self.clf.classify(make_item("你就是个婊子"))
        self.assertEqual(verdict.labels, ["仇恨"])

    def test_benign_has_no_labels(self):
        verdict = self.clf.classify(make_item("谢谢你的分享"))
        self.assertEqual(verdict.labels, [])

    def test_xiaofenhong_is_not_a_keyword(self):
        from fuck_maggot.lexicon import default_entries

        patterns = {e.pattern for e in default_entries()}
        self.assertNotIn("小粉红", patterns)

    def test_national_slurs_present(self):
        from fuck_maggot.lexicon import default_entries

        patterns = {e.pattern for e in default_entries()}
        for word in ("殖人", "反贼", "汉奸", "卖国贼", "慕洋犬", "双标狗"):
            self.assertIn(word, patterns, word)


class DogwhistleTests(unittest.TestCase):
    """弱黑话（跨区/跨出）+ 辱骂同现 → 加分且锁定为不可忽略。"""

    def setUp(self):
        from fuck_maggot.lexicon import default_entries

        self.clf = Classifier(default_entries())

    def test_weak_word_alone_is_ignorable(self):
        verdict = self.clf.classify(make_item("明天跨区搬家，东西有点多"))
        self.assertFalse(verdict.locked)
        self.assertEqual(verdict.suggested, "ignore")

    def test_weak_word_plus_abuse_is_locked(self):
        verdict = self.clf.classify(make_item("你这种跨区就是傻逼"))
        self.assertTrue(verdict.locked)
        self.assertIn("dogwhistle", verdict.codes)
        self.assertNotEqual(verdict.suggested, "ignore")
        self.assertGreaterEqual(verdict.harassment, 6.0)

    def test_locked_never_lands_in_ignore(self):
        # 弱词 + 一个很轻的辱骂，总分不高，但锁定后至少进复核
        ents = entries(
            {"id": "w", "category": "transphobia", "tier": "harassment",
             "kind": "substring", "pattern": "跨区", "weight": 1.5},
            {"id": "m", "category": "slur", "tier": "harassment",
             "kind": "substring", "pattern": "傻", "weight": 2.0},
        )
        clf = Classifier(ents, min_score_review=2.0, min_score_block=99.0)
        verdict = clf.classify(make_item("跨区傻"))
        self.assertTrue(verdict.locked)
        self.assertEqual(verdict.suggested, "review")


if __name__ == "__main__":
    unittest.main()
