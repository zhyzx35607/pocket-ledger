"""按相同日期范围对比本月与上月净支出的回归测试。"""

import tempfile
import unittest
from pathlib import Path

from pocket_ledger.account_transfers.service import Ledger as AccountLedger
from pocket_ledger.month_category_comparison.service import compare_spending_change
from pocket_ledger.store import Ledger


class SpendingChangeServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "ledger.sqlite3"
        self.ledger = Ledger(self.db_path)

    def tearDown(self):
        self.temp.cleanup()

    def test_compares_same_day_windows_and_conserves_category_deltas_per_currency(self):
        food = self.ledger.add_transaction("2026-04-01", "食品采购", -10000, "餐饮")
        transport = self.ledger.add_transaction("2026-04-15", "交通卡", -5000, "交通")
        self.ledger.add_transaction("2026-04-15", "旧娱乐", -100, "娱乐")
        self.ledger.add_transaction("2026-04-16", "基准范围外", -20000, "范围外")
        self.ledger.register_refund(food["id"], 2000, date="2026-05-10")
        self.ledger.register_refund(transport["id"], 1000, date="2026-05-11", pending=True)

        self.ledger.add_transaction("2026-05-01", "食品采购", -3000, "餐饮")
        self.ledger.add_transaction(
            "2026-05-15",
            "分类拆分消费",
            -8000,
            "未分类",
            splits=[
                {"category": "餐饮", "amount_cents": 3000},
                {"category": "交通", "amount_cents": 5000},
            ],
        )
        self.ledger.add_transaction("2026-05-15", "娱乐活动", -2500, "娱乐")
        self.ledger.add_transaction("2026-05-16", "当前范围外", -30000, "范围外")
        self.ledger.add_transaction("2026-05-05", "工资", 500000, "收入")
        self.ledger.add_transaction("2026-05-06", "未关联退款", 99999, "退款", kind="refund")
        self.ledger.add_transaction("2026-04-15", "美元基准", -500, "订阅", currency="USD")
        self.ledger.add_transaction("2026-05-15", "美元当前", -800, "订阅", currency="USD")

        account_ledger = AccountLedger(self.db_path)
        bank = account_ledger.create_account("银行", 100000)
        wallet = account_ledger.create_account("钱包", 10000)
        account_ledger.create_transfer(bank["id"], wallet["id"], 2500, "2026-05-10")

        result = compare_spending_change(self.ledger, "2026-05-15")

        self.assertEqual(
            (result["current_start"], result["current_end"], result["base_start"], result["base_end"]),
            ("2026-05-01", "2026-05-15", "2026-04-01", "2026-04-15"),
        )
        self.assertEqual(
            result["groups"],
            [
                {
                    "currency": "CNY",
                    "total_cents": 13500,
                    "base_total_cents": 13100,
                    "delta_cents": 400,
                    "categories": [
                        {"category": "娱乐", "current_cents": 2500, "base_cents": 100, "delta_cents": 2400},
                        {"category": "交通", "current_cents": 5000, "base_cents": 5000, "delta_cents": 0},
                        {"category": "餐饮", "current_cents": 6000, "base_cents": 8000, "delta_cents": -2000},
                    ],
                },
                {
                    "currency": "USD",
                    "total_cents": 800,
                    "base_total_cents": 500,
                    "delta_cents": 300,
                    "categories": [
                        {"category": "订阅", "current_cents": 800, "base_cents": 500, "delta_cents": 300},
                    ],
                },
            ],
        )
        for group in result["groups"]:
            self.assertEqual(
                sum(item["current_cents"] for item in group["categories"]),
                group["total_cents"],
            )
            self.assertEqual(
                sum(item["base_cents"] for item in group["categories"]),
                group["base_total_cents"],
            )
            self.assertEqual(
                sum(item["delta_cents"] for item in group["categories"]),
                group["delta_cents"],
            )

    def test_leap_day_cutoff_includes_february_month_end(self):
        self.ledger.add_transaction("2024-02-28", "二月二十八日", -1200, "餐饮")
        self.ledger.add_transaction("2024-02-29", "闰日", -2300, "餐饮")
        self.ledger.add_transaction("2024-03-01", "三月首日", -3400, "餐饮")
        self.ledger.add_transaction("2024-03-31", "三月末日", -4500, "餐饮")

        result = compare_spending_change(self.ledger, "2024-03-31")

        self.assertEqual(result["base_start"], "2024-02-01")
        self.assertEqual(result["base_end"], "2024-02-29")
        self.assertEqual(result["current_start"], "2024-03-01")
        self.assertEqual(result["current_end"], "2024-03-31")
        self.assertEqual(result["groups"][0]["base_total_cents"], 3500)
        self.assertEqual(result["groups"][0]["total_cents"], 7900)

    def test_year_boundary_clips_previous_month_to_same_day(self):
        self.ledger.add_transaction("2024-12-02", "十二月二日", -700, "餐饮")
        self.ledger.add_transaction("2024-12-03", "十二月三日", -800, "餐饮")
        self.ledger.add_transaction("2025-01-02", "一月二日", -900, "餐饮")
        self.ledger.add_transaction("2025-01-03", "一月三日", -1000, "餐饮")

        result = compare_spending_change(self.ledger, "2025-01-02")

        self.assertEqual(
            (result["base_start"], result["base_end"], result["current_start"], result["current_end"]),
            ("2024-12-01", "2024-12-02", "2025-01-01", "2025-01-02"),
        )
        self.assertEqual(result["groups"][0]["base_total_cents"], 700)
        self.assertEqual(result["groups"][0]["total_cents"], 900)

    def test_new_category_uses_zero_baseline_and_empty_ledger_returns_no_groups(self):
        self.ledger.add_transaction("2026-06-10", "新分类消费", -1234, "新分类")

        result = compare_spending_change(self.ledger, "2026-06-10")

        self.assertEqual(
            result["groups"][0]["categories"],
            [{"category": "新分类", "current_cents": 1234, "base_cents": 0, "delta_cents": 1234}],
        )
        self.assertEqual(result["groups"][0]["delta_cents"], 1234)

        empty = Ledger(Path(self.temp.name) / "empty.sqlite3")
        self.assertEqual(compare_spending_change(empty, "2026-06-10")["groups"], [])

    def test_cutoff_requires_a_real_canonical_iso_date(self):
        for cutoff in ("2026-6-10", "2026-02-30", "not-a-date"):
            with self.subTest(cutoff=cutoff):
                with self.assertRaisesRegex(ValueError, "有效的 YYYY-MM-DD"):
                    compare_spending_change(self.ledger, cutoff)


if __name__ == "__main__":
    unittest.main()
