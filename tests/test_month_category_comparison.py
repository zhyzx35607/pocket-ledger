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

    def test_category_details_preserve_expense_note(self):
        expense = self.ledger.add_transaction(
            "2026-01-05", "拆分月度消费", -1000, "未分类", note="核对备注"
        )
        self.set_splits(
            expense["id"],
            [
                {"category": "食品", "amount_cents": 600},
                {"category": "家居", "amount_cents": 400},
            ],
        )

        rows = category_transactions(self.ledger, "2026-01", "食品")

        self.assertEqual(rows[0]["note"], "核对备注")

    def test_currency_comparisons_reconcile_with_split_and_refund_details(self):
        cny_base = self.add_expense("2026-01-10", "人民币食品", 10000, "食品")
        cny_transport = self.add_expense("2026-01-12", "人民币交通", 500, "交通")
        cny_refund = self.ledger.register_refund(
            cny_base["id"], 2000, date="2026-02-02"
        )
        cny_current = self.add_expense("2026-02-05", "人民币食品", 4000, "食品")
        usd_base = self.ledger.add_transaction(
            "2026-01-05", "美元拆分采购", -3000, "未分类", currency="USD",
            note="美元采购备注",
            splits=[
                {"category": "食品", "amount_cents": 2000},
                {"category": "家居", "amount_cents": 1000},
            ],
        )
        usd_base_refund = self.ledger.register_refund(
            usd_base["id"], 600, date="2026-02-03",
            allocations=[
                {"category": "食品", "amount_cents": 400},
                {"category": "家居", "amount_cents": 200},
            ],
        )
        pending_refund = self.ledger.register_refund(
            usd_base["id"], 300, date="2026-02-04", pending=True
        )
        usd_current = self.ledger.add_transaction(
            "2026-02-06", "美元食品", -1200, "食品", currency="USD"
        )
        usd_current_refund = self.ledger.register_refund(
            usd_current["id"], 200, date="2026-03-01"
        )
        usd_reading = self.ledger.add_transaction(
            "2026-02-07", "美元书籍", -700, "阅读", currency="USD"
        )
        expected = {
            "CNY": {
                "totals": (8500, 4000, -4500),
                "categories": {"食品": (8000, 4000), "交通": (500, 0)},
                "expenses": {
                    ("2026-01", "食品"): [cny_base["id"]],
                    ("2026-01", "交通"): [cny_transport["id"]],
                    ("2026-02", "食品"): [cny_current["id"]],
                },
                "refunds": {("2026-01", "食品"): [cny_refund["id"]]},
            },
            "USD": {
                "totals": (2400, 1700, -700),
                "categories": {"食品": (1600, 1000), "家居": (800, 0), "阅读": (0, 700)},
                "expenses": {
                    ("2026-01", "食品"): [usd_base["id"]],
                    ("2026-01", "家居"): [usd_base["id"]],
                    ("2026-02", "食品"): [usd_current["id"]],
                    ("2026-02", "阅读"): [usd_reading["id"]],
                },
                "refunds": {
                    ("2026-01", "食品"): [usd_base_refund["id"]],
                    ("2026-01", "家居"): [usd_base_refund["id"]],
                    ("2026-02", "食品"): [usd_current_refund["id"]],
                },
            },
        }

        default = compare_months(self.ledger, "2026-02", "2026-01")
        self.assertEqual(
            default, compare_months(self.ledger, "2026-02", "2026-01", currency="CNY")
        )
        self.assertEqual(
            compare_months(self.ledger, "2026-02", "2026-01", currency=" usd "),
            compare_months(self.ledger, "2026-02", "2026-01", currency="USD"),
        )
        for currency, values in expected.items():
            with self.subTest(currency=currency):
                result = compare_months(
                    self.ledger, "2026-02", "2026-01", currency=currency
                )
                self.assertEqual(result["currency"], currency)
                self.assertEqual(result["currencies"], ["CNY", "USD"])
                self.assertEqual(
                    (result["base_total_cents"], result["total_cents"], result["delta_cents"]),
                    values["totals"],
                )
                self.assertEqual(
                    {row["category"]: (row["base_cents"], row["current_cents"])
                     for row in result["categories"]},
                    values["categories"],
                )
                for month, summary_key in (
                    ("2026-01", "base_summary"), ("2026-02", "summary")
                ):
                    summary = self.ledger.summary(month, currency=currency)
                    self.assertEqual(result[summary_key], summary)
                    summary_categories = {row["category"]: row for row in summary["categories"]}
                    for category, amounts in values["categories"].items():
                        rows = category_transactions(
                            self.ledger, month, category, currency=currency
                        )
                        self.assertEqual(
                            [row["id"] for row in rows],
                            values["expenses"].get((month, category), []),
                        )
                        self.assertEqual(
                            sum(row["amount_cents"] for row in rows),
                            amounts[0 if month == "2026-01" else 1],
                        )
                        self.assertEqual(
                            sum(row["refund_cents"] for row in rows),
                            summary_categories.get(category, {}).get("refund_cents", 0),
                        )
                        refunds = [refund for row in rows for refund in row["refunds"]]
                        self.assertEqual(
                            [refund["id"] for refund in refunds],
                            values["refunds"].get((month, category), []),
                        )
                        self.assertNotIn(pending_refund["id"], [refund["id"] for refund in refunds])
                        self.assertTrue(all(row["currency"] == currency for row in rows))
                        self.assertTrue(all(refund["currency"] == currency for refund in refunds))
                        if currency == "CNY":
                            self.assertEqual(rows, category_transactions(self.ledger, month, category))
        usd_rows = category_transactions(self.ledger, "2026-01", "食品", currency=" usd ")
        self.assertEqual(usd_rows[0]["note"], "美元采购备注")
        self.assertEqual(usd_rows[0]["refunds"][0]["amount_cents"], 400)
        self.assertEqual(usd_rows[0]["refunds"][0]["date"], "2026-02-03")

    def test_summary_currency_filter_preserves_unfiltered_legacy_totals(self):
        for currency, income, expense, refund in (("CNY", 10000, 2000, 500), ("USD", 5000, 1000, 200)):
            self.ledger.add_transaction("2026-01-02", "收入", income, "工资", currency=currency)
            transaction = self.ledger.add_transaction(
                "2026-01-03", "食品", -expense, "食品", currency=currency
            )
            self.ledger.register_refund(transaction["id"], refund, date="2026-02-02")

        unfiltered = self.ledger.summary("2026-01")
        cny = self.ledger.summary("2026-01", currency=" cny ")
        usd = self.ledger.summary("2026-01", currency="USD")

        self.assertEqual(unfiltered, self.ledger.summary("2026-01", currency=None))
        self.assertEqual((unfiltered["income"], unfiltered["expenses"], unfiltered["net"]), (150.0, 30.0, 120.0))
        self.assertEqual((cny["income"], cny["expenses"], cny["net"]), (100.0, 20.0, 80.0))
        self.assertEqual((usd["income"], usd["expenses"], usd["net"]), (50.0, 10.0, 40.0))
        self.assertEqual(cny["consumption"]["net_expense_cents"], 1500)
        self.assertEqual(usd["consumption"]["net_expense_cents"], 800)
        for field in unfiltered["cashflow"]:
            self.assertEqual(unfiltered["cashflow"][field], cny["cashflow"][field] + usd["cashflow"][field])
        for currency, refund in (("CNY", 500), ("USD", 200)):
            february = self.ledger.summary("2026-02", currency=currency)
            self.assertEqual(february["cashflow"]["refund_cents"], refund)
            self.assertEqual(february["consumption"]["net_expense_cents"], 0)

    def test_requested_currency_without_transactions_has_empty_totals_and_details(self):
        self.add_expense("2026-01-05", "人民币食品", 1000, "食品")
        self.ledger.add_transaction("2026-02-05", "美元食品", -2000, "食品", currency="USD")

        result = compare_months(self.ledger, "2026-02", "2026-01", currency=" gbp ")

        self.assertEqual(result["currency"], "GBP")
        self.assertEqual(result["currencies"], ["CNY", "GBP", "USD"])
        self.assertEqual((result["base_total_cents"], result["total_cents"], result["delta_cents"]), (0, 0, 0))
        self.assertEqual(result["categories"], [])
        for month in ("2026-01", "2026-02"):
            self.assertEqual(category_transactions(self.ledger, month, "食品", currency="GBP"), [])
            self.assertEqual(self.ledger.summary(month, currency="GBP")["categories"], [])

    def test_blank_currency_is_rejected_by_comparison_details_and_summary(self):
        for currency in ("", " \t "):
            with self.subTest(currency=currency):
                with self.assertRaisesRegex(ValueError, "币种不能为空"):
                    compare_months(self.ledger, "2026-02", "2026-01", currency=currency)
                with self.assertRaisesRegex(ValueError, "币种不能为空"):
                    category_transactions(self.ledger, "2026-01", "食品", currency=currency)
                with self.assertRaisesRegex(ValueError, "币种不能为空"):
                    self.ledger.summary("2026-01", currency=currency)


if __name__ == "__main__":
    unittest.main()
