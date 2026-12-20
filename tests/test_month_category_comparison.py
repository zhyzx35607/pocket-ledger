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

    def test_compare_months_same_period_limits_both_months_to_as_of_day(self):
        self.add_expense("2026-01-05", "一月食品上旬", 5000, "食品")
        self.add_expense("2026-01-20", "一月食品下旬", 9000, "食品")
        self.add_expense("2026-01-10", "一月交通", 4000, "交通")
        self.add_expense("2026-02-04", "二月食品上旬", 7000, "食品")
        self.add_expense("2026-02-18", "二月食品下旬", 11000, "食品")
        self.add_expense("2026-02-13", "二月交通", 3000, "交通")

        result = compare_months(
            self.ledger,
            "2026-02",
            "2026-01",
            period="same_period",
            as_of="2026-02-15",
        )

        self.assertEqual(result["period"], "same_period")
        self.assertEqual(
            (
                result["base_start_date"],
                result["base_end_date"],
                result["start_date"],
                result["end_date"],
            ),
            ("2026-01-01", "2026-01-15", "2026-02-01", "2026-02-15"),
        )
        self.assertEqual((result["base_total_cents"], result["total_cents"]), (9000, 10000))
        self.assertEqual(
            [(row["category"], row["base_cents"], row["current_cents"]) for row in result["categories"]],
            [("食品", 5000, 7000), ("交通", 4000, 3000)],
        )

    def test_compare_months_full_month_uses_calendar_month_boundaries(self):
        self.add_expense("2026-01-05", "一月食品上旬", 5000, "食品")
        self.add_expense("2026-01-31", "一月食品月底", 9000, "食品")
        self.add_expense("2026-02-04", "二月食品上旬", 7000, "食品")
        self.add_expense("2026-02-28", "二月食品月底", 11000, "食品")

        result = compare_months(
            self.ledger,
            "2026-02",
            "2026-01",
            period="full_month",
            as_of="2026-02-15",
        )

        self.assertEqual(result["period"], "full_month")
        self.assertEqual(
            (
                result["base_start_date"],
                result["base_end_date"],
                result["start_date"],
                result["end_date"],
            ),
            ("2026-01-01", "2026-01-31", "2026-02-01", "2026-02-28"),
        )
        self.assertEqual((result["base_total_cents"], result["total_cents"]), (14000, 18000))

    def test_compare_months_same_period_clamps_to_shorter_month_end(self):
        self.add_expense("2026-01-31", "一月月底", 1000, "食品")
        self.add_expense("2026-02-28", "二月月底", 2000, "食品")

        result = compare_months(
            self.ledger,
            "2026-02",
            "2026-01",
            period="same_period",
            as_of="2026-03-31",
        )

        self.assertEqual(result["base_end_date"], "2026-01-31")
        self.assertEqual(result["end_date"], "2026-02-28")
        self.assertEqual((result["base_total_cents"], result["total_cents"]), (1000, 2000))

    def test_compare_months_rejects_invalid_period_and_as_of_date(self):
        for options in (
            {"period": "quarter"},
            {"as_of": "2026-02-30"},
        ):
            with self.subTest(options=options):
                with self.assertRaises(ValueError):
                    compare_months(self.ledger, "2026-02", "2026-01", **options)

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

    def test_category_details_filter_expenses_by_inclusive_date_range(self):
        first_expense = self.add_expense("2026-01-05", "范围内支出", 1000, "食品")
        self.add_expense("2026-01-16", "范围外支出", 2000, "食品")
        first_refund = self.ledger.register_refund(
            first_expense["id"], 200, date="2026-02-01"
        )

        rows = category_transactions(
            self.ledger,
            "2026-01",
            "食品",
            start_date="2026-01-01",
            end_date="2026-01-15",
        )

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["description"], "范围内支出")
        self.assertEqual((rows[0]["gross_expense_cents"], rows[0]["refund_cents"], rows[0]["amount_cents"]), (1000, 200, 800))
        self.assertEqual([refund["id"] for refund in rows[0]["refunds"]], [first_refund["id"]])


if __name__ == "__main__":
    unittest.main()
