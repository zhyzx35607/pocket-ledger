"""按原消费月比较分类净支出的服务测试。"""

import tempfile
import unittest
from pathlib import Path

from pocket_ledger import database
from pocket_ledger.month_category_comparison.service import (
    category_transactions,
    compare_months,
)
from pocket_ledger.store import Ledger
from pocket_ledger.transaction_splits import service as split_service


class MonthCategoryComparisonTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "ledger.sqlite3"
        self.ledger = Ledger(self.db_path)

    def tearDown(self):
        self.temp.cleanup()

    def add_expense(self, tx_date, description, amount_cents, category):
        return self.ledger.add_transaction(
            tx_date, description, -amount_cents, category
        )

    def set_splits(self, expense_id, rows):
        conn = database.connect(self.db_path)
        try:
            split_service.set_splits(conn, expense_id, rows)
        finally:
            conn.close()

    def test_compare_months_uses_original_month_net_categories_and_zero_baseline(self):
        food = self.add_expense("2026-01-10", "食品采购", 10000, "食品")
        self.add_expense("2026-01-12", "交通卡", 5000, "交通")
        self.ledger.register_refund(food["id"], 2000, date="2026-02-02")
        self.add_expense("2026-02-05", "食品采购", 4000, "食品")
        self.add_expense("2026-02-06", "书籍", 2000, "阅读")

        result = compare_months(self.ledger, "2026-02", "2026-01")

        self.assertEqual(result["month"], "2026-02")
        self.assertEqual(result["base_month"], "2026-01")
        self.assertEqual(result["base_total_cents"], 13000)
        self.assertEqual(result["total_cents"], 6000)
        self.assertEqual(result["delta_cents"], -7000)
        self.assertEqual(result["summary"], self.ledger.summary("2026-02"))
        self.assertEqual(result["base_summary"], self.ledger.summary("2026-01"))
        self.assertEqual(
            result["categories"],
            [
                {
                    "category": "阅读",
                    "current_cents": 2000,
                    "base_cents": 0,
                    "delta_cents": 2000,
                    "change_percent": None,
                },
                {
                    "category": "食品",
                    "current_cents": 4000,
                    "base_cents": 8000,
                    "delta_cents": -4000,
                    "change_percent": -50.0,
                },
                {
                    "category": "交通",
                    "current_cents": 0,
                    "base_cents": 5000,
                    "delta_cents": -5000,
                    "change_percent": -100.0,
                },
            ],
        )

    def test_compare_months_handles_empty_month_and_base_only_category(self):
        self.add_expense("2026-01-10", "交通卡", 5000, "交通")

        result = compare_months(self.ledger, "2026-02", "2026-01")

        self.assertEqual(result["total_cents"], 0)
        self.assertEqual(result["base_total_cents"], 5000)
        self.assertEqual(result["delta_cents"], -5000)
        self.assertEqual(result["summary"], self.ledger.summary("2026-02"))
        self.assertEqual(result["base_summary"], self.ledger.summary("2026-01"))
        self.assertEqual(
            result["categories"],
            [
                {
                    "category": "交通",
                    "current_cents": 0,
                    "base_cents": 5000,
                    "delta_cents": -5000,
                    "change_percent": -100.0,
                }
            ],
        )

    def test_compare_months_with_two_empty_months_returns_no_categories(self):
        result = compare_months(self.ledger, "2026-02", "2026-01")

        self.assertEqual(result["total_cents"], 0)
        self.assertEqual(result["base_total_cents"], 0)
        self.assertEqual(result["delta_cents"], 0)
        self.assertEqual(result["categories"], [])

    def test_category_details_match_summary_for_split_and_unsplit_refunds(self):
        split_expense = self.add_expense("2026-01-05", "家居采购", 1000, "未分类")
        self.set_splits(
            split_expense["id"],
            [
                {"category": "食品", "amount_cents": 600},
                {"category": "家居", "amount_cents": 400},
            ],
        )
        first_refund = self.ledger.register_refund(
            split_expense["id"],
            333,
            date="2026-02-01",
            allocations=[
                {"category": "食品", "amount_cents": 100},
                {"category": "家居", "amount_cents": 233},
            ],
        )
        second_refund = self.ledger.register_refund(
            split_expense["id"], 222, date="2026-02-02"
        )
        pending_split_refund = self.ledger.register_refund(
            split_expense["id"], 111, date="2026-02-03", pending=True
        )
        unsplit_expense = self.add_expense("2026-01-20", "药品", 700, "药品")
        unsplit_refund = self.ledger.register_refund(
            unsplit_expense["id"], 75, date="2026-03-01"
        )
        pending_unsplit_refund = self.ledger.register_refund(
            unsplit_expense["id"], 25, date="2026-03-02", pending=True
        )

        summary = self.ledger.summary("2026-01")
        summary_by_category = {row["category"]: row for row in summary["categories"]}

        food_rows = category_transactions(self.ledger, "2026-01", "食品")
        home_rows = category_transactions(self.ledger, "2026-01", "家居")
        medicine_rows = category_transactions(self.ledger, "2026-01", "药品")

        self.assertEqual(len(food_rows), 1)
        self.assertEqual(
            (
                food_rows[0]["gross_expense_cents"],
                food_rows[0]["refund_cents"],
                food_rows[0]["amount_cents"],
            ),
            (600, 266, 334),
        )
        self.assertEqual(
            [(row["id"], row["amount_cents"]) for row in food_rows[0]["refunds"]],
            [(first_refund["id"], 100), (second_refund["id"], 166)],
        )
        self.assertEqual(
            (
                home_rows[0]["gross_expense_cents"],
                home_rows[0]["refund_cents"],
                home_rows[0]["amount_cents"],
            ),
            (400, 289, 111),
        )
        self.assertEqual(
            [(row["id"], row["amount_cents"]) for row in home_rows[0]["refunds"]],
            [(first_refund["id"], 233), (second_refund["id"], 56)],
        )
        self.assertEqual(
            (
                medicine_rows[0]["gross_expense_cents"],
                medicine_rows[0]["refund_cents"],
                medicine_rows[0]["amount_cents"],
            ),
            (700, 75, 625),
        )
        self.assertEqual(medicine_rows[0]["refunds"][0]["id"], unsplit_refund["id"])
        for category, rows in (
            ("食品", food_rows),
            ("家居", home_rows),
            ("药品", medicine_rows),
        ):
            self.assertEqual(
                sum(row["amount_cents"] for row in rows),
                summary_by_category[category]["net_expense_cents"],
            )
            self.assertEqual(
                sum(row["refund_cents"] for row in rows),
                summary_by_category[category]["refund_cents"],
            )
        self.assertNotIn(
            pending_split_refund["id"],
            [item["id"] for row in food_rows + home_rows for item in row["refunds"]],
        )
        self.assertNotIn(
            pending_unsplit_refund["id"],
            [item["id"] for row in medicine_rows for item in row["refunds"]],
        )

    def test_detail_rejects_blank_category_and_returns_empty_for_unknown_category(self):
        with self.assertRaisesRegex(ValueError, "分类不能为空"):
            category_transactions(self.ledger, "2026-01", "   ")
        self.assertEqual(category_transactions(self.ledger, "2026-01", "其他"), [])

    def test_currency_filtered_details_ignore_cross_currency_refunds(self):
        expense = self.ledger.add_transaction(
            "2026-01-10", "食品采购", -1000, "食品", currency="cny"
        )
        refund = self.ledger.add_transaction(
            "2026-02-03", "美元退款", 250, "未分类", kind="refund", currency=" usd "
        )
        self.ledger.link_refund(refund["id"], expense["id"])

        unfiltered_rows = category_transactions(self.ledger, "2026-01", "食品")
        cny_rows = category_transactions(
            self.ledger, "2026-01", "食品", currency="cny"
        )
        comparison = compare_months(self.ledger, "2026-01", "2025-12")
        cny_category = next(
            category
            for block in comparison["currencies"]
            if block["currency"] == "CNY"
            for category in block["categories"]
            if category["category"] == "食品"
        )

        self.assertEqual(unfiltered_rows[0]["amount_cents"], 750)
        self.assertEqual(unfiltered_rows[0]["refunds"][0]["currency"], "USD")
        self.assertEqual(
            (
                cny_rows[0]["currency"],
                cny_rows[0]["gross_expense_cents"],
                cny_rows[0]["refund_cents"],
                cny_rows[0]["amount_cents"],
                cny_rows[0]["refunds"],
            ),
            ("CNY", 1000, 0, 1000, []),
        )
        self.assertEqual(
            sum(row["amount_cents"] for row in cny_rows), cny_category["current_cents"]
        )

    def test_compare_months_omits_currency_with_only_income(self):
        self.add_expense("2026-01-10", "食品采购", 1000, "食品")
        self.ledger.add_transaction(
            "2026-01-15", "美元工资", 50000, "工资", currency="usd"
        )

        result = compare_months(self.ledger, "2026-01", "2025-12")

        self.assertEqual([block["currency"] for block in result["currencies"]], ["CNY"])
        self.assertEqual(result["currencies"][0]["current_cents"], 1000)


if __name__ == "__main__":
    unittest.main()
