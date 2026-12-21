"""历史重复扣款的自然月识别、退款语义和只读报告。"""

import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from pocket_ledger.recurring_charges import recurring_charges, recurring_charges_report
from pocket_ledger.store import Ledger


class RecurringChargesTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "ledger.sqlite3"
        self.ledger = Ledger(self.path)

    def add_series(
        self,
        merchant="云空间",
        months=("2026-01", "2026-02", "2026-03"),
        amount_cents=-990,
        **kwargs,
    ):
        return [
            self.ledger.add_transaction(
                month + "-15", merchant, amount_cents, "服务", **kwargs
            )
            for month in months
        ]

    def test_detects_natural_months_across_year_and_preserves_source_transactions(self):
        transactions = [
            self.ledger.add_transaction(tx_date, "云空间", -1299, "软件", note="年末扣款")
            for tx_date in ("2025-11-30", "2025-12-01", "2026-01-31")
        ]
        with self.ledger._connection() as db:
            db.execute(
                "UPDATE transactions SET description = ?, currency = ? WHERE id = ?",
                ("  云空间  ", " cny ", transactions[0]["id"]),
            )

        candidates = recurring_charges(self.ledger)

        self.assertEqual(len(candidates), 1)
        candidate = candidates[0]
        self.assertEqual(candidate["merchant"], "云空间")
        self.assertEqual(candidate["currency"], "CNY")
        self.assertEqual(candidate["amount_cents"], 1299)
        self.assertEqual(candidate["months"], ["2025-11", "2025-12", "2026-01"])
        self.assertEqual(candidate["month_count"], 3)
        self.assertEqual(candidate["first_month"], "2025-11")
        self.assertEqual(candidate["last_month"], "2026-01")
        self.assertEqual(
            candidate["transaction_ids"], [item["id"] for item in transactions]
        )
        self.assertEqual(candidate["transactions"][0]["description"], "  云空间  ")
        self.assertEqual(candidate["transactions"][0]["note"], "年末扣款")
        self.assertEqual(candidate["transactions"][0]["category"], "软件")
        self.assertEqual(candidate["transactions"][0]["month"], "2025-11")
        self.assertTrue(
            all(item["amount_cents"] == -1299 for item in candidate["transactions"])
        )

    def test_returns_longest_run_once_and_keeps_all_same_month_transactions(self):
        transactions = self.add_series(
            months=("2026-01", "2026-02", "2026-03", "2026-04")
        )
        extra = self.ledger.add_transaction("2026-02-20", "云空间", -990, "服务")

        candidates = recurring_charges(self.ledger)

        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["month_count"], 4)
        self.assertEqual(
            candidates[0]["transaction_ids"],
            [
                transactions[0]["id"],
                transactions[1]["id"],
                extra["id"],
                transactions[2]["id"],
                transactions[3]["id"],
            ],
        )
        report = recurring_charges_report(self.ledger, "2026-02")
        self.assertEqual(report["monthly_totals_by_currency_cents"], {"CNY": 1980})

    def test_two_months_gaps_and_same_month_duplicates_do_not_qualify(self):
        self.add_series("只有两月", ("2026-01", "2026-02"))
        self.add_series("缺少月份", ("2026-01", "2026-02", "2026-04"))
        self.add_series("同月多笔", ("2026-01", "2026-01", "2026-01"))

        self.assertEqual(recurring_charges(self.ledger), [])

    def test_keeps_qualifying_runs_on_either_side_of_a_gap_separate(self):
        self.add_series(
            months=(
                "2026-01", "2026-02", "2026-03",
                "2026-05", "2026-06", "2026-07",
                "2026-09", "2026-10",
            )
        )

        candidates = recurring_charges(self.ledger)

        self.assertEqual(
            [item["months"] for item in candidates],
            [
                ["2026-01", "2026-02", "2026-03"],
                ["2026-05", "2026-06", "2026-07"],
            ],
        )
        self.assertEqual(
            recurring_charges_report(self.ledger, "2026-05")[
                "monthly_totals_by_currency_cents"
            ],
            {"CNY": 990},
        )

    def test_groups_by_merchant_currency_and_exact_single_charge_amount(self):
        self.add_series("云空间", amount_cents=-990, currency="CNY")
        self.add_series("云空间", amount_cents=-990, currency="USD")
        self.add_series("云空间", amount_cents=-991, currency="CNY")
        self.add_series("视频会员", amount_cents=-990, currency="CNY")
        self.add_series("变价商家", ("2026-01",), -990, currency="CNY")
        self.add_series("变价商家", ("2026-02",), -990, currency="USD")
        self.add_series("变价商家", ("2026-03",), -991, currency="CNY")
        self.add_series("Cloud", ("2026-01", "2026-02"))
        self.add_series("cloud", ("2026-03",))

        candidates = recurring_charges(self.ledger)

        self.assertEqual(
            [(item["merchant"], item["currency"], item["amount_cents"])
             for item in candidates],
            [
                ("云空间", "CNY", 990),
                ("云空间", "CNY", 991),
                ("云空间", "USD", 990),
                ("视频会员", "CNY", 990),
            ],
        )

    def test_excludes_non_expenses_and_nonnegative_amounts(self):
        self.add_series("工资", amount_cents=990, kind="income")
        self.add_series("到账退款", amount_cents=990, kind="refund")
        self.add_series("待退款", amount_cents=990, kind="refund_pending")
        self.add_series("零金额", amount_cents=0)
        for kind in ("transfer", "reversal", "void", "cancelled"):
            transactions = self.add_series(kind)
            with self.ledger._connection() as db:
                db.executemany(
                    "UPDATE transactions SET kind = ? WHERE id = ?",
                    [(kind, item["id"]) for item in transactions],
                )
        positive_expenses = self.add_series("错误正数支出")
        with self.ledger._connection() as db:
            db.executemany(
                "UPDATE transactions SET amount_cents = 990 WHERE id = ?",
                [(item["id"],) for item in positive_expenses],
            )

        self.assertEqual(recurring_charges(self.ledger), [])

    def test_excludes_original_expenses_with_full_partial_or_pending_refunds(self):
        for merchant, refund_cents, pending in (
            ("全额退款", 990, False),
            ("部分退款", 100, False),
            ("申请退款", 100, True),
        ):
            transactions = self.add_series(merchant)
            self.ledger.register_refund(
                transactions[1]["id"], refund_cents,
                date="2026-04-01", pending=pending,
            )

        self.assertEqual(recurring_charges(self.ledger), [])

    def test_uses_transaction_metadata_and_keeps_legitimate_merchant_names(self):
        self.add_series("退款保障服务", note="取消自动续费提醒")
        self.add_series("TransferWise")
        self.add_series("TransferWise", amount_cents=990, kind="refund")

        candidates = recurring_charges(self.ledger)

        self.assertEqual(
            [item["merchant"] for item in candidates], ["TransferWise", "退款保障服务"]
        )

    def test_report_uses_all_history_and_actual_selected_month_spending_per_currency(self):
        self.add_series("云空间", currency="CNY")
        self.add_series("国际服务", amount_cents=-500, currency="USD")
        self.add_series("历史会员", ("2025-01", "2025-02", "2025-03"))
        self.ledger.add_transaction("2026-02-20", "云空间", -990, "服务")

        report = recurring_charges_report(self.ledger, "2026-02")

        self.assertEqual(report["month"], "2026-02")
        self.assertEqual(report["min_months"], 3)
        self.assertEqual(len(report["candidates"]), 3)
        self.assertEqual(
            report["monthly_totals_by_currency_cents"], {"CNY": 1980, "USD": 500}
        )
        self.assertIsInstance(report["scope"], str)
        self.assertIn("部分退款", report["scope"])
        empty_month = recurring_charges_report(self.ledger, "2027-01")
        self.assertEqual(empty_month["candidates"], report["candidates"])
        self.assertEqual(empty_month["monthly_totals_by_currency_cents"], {})

    def test_defaults_report_month_to_today_and_validates_month(self):
        with patch("pocket_ledger.recurring_charges.service.date") as calendar:
            calendar.today.return_value = date(2026, 12, 21)
            self.assertEqual(recurring_charges_report(self.ledger)["month"], "2026-12")
        for invalid in ("2026-1", "2026-13", "26-01", "2026-01-01", "", 202601, True):
            with self.subTest(month=invalid):
                with self.assertRaisesRegex(ValueError, "月份格式"):
                    recurring_charges_report(self.ledger, invalid)

    def test_analysis_is_read_only_and_returns_stable_results(self):
        self.add_series()
        transactions_before = self.ledger.transactions()
        database_before = self.path.read_bytes()

        first = recurring_charges_report(self.ledger, "2026-02")
        second = recurring_charges_report(self.ledger, "2026-02")

        self.assertEqual(first, second)
        self.assertEqual(self.ledger.transactions(), transactions_before)
        self.assertEqual(self.path.read_bytes(), database_before)


if __name__ == "__main__":
    unittest.main()
