"""分类预算进度与对应交易明细的一致性测试。"""

import tempfile
import unittest
from pathlib import Path

from pocket_ledger.category_budgets import category_transactions, monthly_progress
from pocket_ledger.store import Ledger


class CategoryBudgetTransactionDetailTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "ledger.sqlite3"
        self.ledger = Ledger(self.db_path)

    def tearDown(self):
        self.temp.cleanup()

    def test_detail_and_budget_progress_match_summary_with_split_cross_month_refunds(self):
        expense = self.ledger.add_transaction(
            "2026-01-05",
            "家居采购",
            -1000,
            "未分类",
            splits=[
                {"category": "食品", "amount_cents": 600},
                {"category": "家居", "amount_cents": 400},
            ],
        )
        first_refund = self.ledger.register_refund(
            expense["id"],
            333,
            date="2026-02-01",
            allocations=[
                {"category": "食品", "amount_cents": 100},
                {"category": "家居", "amount_cents": 233},
            ],
        )
        second_refund = self.ledger.register_refund(
            expense["id"], 222, date="2026-03-02"
        )
        pending_refund = self.ledger.register_refund(
            expense["id"], 111, date="2026-03-03", pending=True
        )
        self.ledger.set_budget("2026-01", "食品", 10)
        self.ledger.set_budget("2026-01", "家居", 10)

        summary = self.ledger.summary("2026-01")
        summary_by_category = {
            item["category"]: item for item in summary["categories"]
        }
        progress_by_category = {
            item["category"]: item
            for item in monthly_progress(self.ledger, "2026-01")
        }

        for category in ("食品", "家居"):
            with self.subTest(category=category):
                rows = category_transactions(self.ledger, "2026-01", category)
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["date"], "2026-01-05")
                self.assertEqual(
                    sum(row["amount_cents"] for row in rows),
                    summary_by_category[category]["net_expense_cents"],
                )
                self.assertEqual(
                    sum(row["amount_cents"] for row in rows),
                    progress_by_category[category]["spent_cents"],
                )
                self.assertEqual(
                    [refund["id"] for refund in rows[0]["refunds"]],
                    [first_refund["id"], second_refund["id"]],
                )
                self.assertNotIn(
                    pending_refund["id"],
                    [refund["id"] for refund in rows[0]["refunds"]],
                )

        food_row = category_transactions(self.ledger, "2026-01", "食品")[0]
        home_row = category_transactions(self.ledger, "2026-01", "家居")[0]
        self.assertEqual(
            [(refund["date"], refund["amount_cents"]) for refund in food_row["refunds"]],
            [("2026-02-01", 100), ("2026-03-02", 166)],
        )
        self.assertEqual(
            [(refund["date"], refund["amount_cents"]) for refund in home_row["refunds"]],
            [("2026-02-01", 233), ("2026-03-02", 56)],
        )

    def test_budget_without_category_transactions_has_zero_spent_and_empty_detail(self):
        self.ledger.set_budget("2026-01", "阅读", 50)

        progress = monthly_progress(self.ledger, "2026-01")

        self.assertEqual(len(progress), 1)
        self.assertEqual(progress[0]["category"], "阅读")
        self.assertEqual(progress[0]["spent_cents"], 0)
        self.assertEqual(progress[0]["remaining_cents"], 5000)
        self.assertEqual(progress[0]["progress"], 0)
        self.assertEqual(category_transactions(self.ledger, "2026-01", "阅读"), [])
        self.assertEqual(category_transactions(self.ledger, "2026-01", "其他"), [])

        with self.assertRaisesRegex(ValueError, "分类不能为空"):
            category_transactions(self.ledger, "2026-01", "   ")


if __name__ == "__main__":
    unittest.main()
