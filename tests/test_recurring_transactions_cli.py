"""通过真实 CLI 验证固定账单付款与月预算的联动。"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
