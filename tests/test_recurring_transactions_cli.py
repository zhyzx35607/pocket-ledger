"""通过真实 CLI 验证固定账单付款与月预算的联动。"""

import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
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

    def test_service_generates_income_with_default_category_and_advances_schedule(self):
        ledger = RecurringLedger(self.db)
        bill = ledger.create_bill(
            "月度工资", 50000, "monthly", "2025-01-31", kind="income",
        )

        self.assertEqual(bill["kind"], "income")
        self.assertEqual(bill["category"], "固定收入")

        payment = ledger.generate_payment(bill["id"])
        transaction = ledger.get_transaction(payment["transaction_id"])

        self.assertEqual(transaction["amount_cents"], 50000)
        self.assertEqual(transaction["category"], "固定收入")
        self.assertEqual(transaction["kind"], "income")
        self.assertEqual(ledger.get_bill(bill["id"])["next_due_date"], "2025-02-28")

    def test_generate_cli_records_regular_income_payment(self):
        due_date = "2099-03-15"

        created = self.cli(
            "bill", "add", "--name", "工资", "--amount", "500.00",
            "--kind", "income", "--cadence", "monthly", "--next-due", due_date,
            "--category", "工资",
        )
        self.assertIn("已创建固定收入 #1：工资", created)

        generated = self.cli("bill", "generate", "1")
        self.assertIn("已生成账单 #1 的真实交易 #1", generated)
        self.assertIn(f"{due_date}｜工资｜500.00", generated)

        transactions = Ledger(self.db).transactions(month="2099-03")
        self.assertEqual(len(transactions), 1)
        self.assertEqual(transactions[0]["date"], due_date)
        self.assertEqual(transactions[0]["description"], "工资")
        self.assertEqual(transactions[0]["category"], "工资")
        self.assertEqual(transactions[0]["amount_cents"], 50000)
        self.assertEqual(transactions[0]["kind"], "income")
        self.assertIn("普通收入 500.00 元", self.cli("transaction", "summary", "--month", "2099-03"))
        self.assertEqual(RecurringLedger(self.db).get_bill(1)["next_due_date"], "2099-04-15")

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

    def test_generate_month_cli_preview_is_pure_and_confirm_is_idempotent_across_year_boundary(self):
        """指定月份预览只读，确认生成归属目标月份且重复确认幂等。"""
        self.cli(
            "bill", "add", "--name", "年末房租", "--amount", "100.00",
            "--cadence", "monthly", "--next-due", "2024-12-31", "--category", "住房",
        )
        self.cli("bill", "generate", "1")

        # The old command remains usable for existing scripts and documentation.
        december = self.cli("bill", "backfill", "--month", "2024-12")
        self.assertIn("2024-12-31｜年末房租｜住房｜支出 100.00 元｜已支付", december)

        preview = self.cli("bill", "generate-month", "--month", "2025-01")
        self.assertIn("2025-01-31｜年末房租｜住房｜支出 100.00 元｜待生成", preview)
        self.assertIn("待生成合计 100.00 元", preview)
        self.assertNotIn("2024-12-31", preview)

        # Preview must not write either a transaction or a bill payment.
        self.assertIn("本月暂无交易", self.cli("transaction", "summary", "--month", "2025-01"))
        pending = self.cli("bill", "month", "--month", "2025-01")
        self.assertIn("待支付预计支出 100.00 元", pending)
        self.assertIn("已支付实际支出 0.00 元", pending)

        confirmed = self.cli("bill", "generate-month", "--month", "2025-01", "--confirm")
        self.assertIn("已按月生成 1 笔真实交易", confirmed)
        summary = self.cli("transaction", "summary", "--month", "2025-01")
        self.assertIn("总支出 100.00 元", summary)
        paid = self.cli("bill", "month", "--month", "2025-01")
        self.assertIn("待支付预计支出 0.00 元", paid)
        self.assertIn("已支付实际支出 100.00 元", paid)

        repeated = self.cli("bill", "generate-month", "--month", "2025-01", "--confirm")
        self.assertIn("已按月生成 0 笔真实交易", repeated)
        self.assertIn("重复跳过｜已有交易 #", repeated)
        transactions = Ledger(self.db).transactions(month="2025-01")
        self.assertEqual(len(transactions), 1)
        self.assertEqual(transactions[0]["date"], "2025-01-31")

    def test_generate_month_help_explains_preview_confirmation_and_legacy_alias(self):
        result = self.run_cli("bill", "generate-month", "--help")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("默认只预览指定月份的固定收支账期，不修改账本", result.stdout)
        self.assertIn("--confirm", result.stdout)
        self.assertIn("按预览为待生成账期创建真实交易；默认仅预览", result.stdout)
        self.assertIn("月份 YYYY-MM", result.stdout)
        self.assertIn("预览：pocket-ledger bill generate-month", result.stdout)
        self.assertIn("旧命令 backfill 仍可作为兼容别名使用", result.stdout)

    def test_cli_creates_lists_and_deactivates_recurring_plan(self):
        self.cli(
            "bill", "add", "--name", "云盘订阅", "--amount", "25.00",
            "--cadence", "monthly", "--next-due", "2099-06-01",
        )
        active = self.cli("bill", "list")
        self.assertIn("#1 云盘订阅｜支出 25.00 元｜每月｜下次 2099-06-01｜进行中", active)

        self.cli("bill", "pause", "1")
        paused = self.cli("bill", "list")
        self.assertIn("#1 云盘订阅｜支出 25.00 元｜每月｜下次 2099-06-01｜已暂停", paused)
        self.assertNotIn("云盘订阅", self.cli("upcoming", "--from-date", "2099-06-01", "--days", "1"))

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

    def test_unlink_does_not_rewind_before_a_later_skipped_occurrence(self):
        """解除较早付款时，不能把计划日期退回到已处理跳过期之前。"""
        ledger = RecurringLedger(self.db)
        bill = ledger.create_bill(
            "每周服务费", 5000, "weekly", "2025-01-06", category="服务费",
        )
        payment = ledger.generate_payment(bill["id"])
        ledger.skip_occurrence(bill["id"])

        ledger.unlink_payment(bill["id"], payment["transaction_id"])

        self.assertEqual(ledger.get_bill(bill["id"])["next_due_date"], "2025-01-20")
        preview = ledger.preview_backfill("2025-01")
        self.assertEqual(
            [
                (item["due_date"], item["status"])
                for item in preview["occurrences"]
                if item["bill_id"] == bill["id"]
            ],
            [
                ("2025-01-06", "missing"),
                ("2025-01-13", "skipped"),
                ("2025-01-20", "missing"),
                ("2025-01-27", "missing"),
            ],
        )

    def test_backfill_cli_records_historical_expense_and_income_without_advancing_schedule(self):
        """历史补记应正确计入月度收支，并保留账单当前计划日期。"""
        expense = self.cli(
            "bill", "add", "--name", "历史房租", "--amount", "120.00",
            "--cadence", "monthly", "--next-due", "2024-01-31", "--category", "住房",
        )
        self.assertIn("已创建固定支出 #1：历史房租", expense)
        income = self.cli(
            "bill", "add", "--name", "历史工资", "--amount", "500.00",
            "--kind", "income", "--cadence", "monthly", "--next-due", "2024-01-31",
            "--category", "工资",
        )
        self.assertIn("已创建固定收入 #2：历史工资", income)

        preview = self.cli("bill", "generate-month", "--month", "2025-02")
        self.assertIn("2025-02-28｜历史房租｜住房｜支出 120.00 元｜待生成", preview)
        self.assertIn("2025-02-28｜历史工资｜工资｜收入 500.00 元｜待生成", preview)
        self.assertIn("待生成合计 620.00 元｜待生成支出 120.00 元｜待生成收入 500.00 元", preview)
        self.assertIn("本月暂无交易", self.cli("transaction", "summary", "--month", "2025-02"))

        confirmed = self.cli("bill", "generate-month", "--month", "2025-02", "--confirm")
        self.assertIn("已按月生成 2 笔真实交易", confirmed)
        transactions = Ledger(self.db).transactions(month="2025-02")
        self.assertEqual(
            {(item["date"], item["description"], item["category"], item["amount_cents"])
             for item in transactions},
            {
                ("2025-02-28", "历史房租", "住房", -12000),
                ("2025-02-28", "历史工资", "工资", 50000),
            },
        )

        summary = self.cli("transaction", "summary", "--month", "2025-02")
        self.assertIn("工资｜收入 500.00 元｜支出 0.00 元", summary)
        self.assertIn("住房｜收入 0.00 元｜支出 120.00 元", summary)
        recurring = RecurringLedger(self.db)
        monthly = recurring.monthly_summary(2025, 2)
        self.assertEqual(monthly["actual_expense_cents"], 12000)
        self.assertEqual(monthly["actual_income_cents"], 50000)
        self.assertEqual(recurring.get_bill(1)["next_due_date"], "2024-01-31")
        self.assertEqual(recurring.get_bill(2)["next_due_date"], "2024-01-31")

    def test_backfill_month_end_anchor_recovers_after_short_month(self):
        """月末截短只影响当期，后续账期恢复原始日锚点。"""
        ledger = RecurringLedger(self.db)
        ledger.create_bill("月末账单", 2500, "monthly", "2024-01-31")

        february = ledger.preview_backfill("2025-02")
        march = ledger.preview_backfill("2025-03")

        self.assertEqual([item["due_date"] for item in february["occurrences"]], ["2025-02-28"])
        self.assertEqual([item["due_date"] for item in march["occurrences"]], ["2025-03-31"])

        february_backfill = ledger.backfill_month("2025-02")
        march_backfill = ledger.backfill_month("2025-03")

        self.assertEqual(february_backfill["created"][0]["occurrence_date"], "2025-02-28")
        self.assertEqual(march_backfill["created"][0]["occurrence_date"], "2025-03-31")
        self.assertEqual(ledger.get_bill(1)["next_due_date"], "2024-01-31")

    def test_recurring_plan_dates_include_end_date_and_keep_preview_read_only(self):
        created = self.cli(
            "bill", "add", "--name", "限定期限房租", "--amount", "100.00",
            "--cadence", "monthly", "--start-date", "2025-01-31",
            "--end-date", "2025-02-28", "--category", "住房",
        )
        self.assertIn("已创建固定支出 #1：限定期限房租", created)

        ledger = RecurringLedger(self.db)
        january = self.cli(
            "bill", "generate-month", "--month", "2025-01", "--confirm",
        )
        self.assertIn("已按月生成 1 笔真实交易", january)
        before_preview = ledger.get_bill(1)["next_due_date"]
        payments_before_preview = ledger.list_payments(1)
        transactions_before_preview = ledger.list_transactions()
        preview = self.cli("bill", "generate-month", "--month", "2025-02")

        self.assertIn(
            "2025-02-28｜限定期限房租｜住房｜支出 100.00 元｜待生成",
            preview,
        )
        self.assertEqual(ledger.get_bill(1)["next_due_date"], before_preview)
        self.assertEqual(ledger.list_payments(1), payments_before_preview)
        self.assertEqual(ledger.list_transactions(), transactions_before_preview)

        confirmed = self.cli(
            "bill", "generate-month", "--month", "2025-02", "--confirm",
        )
        self.assertIn("已按月生成 1 笔真实交易", confirmed)
        self.assertEqual(
            sorted(payment["occurrence_date"] for payment in ledger.list_payments(1)),
            ["2025-01-31", "2025-02-28"],
        )

        after_end = self.cli("bill", "month", "--month", "2025-03")
        self.assertIn("待支付预计支出 0.00 元", after_end)
        self.assertNotIn("限定期限房租", after_end)

    def test_recurring_plan_rejects_end_date_before_start_date(self):
        result = self.run_cli(
            "bill", "add", "--name", "无效期限房租", "--amount", "100.00",
            "--cadence", "monthly", "--start-date", "2025-03-01",
            "--end-date", "2025-02-28", "--category", "住房",
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(RecurringLedger(self.db).list_bills(), [])

    def test_expired_recurring_plan_does_not_appear_as_overdue(self):
        first_due = date.today() - timedelta(days=30)
        end_date = date.today() - timedelta(days=2)
        query_start = date.today() - timedelta(days=1)
        self.cli(
            "bill", "add", "--name", "已结束房租", "--amount", "100.00",
            "--cadence", "monthly", "--start-date", first_due.isoformat(),
            "--end-date", end_date.isoformat(), "--category", "住房",
        )

        upcoming = self.cli(
            "upcoming", "--from-date", query_start.isoformat(), "--days", "1",
        )

        self.assertEqual(upcoming, "")


if __name__ == "__main__":
    unittest.main()
