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
            self.assertEqual(detail["transaction_count"], 1)
            self.assertEqual(detail["trend"], [{"month": "2026-02", "transaction_count": 1, "total_spend_cents": 500}])
            self.assertEqual(detail["transactions"][0]["id"], 3)


if __name__ == "__main__":
    unittest.main()
