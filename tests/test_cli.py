import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from fuck_maggot.cli import main
from fuck_maggot.store import Store

FIXTURE = Path(__file__).parent / "fixtures" / "sample_capture.json"


class CliFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = self.root / "data" / "maggot.db"

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args) -> tuple[int, str]:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = main(["--root", str(self.root), *args])
        return code, buffer.getvalue()

    def test_full_flow(self):
        code, out = self.run_cli("doctor")
        self.assertEqual(code, 0)
        self.assertIn("dry_run", out)

        code, out = self.run_cli("import", str(FIXTURE))
        self.assertEqual(code, 0)
        self.assertIn("新增 7", out)

        code, out = self.run_cli("import", str(FIXTURE))
        self.assertEqual(code, 0)
        self.assertIn("新增 0", out)

        code, out = self.run_cli("classify")
        self.assertEqual(code, 0)
        self.assertIn("建议拉黑 1", out)

        with Store(self.db) as store:
            stats = store.stats()
        self.assertEqual(stats["items"], 7)
        self.assertEqual(stats["block"], 1)
        self.assertEqual(stats["review"], 4)
        self.assertEqual(stats["ignore"], 2)

        code, out = self.run_cli("review", "--only", "block")
        self.assertEqual(code, 0)

        code, out = self.run_cli("apply", "--action", "block", "--min-score", "0", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("干跑", out)

        code, out = self.run_cli("report", "--format", "markdown")
        self.assertEqual(code, 0)
        reports = list((self.root / "data").glob("report-*.md"))
        self.assertEqual(len(reports), 1)
        text = reports[0].read_text(encoding="utf-8")
        self.assertIn("建议拉黑", text)
        self.assertIn("干跑", text)

    def test_live_without_yes_is_refused(self):
        self.run_cli("import", str(FIXTURE))
        self.run_cli("classify")
        code, _ = self.run_cli("apply", "--action", "block", "--min-score", "0")
        self.assertEqual(code, 2)

    def test_report_formats(self):
        self.run_cli("import", str(FIXTURE))
        self.run_cli("classify")
        for fmt, ext in (("jsonl", "jsonl"), ("blocklist", "txt")):
            code, _ = self.run_cli("report", "--format", fmt)
            self.assertEqual(code, 0)
            self.assertTrue(list((self.root / "data").glob(f"report-*.{ext}")))

    def test_lexicon_reset_then_check(self):
        code, _ = self.run_cli("lexicon", "reset")
        self.assertEqual(code, 0)
        self.assertTrue((self.root / "lexicon.toml").exists())

        code, out = self.run_cli("lexicon", "check")
        self.assertEqual(code, 0)
        self.assertIn("可用", out)

    def test_report_on_empty_db(self):
        code, _ = self.run_cli("report")
        self.assertEqual(code, 0)

    def test_classify_without_items(self):
        code, out = self.run_cli("classify")
        self.assertEqual(code, 0)
        self.assertIn("没有待判定", out)


if __name__ == "__main__":
    unittest.main()
