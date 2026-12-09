"""交易拆分的金额与账本口径回归测试。"""

import tempfile
import unittest
from pathlib import Path

from pocket_ledger import database
from pocket_ledger.account_transfers import Ledger
from pocket_ledger.transaction_splits import service


class TransactionSplitsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "ledger.sqlite3"
        self.ledger = Ledger(self.db_path)
        self.account = self.ledger.create_account("日常账户", 20000)
        self.expense = self.ledger.add_transaction(
            "2026-12-12", "超市账单", 12000, "未分类", self.account["id"], "expense"
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_split_reclassifies_without_changing_transaction_or_balance(self):
        conn = database.connect(self.db_path)
        try:
            before = self.ledger.list_accounts()[0]["balance_cents"]
            rows = service.set_splits(conn, self.expense["id"], [
                {"category": "食品", "amount_cents": 7000, "note": "蔬果"},
                {"category": "日用品", "amount_cents": 3000, "note": "清洁用品"},
                {"category": "个护用品", "amount_cents": 2000, "note": "洗护用品"},
            ])
            self.assertEqual(sum(row["amount_cents"] for row in rows), 12000)
            self.assertEqual(service.monthly_total(conn, "2026-12"), 12000)
            self.assertEqual(service.category_totals(conn, "2026-12"), {
                "个护用品": 2000, "日用品": 3000, "食品": 7000,
            })
            self.assertEqual(sum(service.category_totals(conn, "2026-12").values()), 12000)
            self.assertEqual(self.ledger.transactions()[0]["amount_cents"], -12000)
            self.assertEqual(self.ledger.list_accounts()[0]["balance_cents"], before)
        finally:
            conn.close()

    def test_split_amount_must_equal_original_and_failed_edit_keeps_saved_rows(self):
        conn = database.connect(self.db_path)
        try:
            service.set_splits(conn, self.expense["id"], [
                {"category": "食品", "amount_cents": 7000},
                {"category": "日用品", "amount_cents": 5000},
            ])
            with self.assertRaisesRegex(ValueError, "拆分金额之和"):
                service.set_splits(conn, self.expense["id"], [
                    {"category": "食品", "amount_cents": 7000},
                    {"category": "日用品", "amount_cents": 4000},
                ])
            self.assertEqual(sum(row["amount_cents"] for row in service.get_splits(conn, self.expense["id"])), 12000)
        finally:
            conn.close()

    def test_linked_refund_is_apportioned_once_without_changing_cashflow_month(self):
        conn = database.connect(self.db_path)
        try:
            service.set_splits(conn, self.expense["id"], [
                {"category": "食品", "amount_cents": 7000},
                {"category": "日用品", "amount_cents": 3000},
                {"category": "个护用品", "amount_cents": 2000},
            ])
        finally:
            conn.close()

        refund = self.ledger.add_transaction(
            "2027-01-03", "超市部分退款", 3000, "退款", kind="refund"
        )
        self.ledger.link_refund(refund["id"], self.expense["id"])

        december = self.ledger.summary("2026-12")
        categories = {row["category"]: row for row in december["categories"]}
        self.assertEqual(december["cashflow"]["expense_cents"], 12000)
        self.assertEqual(december["cashflow"]["refund_cents"], 0)
        self.assertEqual(sum(row["expenses"] for row in december["categories"]), 120)
        self.assertEqual(sum(row["refund_cents"] for row in december["categories"]), 3000)
        self.assertEqual(sum(row["net_expense_cents"] for row in december["categories"]), 9000)
        self.assertEqual({name: row["refund_cents"] for name, row in categories.items()}, {
            "食品": 1750, "日用品": 750, "个护用品": 500,
        })

        january = self.ledger.summary("2027-01")
        self.assertEqual(january["cashflow"]["expense_cents"], 0)
        self.assertEqual(january["cashflow"]["refund_cents"], 3000)
        self.assertEqual(january["net"], 30)
        self.assertEqual(sum(row["refund_cents"] for row in january["categories"]), 0)


if __name__ == "__main__":
    unittest.main()
