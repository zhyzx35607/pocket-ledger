"""通过统一命令行验证每月固定支出工作流。"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from pocket_ledger.recurring_bills import Ledger as RecurringLedger
from pocket_ledger.store import Ledger


ROOT = Path(__file__).resolve().parents[1]


class RecurringExpensesCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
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

    def add_rent(self, start="2028-02-01"):
        return self.cli(
            "recurring", "add", "--name", "房租", "--amount", "3000",
            "--category", "住房", "--monthly", "--start", start,
        )

    def test_add_creates_shared_monthly_expense_bill(self):
        output = self.add_rent()

        self.assertIn("已新增每月固定支出 #1：房租", output)
        self.assertIn("3,000.00 元｜住房｜开始 2028-02-01", output)
        bills = RecurringLedger(self.db).list_bills()
        self.assertEqual(len(bills), 1)
        self.assertEqual(bills[0]["name"], "房租")
        self.assertEqual(bills[0]["amount_cents"], 300000)
        self.assertEqual(bills[0]["category"], "住房")
        self.assertEqual(bills[0]["cadence"], "monthly")
        self.assertEqual(bills[0]["kind"], "expense")
        self.assertEqual(bills[0]["first_due_date"], "2028-02-01")
        self.assertIn("房租", self.cli("bill", "list"))

    def test_preview_reads_existing_monthly_bills_without_writing(self):
        recurring = RecurringLedger(self.db)
        recurring.create_bill("房租", 300000, "monthly", "2028-02-01", category="住房")
        recurring.create_bill("工资", 800000, "monthly", "2028-02-01", kind="income")
        recurring.create_bill("早餐", 1000, "weekly", "2028-02-01", category="餐饮")
        before_bills = recurring.list_bills()
        before_payments = recurring.list_payments()
        before_transactions = recurring.list_transactions()

        output = self.cli("recurring", "preview", "--month", "2028-02")

        self.assertIn("2028-02-01｜房租｜3,000.00 元｜住房｜待生成", output)
        self.assertIn("预计总额 3,000.00 元", output)
        self.assertIn("待生成合计 3,000.00 元", output)
        self.assertIn("此预览只读，不会写入真实交易", output)
        self.assertNotIn("工资", output)
        self.assertNotIn("早餐", output)
        self.assertEqual(recurring.list_bills(), before_bills)
        self.assertEqual(recurring.list_payments(), before_payments)
        self.assertEqual(recurring.list_transactions(), before_transactions)

    def test_confirm_generates_real_budgeted_transaction_and_repeats_safely(self):
        self.add_rent()
        self.cli("budget", "set", "--month", "2028-02", "--category", "住房", "--amount", "4000")

        output = self.cli("recurring", "confirm", "--month", "2028-02")

        self.assertIn("本次生成 1 笔，合计 3,000.00 元", output)
        self.assertIn("2028-02-01｜房租｜3,000.00 元｜住房｜已生成交易 #1", output)
        self.assertIn("已存在并跳过 0 笔", output)
        transactions = Ledger(self.db).transactions(month="2028-02")
        self.assertEqual(len(transactions), 1)
        transaction = transactions[0]
        self.assertEqual(transaction["date"], "2028-02-01")
        self.assertEqual(transaction["description"], "房租")
        self.assertEqual(transaction["amount_cents"], -300000)
        self.assertEqual(transaction["category"], "住房")
        self.assertEqual(transaction["kind"], "expense")
        payments = RecurringLedger(self.db).list_payments()
        self.assertEqual(len(payments), 1)
        self.assertEqual(payments[0]["transaction_id"], transaction["id"])
        budget = Ledger(self.db).budgets("2028-02")[0]
        self.assertEqual(budget["spent_cents"], 300000)
        self.assertEqual(budget["remaining_cents"], 100000)

        repeated = self.cli("recurring", "confirm", "--month", "2028-02")
        self.assertIn("本次生成 0 笔，合计 0.00 元", repeated)
        self.assertIn(f"已存在交易 #{transaction['id']}，跳过", repeated)
        self.assertIn("已存在并跳过 1 笔", repeated)
        self.assertEqual(Ledger(self.db).transactions(month="2028-02"), transactions)

        legacy = self.cli("bill", "generate-month", "--month", "2028-02", "--confirm")
        self.assertIn("已按月生成 0 笔真实交易", legacy)
        self.assertEqual(len(RecurringLedger(self.db).list_payments()), 1)

    def test_undo_preserves_manual_transactions_and_allows_regeneration(self):
        self.add_rent()
        ledger = Ledger(self.db)
        manual = ledger.add_transaction("2028-02-10", "午餐", -2500, "餐饮")
        self.cli("recurring", "confirm", "--month", "2028-02")
        generated = next(
            transaction for transaction in ledger.transactions(month="2028-02")
            if transaction["description"] == "房租"
        )

        output = self.cli("recurring", "undo", "--month", "2028-02")

        self.assertIn("2028-02 固定支出撤销结果", output)
        self.assertIn("已撤销 1 笔真实交易", output)
        self.assertIn("可运行 recurring confirm --month 2028-02 重新生成", output)
        remaining_ids = {transaction["id"] for transaction in ledger.transactions(month="2028-02")}
        self.assertNotIn(generated["id"], remaining_ids)
        self.assertIn(manual["id"], remaining_ids)
        self.assertEqual(len(ledger.transactions(month="2028-02")), 1)
        self.assertEqual(RecurringLedger(self.db).list_payments(), [])
        self.assertIn("待生成合计 3,000.00 元", self.cli("recurring", "preview", "--month", "2028-02"))
        self.assertIn("已撤销 0 笔真实交易", self.cli("recurring", "undo", "--month", "2028-02"))
        self.assertIn("本次生成 1 笔", self.cli("recurring", "confirm", "--month", "2028-02"))
        self.assertEqual(len(ledger.transactions(month="2028-02")), 2)

    def test_skipped_occurrence_is_not_reported_as_missing_or_generated(self):
        recurring = RecurringLedger(self.db)
        bill = recurring.create_bill("房租", 300000, "monthly", "2028-02-01", category="住房")
        recurring.skip_occurrence(bill["id"])

        preview = self.cli("recurring", "preview", "--month", "2028-02")
        self.assertIn("2028-02-01｜房租｜3,000.00 元｜住房｜已标记跳过", preview)
        self.assertIn("待生成合计 0.00 元", preview)

        confirmed = self.cli("recurring", "confirm", "--month", "2028-02")
        self.assertIn("本次生成 0 笔，合计 0.00 元", confirmed)
        self.assertIn("已标记跳过 1 笔", confirmed)
        self.assertNotIn("交易 #None", confirmed)
        self.assertEqual(recurring.list_payments(), [])

    def test_month_end_start_date_is_preserved_in_preview_and_generation(self):
        self.add_rent(start="2028-01-31")

        before_start = self.cli("recurring", "preview", "--month", "2027-12")
        self.assertIn("本月没有已开始的固定支出", before_start)
        self.assertIn("2028-02-29｜房租", self.cli("recurring", "preview", "--month", "2028-02"))
        self.cli("recurring", "confirm", "--month", "2028-02")
        self.assertIn("2028-03-31｜房租", self.cli("recurring", "preview", "--month", "2028-03"))
        transactions = Ledger(self.db).transactions(month="2028-02")
        self.assertEqual([transaction["date"] for transaction in transactions], ["2028-02-29"])

    def test_invalid_amount_date_and_month_are_rejected_without_traceback(self):
        cases = (
            (["--amount", "0", "--start", "2028-02-01"], "金额须为大于零的数字"),
            (["--amount", "NaN", "--start", "2028-02-01"], "金额须为大于零的数字"),
            (["--amount", "1.234", "--start", "2028-02-01"], "金额最多保留两位小数"),
            (["--amount", "3000", "--start", "2028-02-30"], "开始日期须采用有效的 YYYY-MM-DD 格式"),
        )
        for arguments, message in cases:
            with self.subTest(arguments=arguments):
                result = self.run_cli(
                    "recurring", "add", "--name", "房租", "--category", "住房", "--monthly", *arguments,
                )
                self.assertEqual(result.returncode, 2)
                self.assertIn(message, result.stderr)
                self.assertNotIn("Traceback", result.stderr)

        for action in ("preview", "confirm", "undo"):
            with self.subTest(action=action):
                result = self.run_cli("recurring", action, "--month", "2028-13")
                self.assertEqual(result.returncode, 2)
                self.assertIn("月份须为有效的 YYYY-MM 日期", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(Path(self.db).exists())

    def test_simplified_chinese_help_explains_safe_workflow(self):
        result = self.run_cli("recurring", "--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("用法：", result.stdout)
        self.assertIn("预览指定月份的固定支出，不修改账本", result.stdout)
        self.assertIn("确认指定月份的固定支出并生成真实交易", result.stdout)
        self.assertIn(
            "撤销指定月份共享账单自动生成的每月固定支出；有关联数据则整批拒绝，可再次确认生成",
            result.stdout,
        )

        add_help = self.run_cli("recurring", "add", "--help")
        self.assertEqual(add_help.returncode, 0, add_help.stderr)
        self.assertIn("--monthly", add_help.stdout)
        self.assertIn("--start 日期", add_help.stdout)
        self.assertIn("--amount 金额", add_help.stdout)


if __name__ == "__main__":
    unittest.main()
