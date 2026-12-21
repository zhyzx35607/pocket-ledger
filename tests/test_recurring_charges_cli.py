"""通过统一 CLI 验证重复扣款候选及按币种的月度汇总。"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

from pocket_ledger.store import Ledger


ROOT = Path(__file__).resolve().parents[1]


class RecurringChargesCliTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "账本.sqlite3"
        self.env = os.environ.copy()
        self.env["PYTHONPATH"] = str(ROOT) + os.pathsep + self.env.get("PYTHONPATH", "")
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"

    def tearDown(self):
        self.temp.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "pocket_ledger", "transaction", "recurring-charges", *args, "--db", str(self.db)],
            cwd=ROOT, env=self.env, text=True, capture_output=True,
        )

    def seed_candidates(self):
        ledger = Ledger(self.db)
        transactions = []
        for month in ("2025-01", "2025-02", "2025-03"):
            transactions.append(ledger.add_transaction(f"{month}-05", "视频会员", -1000, "娱乐"))
            transactions.append(ledger.add_transaction(f"{month}-12", "云存储", -499, "服务", currency="EUR"))
        transactions.append(ledger.add_transaction("2025-03-20", "视频会员", -1000, "娱乐"))
        ledger.add_transaction("2025-03-21", "临时购物", -2500, "购物")
        return ledger, transactions

    def test_text_shows_scope_candidates_currency_totals_and_source_transactions(self):
        ledger, transactions = self.seed_candidates()
        before = ledger.transactions()

        result = self.run_cli("--month", "2025-03")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("统计口径", result.stdout)
        self.assertIn("只读", result.stdout)
        self.assertIn("人工核对", result.stdout)
        self.assertIn("视频会员｜每笔 CNY 10.00｜连续 3 个月｜2025-01 至 2025-03", result.stdout)
        self.assertIn("最近扣款 2025-03-20", result.stdout)
        self.assertIn("云存储｜每笔 EUR 4.99", result.stdout)
        self.assertIn("2025-03 候选实际支出合计", result.stdout)
        self.assertIn("CNY｜CNY 20.00", result.stdout)
        self.assertIn("EUR｜EUR 4.99", result.stdout)
        for transaction in transactions:
            self.assertIn(f"原交易 #{transaction['id']}｜{transaction['date']}", result.stdout)
        self.assertEqual(ledger.transactions(), before)

    def test_json_preserves_history_and_month_only_controls_actual_totals(self):
        _, transactions = self.seed_candidates()

        february = self.run_cli("--month", "2025-02", "--json")
        march = self.run_cli("--month", "2025-03", "--json")
        self.assertEqual(february.returncode, 0, february.stderr)
        self.assertEqual(march.returncode, 0, march.stderr)
        february_report = json.loads(february.stdout)
        march_report = json.loads(march.stdout)

        self.assertEqual(march_report["month"], "2025-03")
        self.assertEqual(march_report["min_months"], 3)
        self.assertTrue(march_report["scope"])
        self.assertEqual(march_report["monthly_totals_by_currency_cents"], {"CNY": 2000, "EUR": 499})
        self.assertEqual(february_report["monthly_totals_by_currency_cents"], {"CNY": 1000, "EUR": 499})
        self.assertEqual(february_report["candidates"], march_report["candidates"])
        source_transactions = [
            transaction
            for candidate in march_report["candidates"]
            for transaction in candidate["transactions"]
        ]
        self.assertEqual({row["id"] for row in source_transactions}, {row["id"] for row in transactions})
        self.assertTrue(all(row["amount_cents"] < 0 for row in source_transactions))

    def test_empty_ledger_defaults_to_current_month_and_has_chinese_help(self):
        result = self.run_cli("--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["month"], date.today().strftime("%Y-%m"))
        self.assertEqual(report["candidates"], [])
        self.assertEqual(report["monthly_totals_by_currency_cents"], {})

        help_result = self.run_cli("--help")
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        self.assertIn("--month", help_result.stdout)
        self.assertIn("--json", help_result.stdout)
        self.assertIn("至少连续三个月", help_result.stdout)

    def test_invalid_month_returns_chinese_validation_error(self):
        result = self.run_cli("--month", "2025-13")

        self.assertEqual(result.returncode, 2)
        self.assertIn("月份须采用有效的 YYYY-MM 日期", result.stderr)
        self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
