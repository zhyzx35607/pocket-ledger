"""商家汇总的金额、日期筛选和交易明细。"""

import tempfile
import unittest
from pathlib import Path

from pocket_ledger.merchant_summary import list_merchants, merchant_detail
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
            self.assertEqual(detail["gross_cents"], 500)
            self.assertEqual(detail["refund_cents"], 0)
            self.assertEqual(detail["net_cents"], 500)
            self.assertEqual(detail["transaction_count"], 1)
            self.assertEqual(detail["trend"], [{
                "month": "2026-02", "transaction_count": 1, "total_spend_cents": 500,
                "gross_cents": 500, "refund_cents": 0, "net_cents": 500,
            }])
            self.assertEqual(detail["transactions"][0]["id"], 3)

    def test_received_refunds_reduce_net_spend_at_expense_date_and_do_not_touch_categories(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = Ledger(Path(directory) / "ledger.db")
            alpha_expense = ledger.add_transaction("2026-01-10", "青禾超市", -10000, "食品")
            ledger.add_transaction("2026-01-20", "山野咖啡", -9000, "餐饮")
            received_refund = ledger.register_refund(
                alpha_expense["id"], 2000, date="2026-02-04", description="青禾退款"
            )
            ledger.register_refund(
                alpha_expense["id"], 1000, date="2026-02-05", description="青禾待退款", pending=True
            )
            ledger.add_transaction("2026-02-06", "青禾超市", 3000, "退款", kind="refund")

            category_summary = ledger.summary("2026-01")["categories"]
            merchants = list_merchants(ledger, "2026-01-01", "2026-01-31")

            self.assertEqual(
                [(row["merchant"], row["total_cents"], row["gross_cents"], row["refund_cents"], row["net_cents"])
                 for row in merchants],
                [("山野咖啡", 9000, 9000, 0, 9000), ("青禾超市", 10000, 10000, 2000, 8000)],
            )

            detail = merchant_detail(ledger, "青禾超市", "2026-01-01", "2026-01-31")
            self.assertEqual(detail["total_cents"], 10000)
            self.assertEqual(detail["gross_cents"], 10000)
            self.assertEqual(detail["refund_cents"], 2000)
            self.assertEqual(detail["net_cents"], 8000)
            self.assertEqual(detail["trend"], [{
                "month": "2026-01", "transaction_count": 1, "total_spend_cents": 10000,
                "gross_cents": 10000, "refund_cents": 2000, "net_cents": 8000,
            }])
            self.assertEqual(len(detail["transactions"]), 1)
            self.assertEqual(detail["transactions"][0]["refund_cents"], 2000)
            self.assertEqual(detail["transactions"][0]["net_spend_cents"], 8000)
            self.assertEqual(detail["refunds"], [{
                "id": received_refund["id"], "date": "2026-02-04", "description": "青禾退款",
                "amount_cents": 2000, "amount": 20.0, "category": "食品", "kind": "refund",
                "expense_id": alpha_expense["id"], "expense_date": "2026-01-10", "merchant": "青禾超市",
            }])
            self.assertEqual(list_merchants(ledger, "2026-02-01", "2026-02-28"), [])
            self.assertEqual(ledger.summary("2026-01")["categories"], category_summary)


if __name__ == "__main__":
    unittest.main()
