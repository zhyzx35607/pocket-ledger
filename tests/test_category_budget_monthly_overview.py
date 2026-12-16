"""分类月预算概览测试。"""

import tempfile
import unittest
from pathlib import Path

from pocket_ledger.category_budgets.service import monthly_overview
from pocket_ledger.store import Ledger


class CategoryBudgetMonthlyOverviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "ledger.sqlite3"
        self.ledger = Ledger(self.db_path)

    def tearDown(self):
        self.temp.cleanup()

    def test_month_without_budgets_or_expenses_has_no_rows(self):
        self.assertEqual(monthly_overview(self.ledger, "2026-01"), [])

    def test_expense_without_active_budget_is_marked_unbudgeted(self):
        self.ledger.add_transaction("2026-01-05", "午餐", -2550, "餐饮")

        rows = monthly_overview(self.ledger, "2026-01")

        self.assertEqual(
            rows,
            [
                {
                    "category": "餐饮",
                    "budget_cents": None,
                    "spent_cents": 2550,
                    "remaining_cents": None,
                    "progress": None,
                    "over_budget": None,
                    "status": "未设置预算",
                }
            ],
        )

    def test_active_budget_within_budget_reports_remaining_amount(self):
        self.ledger.set_budget("2026-01", "餐饮", 100)
        self.ledger.add_transaction("2026-01-05", "午餐", -4550, "餐饮")

        rows = monthly_overview(self.ledger, "2026-01")

        self.assertEqual(
            rows,
            [
                {
                    "category": "餐饮",
                    "budget_cents": 10000,
                    "spent_cents": 4550,
                    "remaining_cents": 5450,
                    "progress": 0.455,
                    "over_budget": False,
                    "status": "剩余 54.50 元",
                }
            ],
        )

    def test_active_budget_overspend_reports_amount_over_budget(self):
        self.ledger.set_budget("2026-01", "餐饮", 50)
        self.ledger.add_transaction("2026-01-05", "午餐", -5750, "餐饮")

        rows = monthly_overview(self.ledger, "2026-01")

        self.assertEqual(
            rows,
            [
                {
                    "category": "餐饮",
                    "budget_cents": 5000,
                    "spent_cents": 5750,
                    "remaining_cents": -750,
                    "progress": 1.15,
                    "over_budget": True,
                    "status": "超支 7.50 元",
                }
            ],
        )


if __name__ == "__main__":
    unittest.main()
