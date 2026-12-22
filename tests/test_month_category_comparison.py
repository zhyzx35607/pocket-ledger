"""按原消费月比较分类净支出的服务测试。"""

import tempfile
import unittest
from pathlib import Path

from pocket_ledger import database
from pocket_ledger.account_transfers.service import Ledger as AccountLedger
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
        self.assertIsNone(result["currency"])

    def test_comparison_keeps_currencies_separate_after_full_refund(self):
        expense = self.add_expense("2026-01-10", "退回商品", 1000, "食品")
        self.ledger.register_refund(expense["id"], 1000, date="2026-03-01")
        self.ledger.add_transaction(
            "2026-02-05", "外币食品", -2000, "食品", currency="USD"
        )

        result = compare_months(self.ledger, "2026-02", "2026-01")

        self.assertIsNone(result["currency"])
        self.assertNotIn("total_cents", result)
        self.assertEqual(
            [
                (
                    item["currency"],
                    item["total_cents"],
                    item["base_total_cents"],
                    item["delta_cents"],
                    {
                        category["category"]: (
                            category["current_cents"],
                            category["base_cents"],
                            category["delta_cents"],
                        )
                        for category in item["categories"]
                    },
                )
                for item in result["currencies"]
            ],
            [
                ("CNY", 0, 0, 0, {}),
                ("USD", 2000, 0, 2000, {"食品": (2000, 0, 2000)}),
            ],
        )

    def test_comparison_splits_multiple_currencies_and_detail_requires_selection(self):
        expense = self.add_expense("2026-01-10", "退回商品", 1000, "食品")
        self.ledger.register_refund(expense["id"], 1000, date="2026-02-01")
        self.ledger.add_transaction(
            "2026-01-15", "外币食品", -2000, "食品", currency="USD"
        )

        result = compare_months(self.ledger, "2026-02", "2026-01")

        self.assertIsNone(result["currency"])
        self.assertNotIn("total_cents", result)
        self.assertEqual(
            [
                (
                    item["currency"],
                    item["total_cents"],
                    item["base_total_cents"],
                    item["delta_cents"],
                    {
                        category["category"]: (
                            category["current_cents"],
                            category["base_cents"],
                            category["delta_cents"],
                        )
                        for category in item["categories"]
                    },
                )
                for item in result["currencies"]
            ],
            [
                ("CNY", 0, 0, 0, {}),
                ("USD", 0, 2000, -2000, {"食品": (0, 2000, -2000)}),
            ],
        )
        with self.assertRaisesRegex(ValueError, "分类支出包含多种币种"):
            category_transactions(self.ledger, "2026-01", "食品")
        yuan_rows = category_transactions(
            self.ledger, "2026-01", "食品", currency="CNY"
        )
        dollar_rows = category_transactions(
            self.ledger, "2026-01", "食品", currency="USD"
        )
        self.assertEqual(
            [(row["currency"], row["amount_cents"]) for row in yuan_rows],
            [("CNY", 0)],
        )
        self.assertEqual(
            [(row["currency"], row["amount_cents"]) for row in dollar_rows],
            [("USD", 2000)],
        )

    def test_currency_validation_includes_only_received_linked_refunds(self):
        expense = self.add_expense("2026-01-10", "人民币食品", 1000, "食品")
        pending_refund = self.ledger.add_transaction(
            "2026-03-01",
            "外币待退款",
            100,
            "食品",
            kind="refund_pending",
            currency="USD",
        )
        self.ledger.link_refund(pending_refund["id"], expense["id"])

        result = compare_months(self.ledger, "2026-02", "2026-01")
        rows = category_transactions(self.ledger, "2026-01", "食品")

        self.assertEqual(result["currency"], "CNY")
        self.assertEqual(result["base_total_cents"], 1000)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["amount_cents"], 1000)
        self.assertEqual(rows[0]["refunds"], [])

        received_refund = self.ledger.add_transaction(
            "2026-04-01",
            "外币已到账退款",
            200,
            "食品",
            kind="refund",
            currency="USD",
        )
        self.ledger.link_refund(received_refund["id"], expense["id"])

        result = compare_months(self.ledger, "2026-02", "2026-01")

        self.assertIsNone(result["currency"])
        self.assertNotIn("total_cents", result)
        self.assertEqual(
            [
                (
                    item["currency"],
                    item["total_cents"],
                    item["base_total_cents"],
                    item["delta_cents"],
                    {
                        category["category"]: (
                            category["current_cents"],
                            category["base_cents"],
                            category["delta_cents"],
                        )
                        for category in item["categories"]
                    },
                )
                for item in result["currencies"]
            ],
            [
                ("CNY", 0, 1000, -1000, {"食品": (0, 1000, -1000)}),
                ("USD", 0, 0, 0, {}),
            ],
        )
        with self.assertRaisesRegex(ValueError, "分类支出包含多种币种"):
            category_transactions(self.ledger, "2026-01", "食品")

    def test_single_currency_comparison_ignores_unrelated_currencies(self):
        previous_expense = self.add_expense(
            "2025-12-10", "范围外消费", 9000, "食品"
        )
        self.ledger.register_refund(
            previous_expense["id"], 500, date="2026-02-01"
        )
        base_expense = self.ledger.add_transaction(
            "2026-01-10", "外币食品", -1000, "食品", currency="USD"
        )
        current_expense = self.ledger.add_transaction(
            "2026-02-05", "外币食品", -2000, "食品", currency="USD"
        )
        self.ledger.add_transaction("2026-01-20", "人民币收入", 10000, "工资")
        self.ledger.add_transaction(
            "2026-02-10", "未关联退款", 4000, "退款", kind="refund", currency="EUR"
        )
        self.ledger.add_transaction(
            "2026-02-12",
            "未到账退款",
            6000,
            "退款",
            kind="refund_pending",
            currency="GBP",
        )

        result = compare_months(self.ledger, "2026-02", "2026-01")

        self.assertEqual(result["currency"], "USD")
        self.assertEqual(result["base_total_cents"], 1000)
        self.assertEqual(result["total_cents"], 2000)
        self.assertEqual(result["delta_cents"], 1000)
        for month, expense in (
            ("2026-01", base_expense),
            ("2026-02", current_expense),
        ):
            with self.subTest(month=month):
                rows = category_transactions(self.ledger, month, "食品")
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["id"], expense["id"])
                self.assertEqual(rows[0]["currency"], "USD")

    def test_detail_currency_validation_uses_actual_split_categories(self):
        yuan_expense = self.add_expense("2026-01-10", "人民币采购", 1000, "食品")
        self.set_splits(
            yuan_expense["id"],
            [
                {"category": "食品", "amount_cents": 600},
                {"category": "家居", "amount_cents": 400},
            ],
        )
        dollar_expense = self.ledger.add_transaction(
            "2026-01-15", "美元采购", -1000, "食品", currency="USD"
        )
        self.set_splits(
            dollar_expense["id"],
            [
                {"category": "交通", "amount_cents": 700},
                {"category": "阅读", "amount_cents": 300},
            ],
        )

        food_rows = category_transactions(self.ledger, "2026-01", "食品")
        travel_rows = category_transactions(self.ledger, "2026-01", "交通")

        self.assertEqual(
            [(row["id"], row["currency"], row["amount_cents"]) for row in food_rows],
            [(yuan_expense["id"], "CNY", 600)],
        )
        self.assertEqual(
            [(row["id"], row["currency"], row["amount_cents"]) for row in travel_rows],
            [(dollar_expense["id"], "USD", 700)],
        )
        self.assertEqual(category_transactions(self.ledger, "2026-01", "未知分类"), [])

        self.set_splits(
            dollar_expense["id"],
            [
                {"category": "食品", "amount_cents": 700},
                {"category": "阅读", "amount_cents": 300},
            ],
        )
        with self.assertRaisesRegex(ValueError, "分类支出包含多种币种"):
            category_transactions(self.ledger, "2026-01", "食品")

    def test_fully_refunded_base_category_has_zero_baseline(self):
        food = self.add_expense("2026-01-10", "食品采购", 10000, "食品")
        returned = self.add_expense("2026-01-12", "退回商品", 3500, "已退清")
        self.ledger.register_refund(food["id"], 10000, date="2026-02-02")
        self.ledger.register_refund(returned["id"], 3500, date="2026-03-02")
        self.add_expense("2026-02-05", "重新采购", 1250, "食品")

        result = compare_months(self.ledger, "2026-02", "2026-01")

        self.assertEqual(result["base_total_cents"], 0)
        self.assertEqual(result["total_cents"], 1250)
        self.assertEqual(result["delta_cents"], 1250)
        self.assertEqual(
            result["categories"],
            [
                {
                    "category": "食品",
                    "current_cents": 1250,
                    "base_cents": 0,
                    "delta_cents": 1250,
                    "change_percent": None,
                }
            ],
        )
        self.assertEqual(
            result["base_summary"]["consumption"],
            {
                "gross_expense_cents": 13500,
                "refund_cents": 13500,
                "pending_refund_cents": 0,
                "net_expense_cents": 0,
            },
        )

    def test_comparing_month_with_itself_has_zero_changes_and_stable_category_order(self):
        food = self.add_expense("2026-01-10", "食品采购", 1000, "食品")
        self.add_expense("2026-01-12", "家居用品", 500, "家居")
        self.ledger.register_refund(food["id"], 200, date="2026-02-02")
        self.ledger.register_refund(
            food["id"], 100, date="2026-03-02", pending=True
        )
        self.ledger.add_transaction("2026-01-20", "工资到账", 200000, "工资")

        result = compare_months(self.ledger, "2026-01", "2026-01")

        self.assertEqual(result["month"], "2026-01")
        self.assertEqual(result["base_month"], "2026-01")
        self.assertEqual(result["total_cents"], 1300)
        self.assertEqual(result["base_total_cents"], 1300)
        self.assertEqual(result["delta_cents"], 0)
        self.assertEqual(result["summary"], result["base_summary"])
        self.assertEqual(
            result["categories"],
            [
                {
                    "category": "家居",
                    "current_cents": 500,
                    "base_cents": 500,
                    "delta_cents": 0,
                    "change_percent": 0.0,
                },
                {
                    "category": "食品",
                    "current_cents": 800,
                    "base_cents": 800,
                    "delta_cents": 0,
                    "change_percent": 0.0,
                },
            ],
        )

    def test_comparison_excludes_income_transfers_and_unreceived_or_unlinked_refunds(self):
        account_ledger = AccountLedger(self.db_path)
        bank = account_ledger.create_account("银行", 500000)
        wallet = account_ledger.create_account("钱包", 10000)
        old_expense = self.add_expense("2025-12-20", "旧月采购", 9000, "旧月消费")
        food = self.ledger.add_transaction(
            "2026-01-10", "食品采购", -10000, "食品", account_id=bank["id"]
        )
        self.ledger.add_transaction(
            "2026-02-05", "食品采购", -5000, "食品", account_id=wallet["id"]
        )
        refund = self.ledger.register_refund(
            food["id"], 2000, date="2026-02-02"
        )
        self.ledger.register_refund(
            food["id"], 1000, date="2026-02-03", pending=True
        )
        self.ledger.register_refund(old_expense["id"], 500, date="2026-02-04")
        self.ledger.add_transaction("2026-01-15", "普通收入", 200000, "食品")
        self.ledger.add_transaction("2026-02-15", "工资到账", 300000, "工资")
        self.ledger.add_transaction(
            "2026-02-16", "待关联退款", 4000, "退款", kind="refund"
        )
        self.ledger.add_transaction(
            "2026-02-17", "未到账退款", 6000, "退款", kind="refund_pending"
        )
        account_ledger.create_transfer(
            bank["id"], wallet["id"], 33333, "2026-01-15"
        )
        account_ledger.create_transfer(
            wallet["id"], bank["id"], 77777, "2026-02-15"
        )

        result = compare_months(self.ledger, "2026-02", "2026-01")

        self.assertEqual(result["base_total_cents"], 8000)
        self.assertEqual(result["total_cents"], 5000)
        self.assertEqual(result["delta_cents"], -3000)
        self.assertEqual(
            result["categories"],
            [
                {
                    "category": "食品",
                    "current_cents": 5000,
                    "base_cents": 8000,
                    "delta_cents": -3000,
                    "change_percent": -37.5,
                }
            ],
        )
        self.assertEqual(
            result["base_summary"]["consumption"],
            {
                "gross_expense_cents": 10000,
                "refund_cents": 2000,
                "pending_refund_cents": 1000,
                "net_expense_cents": 8000,
            },
        )
        self.assertEqual(
            result["summary"]["consumption"],
            {
                "gross_expense_cents": 5000,
                "refund_cents": 0,
                "pending_refund_cents": 0,
                "net_expense_cents": 5000,
            },
        )
        self.assertEqual(
            category_transactions(self.ledger, "2026-01", "食品"),
            [
                {
                    "id": food["id"],
                    "date": "2026-01-10",
                    "description": "食品采购",
                    "category": "食品",
                    "currency": "CNY",
                    "gross_expense_cents": 10000,
                    "refund_cents": 2000,
                    "amount_cents": 8000,
                    "refunds": [
                        {
                            "id": refund["id"],
                            "date": "2026-02-02",
                            "description": "食品采购退款",
                            "amount_cents": 2000,
                        }
                    ],
                }
            ],
        )
        self.assertEqual(category_transactions(self.ledger, "2026-02", "退款"), [])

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


if __name__ == "__main__":
    unittest.main()
