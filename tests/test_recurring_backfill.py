"""Regression tests for backfilling after a recurring bill's anchor changes."""

import sqlite3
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

    def test_legacy_schema_migrates_first_due_date_from_history_or_next_due(self):
        legacy_path = Path(self.temp.name) / "legacy.sqlite3"
        with sqlite3.connect(legacy_path) as db:
            db.executescript(
                """
                CREATE TABLE transactions (
                    id INTEGER PRIMARY KEY,
                    date TEXT NOT NULL,
                    description TEXT NOT NULL,
                    amount_cents INTEGER NOT NULL,
                    category TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    source_hash TEXT NOT NULL UNIQUE
                );
                CREATE TABLE bills (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    amount_cents INTEGER NOT NULL,
                    cadence TEXT NOT NULL,
                    next_due_date TEXT NOT NULL,
                    anchor_day INTEGER NOT NULL,
                    source_transaction_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
                    paused INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE bill_payments (
                    id INTEGER PRIMARY KEY,
                    bill_id INTEGER NOT NULL REFERENCES bills(id) ON DELETE CASCADE,
                    transaction_id INTEGER NOT NULL UNIQUE REFERENCES transactions(id) ON DELETE CASCADE,
                    occurrence_date TEXT NOT NULL,
                    linked_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(bill_id, occurrence_date)
                );
                CREATE TABLE bill_skips (
                    id INTEGER PRIMARY KEY,
                    bill_id INTEGER NOT NULL REFERENCES bills(id) ON DELETE CASCADE,
                    occurrence_date TEXT NOT NULL,
                    skipped_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(bill_id, occurrence_date)
                );
                INSERT INTO transactions(id, date, description, amount_cents, category, source_hash)
                VALUES (1, '2025-01-20', '旧账单', -1000, '固定支出', 'legacy-transaction');
                INSERT INTO bills(id, name, amount_cents, cadence, next_due_date, anchor_day)
                VALUES
                    (1, '有付款记录', 1000, 'monthly', '2025-05-20', 20),
                    (2, '有跳过记录', 1000, 'weekly', '2025-06-02', 2),
                    (3, '无历史记录', 1000, 'yearly', '2025-12-01', 1);
                INSERT INTO bill_payments(bill_id, transaction_id, occurrence_date)
                VALUES (1, 1, '2025-01-20');
                INSERT INTO bill_skips(bill_id, occurrence_date)
                VALUES (2, '2025-03-03');
                """
            )

        migrated = Ledger(legacy_path)
        try:
            bills_by_id = {bill["id"]: bill for bill in migrated.list_bills()}
        finally:
            migrated.close()

        self.assertEqual(bills_by_id[1]["first_due_date"], "2025-01-20")
        self.assertEqual(bills_by_id[2]["first_due_date"], "2025-03-03")
        self.assertEqual(bills_by_id[3]["first_due_date"], "2025-12-01")


if __name__ == "__main__":
    unittest.main()
