"""商家汇总的金额、日期筛选和交易明细。"""

import tempfile
import unittest
from pathlib import Path

from pocket_ledger.merchant_summary import (
    list_merchants,
    merchant_detail,
    monthly_payee_summary,
    payee_detail,
)
from pocket_ledger.store import Ledger


class MerchantSummaryTest(unittest.TestCase):
    def test_lists_and_filters_merchant_spending(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = Ledger(Path(directory) / "ledger.db")
            ledger.add_transaction("2026-01-03", "青禾超市", -1250, "食品")
            ledger.add_transaction("2026-01-08", "青禾超市", -750, "食品")
            ledger.add_transaction("2026-02-02", "青禾超市", -500, "日用")
            ledger.add_transaction("2026-02-03", "山野咖啡", -880, "餐饮")
            ledger.add_transaction("2026-02-04", "工资", 100000, "收入")

            all_merchants = list_merchants(ledger)
            self.assertEqual(
                [(row["merchant"], row["transaction_count"], row["total_cents"], row["latest_date"])
                 for row in all_merchants],
                [("青禾超市", 3, 2500, "2026-02-02"), ("山野咖啡", 1, 880, "2026-02-03")],
            )

            detail = merchant_detail(ledger, "青禾超市", "2026-02-01", "2026-02-28")
            self.assertEqual(detail["total_cents"], 500)
            self.assertEqual(detail["transaction_count"], 1)
            self.assertEqual(detail["trend"], [{"month": "2026-02", "transaction_count": 1, "total_spend_cents": 500}])
            self.assertEqual(detail["transactions"][0]["id"], 3)

    def test_monthly_payees_use_exact_names_and_received_linked_refunds(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = Ledger(Path(directory) / "ledger.db")
            first_expense = ledger.add_transaction("2026-01-28", "青禾超市", -2500, "食品")
            second_expense = ledger.add_transaction("2026-01-30", "青禾超市", -700, "日用")
            branch_expense = ledger.add_transaction("2026-01-29", "青禾超市分店", -900, "食品")

            first_refund = ledger.add_transaction("2026-02-03", "首笔退款到账", 600, "退款", kind="refund")
            second_refund = ledger.add_transaction("2026-02-04", "第二笔退款到账", 200, "退款", kind="refund")
            unlinked_refund = ledger.add_transaction("2026-02-05", "未关联退款", 450, "退款", kind="refund")
            pending_refund = ledger.add_transaction("2026-02-06", "退款处理中", 100, "退款", kind="refund_pending")
            branch_refund = ledger.add_transaction("2026-02-07", "分店退款到账", 100, "退款", kind="refund")
            ledger.link_refund(first_refund["id"], first_expense["id"])
            ledger.link_refund(second_refund["id"], first_expense["id"])
            ledger.link_refund(pending_refund["id"], first_expense["id"])
            ledger.link_refund(branch_refund["id"], branch_expense["id"])

            january = monthly_payee_summary(ledger, "2026-01")
            self.assertEqual(january["month"], "2026-01")
            self.assertEqual(
                january["payees"],
                [
                    {
                        "payee": "青禾超市",
                        "expense_cents": 3200,
                        "refund_cents": 0,
                        "net_cents": 3200,
                        "expense_count": 2,
                        "refund_count": 0,
                    },
                    {
                        "payee": "青禾超市分店",
                        "expense_cents": 900,
                        "refund_cents": 0,
                        "net_cents": 900,
                        "expense_count": 1,
                        "refund_count": 0,
                    },
                ],
            )

            february = monthly_payee_summary(ledger, "2026-02")
            self.assertEqual(
                february["payees"],
                [
                    {
                        "payee": "青禾超市分店",
                        "expense_cents": 0,
                        "refund_cents": 100,
                        "net_cents": -100,
                        "expense_count": 0,
                        "refund_count": 1,
                    },
                    {
                        "payee": "青禾超市",
                        "expense_cents": 0,
                        "refund_cents": 800,
                        "net_cents": -800,
                        "expense_count": 0,
                        "refund_count": 2,
                    },
                ],
            )

            january_detail = payee_detail(ledger, "青禾超市", "2026-01")
            self.assertEqual(january_detail["expense_cents"], 3200)
            self.assertEqual(january_detail["refund_cents"], 0)
            self.assertEqual(january_detail["net_cents"], 3200)
            self.assertEqual(january_detail["expense_count"], 2)
            self.assertEqual(january_detail["refund_count"], 0)
            self.assertEqual(
                [row["id"] for row in january_detail["expenses"]],
                [second_expense["id"], first_expense["id"]],
            )

            february_detail = payee_detail(ledger, "青禾超市", "2026-02")
            self.assertEqual(february_detail["expense_cents"], 0)
            self.assertEqual(february_detail["refund_cents"], 800)
            self.assertEqual(february_detail["net_cents"], -800)
            self.assertEqual(february_detail["expense_count"], 0)
            self.assertEqual(february_detail["refund_count"], 2)
            self.assertEqual(february_detail["expenses"], [])
            self.assertEqual(
                [row["id"] for row in february_detail["refunds"]],
                [second_refund["id"], first_refund["id"]],
            )
            self.assertEqual(
                [row["linked_expense_id"] for row in february_detail["refunds"]],
                [first_expense["id"], first_expense["id"]],
            )
            self.assertEqual(
                [row["amount_cents"] for row in february_detail["refunds"]],
                [200, 600],
            )
            self.assertEqual(february_detail["refunds"][0]["kind"], "refund")
            self.assertNotIn(unlinked_refund["id"], [row["id"] for row in february_detail["refunds"]])
            self.assertNotIn(pending_refund["id"], [row["id"] for row in february_detail["refunds"]])

    def test_existing_merchant_summary_keeps_gross_totals_and_shape(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = Ledger(Path(directory) / "ledger.db")
            expense = ledger.add_transaction("2026-02-01", "青禾超市", -2000, "食品")
            ledger.add_transaction("2026-02-02", "山野咖啡", -900, "餐饮")
            refund = ledger.add_transaction("2026-02-03", "退款到账", 1800, "退款", kind="refund")
            ledger.link_refund(refund["id"], expense["id"])

            merchants = list_merchants(ledger)
            self.assertEqual([row["merchant"] for row in merchants], ["青禾超市", "山野咖啡"])
            self.assertEqual(
                merchants[0],
                {
                    "merchant": "青禾超市",
                    "transaction_count": 1,
                    "total_cents": 2000,
                    "latest_date": "2026-02-01",
                },
            )
            detail = merchant_detail(ledger, "青禾超市")
            self.assertEqual(detail["total_cents"], 2000)
            self.assertEqual(
                detail["trend"],
                [{"month": "2026-02", "transaction_count": 1, "total_spend_cents": 2000}],
            )
            self.assertEqual(
                set(detail),
                {
                    "merchant",
                    "start_date",
                    "end_date",
                    "transaction_count",
                    "total_cents",
                    "latest_date",
                    "trend",
                    "transactions",
                },
            )
            self.assertEqual(
                set(detail["transactions"][0]),
                {"id", "date", "description", "amount_cents", "amount", "category", "kind"},
            )

    def test_payee_month_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = Ledger(Path(directory) / "ledger.db")
            with self.assertRaises(ValueError):
                monthly_payee_summary(ledger, "2026-13")
            with self.assertRaises(ValueError):
                payee_detail(ledger, "青禾超市", "2026-2")
            with self.assertRaises(ValueError):
                payee_detail(ledger, "  ", "2026-02")

    def test_payee_detail_matches_sqlite_trim_grouping(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = Ledger(Path(directory) / "ledger.db")
            expense = ledger.add_transaction("2026-02-01", "旧商家", -1250, "购物")
            with ledger._connection() as db:
                db.execute(
                    "UPDATE transactions SET description = char(9) || description || char(9) WHERE id = ?",
                    (expense["id"],),
                )

            summary = monthly_payee_summary(ledger, "2026-02")
            payee = summary["payees"][0]["payee"]
            self.assertEqual(payee, "\t旧商家\t")
            detail = payee_detail(ledger, f" {payee} ", "2026-02")
            self.assertEqual(detail["payee"], payee)
            self.assertEqual(detail["expense_cents"], 1250)
            self.assertEqual([row["id"] for row in detail["expenses"]], [expense["id"]])


if __name__ == "__main__":
    unittest.main()
