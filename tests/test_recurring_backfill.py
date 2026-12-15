"""Regression tests for backfilling after a recurring bill's anchor changes."""

import tempfile
import unittest
from pathlib import Path

from pocket_ledger.recurring_bills import Ledger


class RecurringBackfillAnchorChangeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.ledger = Ledger(Path(self.temp.name) / "ledger.sqlite3")

    def tearDown(self):
        self.ledger.close()
        self.temp.cleanup()

    def test_monthly_and_yearly_history_uses_recorded_dates_after_anchor_change(self):
        paid_bills = {}
        skipped_bills = {}
        for cadence, initial_due, target_month, next_due in (
            ("monthly", "2025-01-15", "2025-02", "2025-03-20"),
            ("yearly", "2024-02-15", "2025-02", "2026-02-20"),
        ):
            with self.subTest(cadence=cadence):
                paid = self.ledger.create_bill(
                    f"{cadence} 已付", 1000, cadence, initial_due,
                    category="计划分类",
                )
                skipped = self.ledger.create_bill(
                    f"{cadence} 已跳过", 1200, cadence, initial_due,
                    category="另一分类",
                )

                self.ledger.generate_payment(paid["id"])
                self.ledger.skip_occurrence(skipped["id"])
                if cadence == "yearly":
                    paid_occurrence = "2025-02-15"
                    self.ledger.generate_payment(
                        paid["id"], amount_cents=825,
                        transaction_date="2025-02-17", category="实际分类",
                    )
                    self.ledger.skip_occurrence(skipped["id"])
                else:
                    paid_occurrence = "2025-02-15"
                    self.ledger.generate_payment(
                        paid["id"], amount_cents=825,
                        transaction_date="2025-02-16", category="实际分类",
                    )
                    self.ledger.skip_occurrence(skipped["id"])

                self.ledger.edit_bill(paid["id"], next_due=next_due)
                self.ledger.edit_bill(skipped["id"], next_due=next_due)
                paid_bills[(target_month, paid["id"])] = paid_occurrence
                skipped_bills[(target_month, skipped["id"])] = paid_occurrence

        for month in ("2025-02",):
            preview = self.ledger.preview_backfill(month)
            items_by_bill = {}
            for item in preview["occurrences"]:
                items_by_bill.setdefault(item["bill_id"], []).append(item)

            for (target_month, bill_id), original_due in paid_bills.items():
                if target_month != month:
                    continue
                items = items_by_bill[bill_id]
                self.assertEqual(len(items), 1)
                item = items[0]
                self.assertEqual((item["due_date"], item["status"]), (original_due, "paid"))
                self.assertEqual(item["transaction_date"], "2025-02-16" if item["cadence"] == "monthly" else "2025-02-17")
                self.assertEqual(item["transaction_amount_cents"], -825)
                self.assertEqual(item["transaction_category"], "实际分类")

            for (target_month, bill_id), original_due in skipped_bills.items():
                if target_month != month:
                    continue
                items = items_by_bill[bill_id]
                self.assertEqual(len(items), 1)
                self.assertEqual(
                    (items[0]["due_date"], items[0]["status"]),
                    (original_due, "skipped"),
                )

            self.assertEqual(preview["total_pending_cents"], 0)
            before = self.ledger.list_transactions()
            confirmed = self.ledger.backfill_month(month)
            self.assertEqual(confirmed["created"], [])
            self.assertEqual(self.ledger.list_transactions(), before)

    def test_new_monthly_occurrence_remains_backfillable_after_anchor_change(self):
        bill = self.ledger.create_bill(
            "每月服务费", 1000, "monthly", "2025-01-15", category="服务费",
        )
        self.ledger.generate_payment(bill["id"])
        self.ledger.edit_bill(bill["id"], next_due="2025-03-20")

        preview = self.ledger.preview_backfill("2025-03")

        self.assertEqual(
            [(item["due_date"], item["status"]) for item in preview["occurrences"]],
            [("2025-03-20", "missing")],
        )
        confirmed = self.ledger.backfill_month("2025-03")
        self.assertEqual([item["occurrence_date"] for item in confirmed["created"]], ["2025-03-20"])

    def test_weekly_backfill_keeps_multiple_occurrences_in_same_month(self):
        bill = self.ledger.create_bill(
            "每周服务费", 500, "weekly", "2025-01-06", category="服务费",
        )
        self.ledger.generate_payment(bill["id"])
        self.ledger.skip_occurrence(bill["id"])

        preview = self.ledger.preview_backfill("2025-01")

        self.assertEqual(
            [(item["due_date"], item["status"]) for item in preview["occurrences"]],
            [
                ("2025-01-06", "paid"),
                ("2025-01-13", "skipped"),
                ("2025-01-20", "missing"),
                ("2025-01-27", "missing"),
            ],
        )


if __name__ == "__main__":
    unittest.main()
