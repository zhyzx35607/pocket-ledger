"""通过统一 CLI 验证疑似重复交易候选报告。"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from pocket_ledger.store import Ledger


ROOT = Path(__file__).resolve().parents[1]


class DuplicateReviewCliTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.temp.name) / "账本.sqlite3")
        self.env = os.environ.copy()
        self.env["PYTHONPATH"] = str(ROOT) + os.pathsep + self.env.get("PYTHONPATH", "")
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"

    def tearDown(self):
        self.temp.cleanup()

    def run_cli(self):
        return subprocess.run(
            [sys.executable, "-m", "pocket_ledger", "transaction", "duplicate-review", "--db", self.db],
            cwd=ROOT,
            env=self.env,
            text=True,
            capture_output=True,
        )

    def test_lists_candidate_records_and_leaves_ledger_unchanged(self):
        ledger = Ledger(self.db)
        first = ledger.add_transaction("2026-01-02", "Blue Cafe", -1250, "餐饮", note="午餐")
        second = ledger.add_transaction("2026-01-02", "Blue Cafe", -1250, "餐饮", note="外带")
        ledger.add_transaction("2026-01-03", "Other Cafe", -1250, "餐饮")
        with ledger._connection() as db:
            db.execute(
                "UPDATE transactions SET source_name = ? WHERE id = ?",
                ("bank.csv", first["id"]),
            )
        before = ledger.transactions()

        result = self.run_cli()

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("候选组 1｜2026-01-02｜Blue Cafe｜CNY 12.50", result.stdout)
        self.assertIn(f"交易 #{first['id']}｜2026-01-02｜Blue Cafe｜来源：bank.csv", result.stdout)
        self.assertIn(f"交易 #{second['id']}｜2026-01-02｜Blue Cafe", result.stdout)
        self.assertIn("只读，未修改账本数据", result.stdout)
        self.assertEqual(ledger.transactions(), before)

    def test_empty_ledger_reports_no_candidates(self):
        result = self.run_cli()

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("暂无疑似重复交易候选", result.stdout)
        self.assertIn("只读，未修改账本数据", result.stdout)


if __name__ == "__main__":
    unittest.main()
