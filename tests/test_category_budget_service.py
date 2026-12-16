"""分类月预算服务边界测试。"""

import tempfile
import unittest
from pathlib import Path

from pocket_ledger.category_budgets.service import (
    copy_previous_month,
    monthly_progress,
    save_budget,
    set_budget_active,
)
from pocket_ledger.store import Ledger


class CategoryBudgetServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.ledger = Ledger(Path(self.temp.name) / "ledger.sqlite3")

    def tearDown(self):
        self.temp.cleanup()

    def test_copy_previous_month_crosses_year_and_preserves_existing_target(self):
        self.ledger.set_budget("2025-12", "餐饮", 100)
        self.ledger.set_budget("2025-12", "交通", 50)
        self.ledger.set_budget("2025-12", "订阅", 20)
        set_budget_active(self.ledger, "2025-12", "订阅", False)
        self.ledger.set_budget("2026-01", "餐饮", 75)
        set_budget_active(self.ledger, "2026-01", "餐饮", False)

        result = copy_previous_month(self.ledger, "2026-01")

        self.assertEqual(result, {"copied": 1, "skipped": 1})
        rows = monthly_progress(self.ledger, "2026-01", include_inactive=True)
        self.assertEqual(
            [(row["category"], row["amount_cents"], row["active"]) for row in rows],
            [("交通", 5000, True), ("餐饮", 7500, False)],
        )

    def test_save_budget_validates_month_category_and_amount(self):
        invalid_cases = (
            ("2026-13", "餐饮", 10, "月份格式应为 YYYY-MM"),
            (None, "餐饮", 10, "月份格式应为 YYYY-MM"),
            ("2026-01", "   ", 10, "分类不能为空"),
            ("2026-01", None, 10, "分类格式无效"),
            ("2026-01", "餐饮", "0.00", "预算金额必须大于 0"),
            ("2026-01", "餐饮", -1, "预算金额必须大于 0"),
            ("2026-01", "餐饮", "not-money", "金额格式无效"),
        )
        for month, category, amount, message in invalid_cases:
            with self.subTest(month=month, category=category, amount=amount):
                with self.assertRaisesRegex(ValueError, message):
                    save_budget(self.ledger, month, category, amount)

        self.assertEqual(monthly_progress(self.ledger, "2026-01"), [])


if __name__ == "__main__":
    unittest.main()
