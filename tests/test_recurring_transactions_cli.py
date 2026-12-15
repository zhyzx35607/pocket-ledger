"""通过真实 CLI 验证固定账单付款与月预算的联动。"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from pocket_ledger.recurring_bills import Ledger as RecurringLedger
from pocket_ledger.store import Ledger


ROOT = Path(__file__).resolve().parents[1]


class RecurringTransactionsCliTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.db = str(Path(self.temp.name) / "账本.sqlite3")
        self.env = os.environ.copy()
        self.env["PYTHONPATH"] = str(ROOT) + os.pathsep + self.env.get("PYTHONPATH", "")
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"

    def tearDown(self):
        self.temp.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "pocket_ledger", *args, "--db", self.db],
            cwd=ROOT,
            env=self.env,
            text=True,
            capture_output=True,
        )

    def cli(self, *args):
        result = self.run_cli(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_bill_payment_creates_one_budgeted_transaction(self):
        due_date = "2099-02-15"
        month = "2099-02"

        created = self.cli(
            "bill", "add", "--name", "房租", "--amount", "128.50",
            "--cadence", "monthly", "--next-due", due_date, "--category", "住房",
        )
        self.assertIn("已创建固定支出 #1：房租", created)

        month_preview = self.cli("bill", "month", "--month", month)
        self.assertIn("待支付预计支出 128.50 元", month_preview)
        self.assertIn(f"{due_date}｜房租｜住房｜每月｜支出 128.50 元｜待支付", month_preview)

        upcoming = self.cli("upcoming", "--from-date", due_date, "--days", "1")
        self.assertIn(f"{due_date}｜房租｜预计支出 128.50 元｜待支付", upcoming)

        self.cli("budget", "set", "--month", month, "--category", "住房", "--amount", "200.00")
        generated = self.cli("bill", "generate", "1")
        self.assertIn("已生成账单 #1 的真实交易 #1", generated)

        paid_month = self.cli("bill", "month", "--month", month)
        self.assertIn("待支付预计支出 0.00 元", paid_month)
        self.assertIn("已支付实际支出 128.50 元", paid_month)
        budget_progress = self.cli("budget", "--month", month)
        self.assertIn("住房｜预算 200.00 元｜已用 128.50 元｜剩余 71.50 元", budget_progress)

        self.cli("bill", "edit", "1", "--next-due", due_date)
        duplicate = self.run_cli("bill", "generate", "1")
        self.assertEqual(duplicate.returncode, 2)
        self.assertIn("这期账单已经生成或关联了实际交易", duplicate.stderr)

        ledger = Ledger(self.db)
        transactions = ledger.transactions(month=month)
        self.assertEqual(len(transactions), 1)
        self.assertEqual(transactions[0]["description"], "房租")
        self.assertEqual(transactions[0]["category"], "住房")
        self.assertEqual(transactions[0]["amount_cents"], -12850)

        budgets = ledger.budgets(month)
        self.assertEqual(len(budgets), 1)
        self.assertEqual(budgets[0]["category"], "住房")
        self.assertEqual(budgets[0]["spent_cents"], 12850)
        self.assertEqual(budgets[0]["remaining_cents"], 7150)

    def test_backfill_cli_preview_is_pure_and_confirm_is_idempotent_across_year_boundary(self):
        """历史月份补记应归属目标月份，并且重复确认不能重复记账。"""
        self.cli(
            "bill", "add", "--name", "年末房租", "--amount", "100.00",
            "--cadence", "monthly", "--next-due", "2024-12-31", "--category", "住房",
        )
        self.cli("bill", "generate", "1")

        december = self.cli("bill", "backfill", "--month", "2024-12")
        self.assertIn("2024-12-31｜年末房租｜住房｜支出 100.00 元｜已支付", december)

        preview = self.cli("bill", "backfill", "--month", "2025-01")
        self.assertIn("2025-01-31｜年末房租｜住房｜支出 100.00 元｜待补记", preview)
        self.assertIn("待补合计 100.00 元", preview)
        self.assertNotIn("2024-12-31", preview)

        # Preview must not write either a transaction or a bill payment.
        self.assertIn("本月暂无交易", self.cli("transaction", "summary", "--month", "2025-01"))
        pending = self.cli("bill", "month", "--month", "2025-01")
        self.assertIn("待支付预计支出 100.00 元", pending)
        self.assertIn("已支付实际支出 0.00 元", pending)

        confirmed = self.cli("bill", "backfill", "--month", "2025-01", "--confirm")
        self.assertIn("已补记 1 笔真实交易", confirmed)
        summary = self.cli("transaction", "summary", "--month", "2025-01")
        self.assertIn("总支出 100.00 元", summary)
        paid = self.cli("bill", "month", "--month", "2025-01")
        self.assertIn("待支付预计支出 0.00 元", paid)
        self.assertIn("已支付实际支出 100.00 元", paid)

        repeated = self.cli("bill", "backfill", "--month", "2025-01", "--confirm")
        self.assertIn("已补记 0 笔真实交易", repeated)
        transactions = Ledger(self.db).transactions(month="2025-01")
        self.assertEqual(len(transactions), 1)
        self.assertEqual(transactions[0]["date"], "2025-01-31")

    def test_backfill_service_only_creates_missing_weekly_occurrences(self):
        """已支付和已跳过的账期应保留状态，确认只补缺失账期。"""
        ledger = RecurringLedger(self.db)
        ledger.create_bill(
            "每周服务费", 5000, "weekly", "2025-01-06", category="服务费",
        )
        ledger.generate_payment(1)
        ledger.skip_occurrence(1)

        preview = ledger.preview_backfill("2025-01")
        occurrences = {
            item["due_date"]: item
            for item in preview["occurrences"]
            if item["bill_id"] == 1
        }
        self.assertEqual(occurrences["2025-01-06"]["status"], "paid")
        self.assertEqual(occurrences["2025-01-13"]["status"], "skipped")
        self.assertEqual(occurrences["2025-01-20"]["status"], "missing")
        self.assertEqual(occurrences["2025-01-27"]["status"], "missing")
        self.assertEqual(preview["total_pending_cents"], 10000)

        result = ledger.backfill_month("2025-01")
        self.assertEqual(len(result["created"]), 2)
        self.assertEqual(
            {item["occurrence_date"] for item in result["created"]},
            {"2025-01-20", "2025-01-27"},
        )
        after = ledger.preview_backfill("2025-01")
        self.assertEqual(after["total_pending_cents"], 0)
        self.assertEqual(
            {item["status"] for item in after["occurrences"]},
            {"paid", "skipped"},
        )
        repeated = ledger.backfill_month("2025-01")
        self.assertEqual(repeated["created"], [])
        self.assertEqual(len(ledger.list_payments(1)), 3)


if __name__ == "__main__":
    unittest.main()
