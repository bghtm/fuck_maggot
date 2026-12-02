"""校验脚本里内嵌的 JS 词表和 Python 词表一致。

`userscript/fuck_maggot_capture.user.js` 顶部有一段由 `tools/gen_js_lexicon.py`
生成的 `const LEXICON = [...]`。它是**脚本脱离软件独立工作**的前提，
所以两边一旦不同步（改了词表忘了重跑生成器），测试必须红。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import unittest

from fuck_maggot.config import load_config
from fuck_maggot.lexicon import DEFAULT_ENTRIES, label_of, load_for, parse_entries

ROOT = Path(__file__).resolve().parents[1]
USERSCRIPT = ROOT / "extension" / "content.js"

START = "// ==MAGGOT-LEXICON-START=="
END = "// ==MAGGOT-LEXICON-END=="

ROW_RE = re.compile(r"^\s*(\{.*\}),\s*$", re.MULTILINE)


def js_rows() -> list[dict]:
    text = USERSCRIPT.read_text(encoding="utf-8")
    block = text.split(START, 1)[1].split(END, 1)[0]
    rows = []
    for line in block.splitlines():
        match = ROW_RE.match(line)
        if match:
            rows.append(json.loads(match.group(1)))
    return rows


class JsLexiconTests(unittest.TestCase):
    def setUp(self) -> None:
        # 和生成器用同一个来源：优先 lexicon.toml，没有就用内置默认
        try:
            cfg = load_config(ROOT)
            entries, _ = load_for(cfg)
        except Exception:  # noqa: BLE001
            entries = []
        self.py_entries = entries or parse_entries(list(DEFAULT_ENTRIES))[0]
        self.js_entries = js_rows()

    def test_same_count(self):
        self.assertEqual(
            len(self.js_entries),
            len(self.py_entries),
            "JS 词表条数对不上，重跑 python tools/gen_js_lexicon.py",
        )

    def test_same_ids_and_patterns(self):
        py = {entry.id: entry for entry in self.py_entries}
        js = {row["i"]: row for row in self.js_entries}
        self.assertEqual(sorted(py), sorted(js), "词条 id 不一致，重跑生成器")
        for entry_id, entry in py.items():
            row = js[entry_id]
            self.assertEqual(row["p"], entry.pattern, f"{entry_id} pattern 不一致")
            self.assertEqual(row["c"], entry.category, f"{entry_id} category 不一致")
            self.assertEqual(row["t"], entry.tier, f"{entry_id} tier 不一致")
            self.assertEqual(row["k"], entry.kind, f"{entry_id} kind 不一致")
            self.assertAlmostEqual(float(row["w"]), float(entry.weight), places=2)
            self.assertEqual(row["l"], label_of(entry) or "", f"{entry_id} label 不一致")
            # mask 词条（「男的」这种）两边必须一致，否则页面上不糊、软件里糊
            self.assertEqual(
                bool(row.get("m")), bool(getattr(entry, "mask", False)),
                f"{entry_id} mask 标记不一致，重跑生成器",
            )

    def test_weights_block_present(self):
        text = USERSCRIPT.read_text(encoding="utf-8")
        for key in ("dogwhistle_aggressive", "aggression_gate", "multi_category", "opinion"):
            self.assertIn(key, text, f"脚本里缺权重 {key}")

    def test_badge_engine_does_not_need_server(self):
        """脚本自己就能打分：不该再出现 /api/score 的调用。"""
        text = USERSCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("/api/score", text)
        self.assertIn("function scoreText", text)
        self.assertIn("function maskText", text)


if __name__ == "__main__":
    unittest.main()
