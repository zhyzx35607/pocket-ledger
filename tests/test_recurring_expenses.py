"""Tests for monthly fixed-expense definitions and generated ledger entries."""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from pocket_ledger import database
from pocket_ledger.recurring_bills import Ledger
from pocket_ledger.recurring_expenses import RecurringExpenseStore
from pocket_ledger.store import Ledger as TransactionLedger
from pocket_ledger.transaction_splits import service as split_service


class RecurringExpenseStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "ledger.sqlite3"
        self.store = RecurringExpenseStore(self.path)
        self.ledger = Ledger(self.path)

    def tearDown(self):
        self.store.close()
        self.ledger.close()
        self.temp.cleanup()

    def snapshot(self, path=None):
        with sqlite3.connect(path or self.path) as connection:
            return {
                table: connection.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
                for table in (
                    "transactions", "bills", "bill_payments", "bill_skips",
                    "splits", "refund_links", "refund_allocations", "budgets",
                )
            }

    def test_preview_clamps_month_end_and_only_includes_started_expenses(self):
        self.store.create_expense("房租", 125_000, "住房", "2024-01-31")
        self.store.create_expense("网络", 5_000, "通信", "2024-03-01")

        january = self.store.preview_month("2024-01")
        february = self.store.preview_month("2024-02")
        march = self.store.preview_month("2024-03")

        self.assertEqual([item["date"] for item in january["occurrences"]], ["2024-01-31"])
        self.assertEqual([item["date"] for item in february["occurrences"]], ["2024-02-29"])
        self.assertEqual(
            [(item["name"], item["date"]) for item in march["occurrences"]],
            [("网络", "2024-03-01"), ("房租", "2024-03-31")],
        )
        self.assertEqual(march["projected_total_cents"], 130_000)

    def test_preview_is_read_only_and_confirm_is_idempotent(self):
        self.store.create_expense("房租", 125_000, "住房", "2024-01-31")

        before = self.snapshot()
        preview = self.store.preview_month("2024-02")
        self.assertEqual(preview["generation_total_cents"], 125_000)
        self.assertEqual(self.ledger.list_transactions(), [])
        self.assertEqual(self.snapshot(), before)

        confirmed = self.store.confirm_month("2024-02")
        transaction_id = confirmed["occurrences"][0]["transaction_id"]
        transaction = self.ledger.get_transaction(transaction_id)
        self.assertEqual(transaction["date"], "2024-02-29")
        self.assertEqual(transaction["description"], "房租")
        self.assertEqual(transaction["amount_cents"], -125_000)
        self.assertEqual(transaction["category"], "住房")
        self.assertEqual(transaction["kind"], "expense")
        self.assertEqual(confirmed["generated_count"], 1)

        repeated = self.store.confirm_month("2024-02")
        self.assertEqual(repeated["generated_count"], 0)
        self.assertEqual(repeated["duplicate_count"], 1)
        self.assertEqual(repeated["occurrences"][0]["transaction_id"], transaction_id)
        self.assertEqual(len(self.ledger.list_transactions()), 1)

    def test_manually_linked_expense_is_skipped_and_not_removed_by_undo(self):
        expense = self.store.create_expense("房租", 125_000, "住房", "2024-01-31")
        manual = self.ledger.add_transaction("2024-02-29", "房租", -125_000, "住房")
        payment = self.ledger.link_payment(expense["id"], manual["id"], "2024-02-29")
        before = self.snapshot()

        self.assertEqual(payment["generated"], 0)

        preview = self.store.preview_month("2024-02")
        self.assertTrue(preview["occurrences"][0]["duplicate"])
        self.assertEqual(preview["occurrences"][0]["transaction_id"], manual["id"])

        confirmed = self.store.confirm_month("2024-02")
        self.assertEqual(confirmed["generated_count"], 0)
        undone = self.store.undo_month("2024-02")
        self.assertEqual(undone["removed_count"], 0)
        self.assertEqual(self.ledger.get_transaction(manual["id"]), manual)
        self.assertEqual(self.snapshot(), before)

    def test_identical_definitions_and_matching_unlinked_expense_are_distinct(self):
        first = self.store.create_expense("房租", 125_000, "住房", "2024-01-31")
        second = self.store.create_expense("房租", 125_000, "住房", "2024-01-31")
        manual = self.ledger.add_transaction("2024-02-29", "房租", -125_000, "住房")

        preview = self.store.preview_month("2024-02")
        self.assertEqual(preview["duplicate_count"], 0)
        self.assertEqual(preview["generation_total_cents"], 250_000)

        confirmed = self.store.confirm_month("2024-02")
        self.assertEqual(confirmed["generated_count"], 2)
        self.assertEqual(
            {item["definition_id"] for item in confirmed["occurrences"]},
            {first["id"], second["id"]},
        )
        generated_ids = {item["transaction_id"] for item in confirmed["occurrences"]}
        self.assertEqual(len(generated_ids), 2)
        self.assertNotIn(manual["id"], generated_ids)
        self.assertEqual(len(self.ledger.list_transactions()), 3)

        repeated = self.store.confirm_month("2024-02")
        self.assertEqual(repeated["generated_count"], 0)
        self.assertEqual(repeated["duplicate_count"], 2)
        self.assertEqual(len(self.ledger.list_payments()), 2)

    def test_bill_period_idempotence_and_undo_are_isolated_by_month(self):
        expense = self.store.create_expense("房租", 125_000, "住房", "2024-01-31")
        february = self.store.confirm_month("2024-02")
        march = self.store.confirm_month("2024-03")
        february_id = february["occurrences"][0]["transaction_id"]
        march_id = march["occurrences"][0]["transaction_id"]

        self.assertNotEqual(february_id, march_id)
        self.assertEqual(self.store.confirm_month("2024-02")["generated_count"], 0)
        self.assertEqual(self.store.confirm_month("2024-03")["generated_count"], 0)
        self.assertEqual(
            {(item["bill_id"], item["occurrence_date"]) for item in self.ledger.list_payments()},
            {(expense["id"], "2024-02-29"), (expense["id"], "2024-03-31")},
        )

        undone = self.store.undo_month("2024-02")
        self.assertEqual(undone["transaction_ids"], [february_id])
        self.assertIsNotNone(self.ledger.get_transaction(march_id))
        self.assertEqual(self.store.preview_month("2024-02")["duplicate_count"], 0)
        self.assertEqual(self.store.preview_month("2024-03")["duplicate_count"], 1)
        self.assertEqual(self.store.confirm_month("2024-02")["generated_count"], 1)
        self.assertEqual(len(self.ledger.list_transactions()), 2)

    def test_only_monthly_expenses_are_listed_generated_and_undone(self):
        expense = self.store.create_expense("房租", 125_000, "住房", "2024-02-01")
        income = self.ledger.create_bill(
            "工资", 500_000, "monthly", "2024-02-01", kind="income", category="工资",
        )
        weekly = self.ledger.create_bill("周票", 5_000, "weekly", "2024-02-01")

        self.assertEqual([item["id"] for item in self.store.list_expenses()], [expense["id"]])
        preview = self.store.preview_month("2024-02")
        self.assertEqual([item["bill_id"] for item in preview["occurrences"]], [expense["id"]])
        confirmed = self.store.confirm_month("2024-02")
        self.assertEqual(confirmed["generated_count"], 1)
        self.assertEqual(len(self.ledger.list_transactions()), 1)

        others = self.ledger.backfill_month("2024-02")["created"]
        self.assertEqual({item["bill_id"] for item in others}, {income["id"], weekly["id"]})
        self.assertEqual(len(others), 6)
        other_payments = [
            item for item in self.ledger.list_payments() if item["bill_id"] != expense["id"]
        ]
        other_transactions = {
            item["transaction_id"]: self.ledger.get_transaction(item["transaction_id"])
            for item in others
        }

        undone = self.store.undo_month("2024-02")
        self.assertEqual(undone["removed_count"], 1)
        self.assertEqual(self.ledger.list_payments(), other_payments)
        self.assertEqual(
            {item["id"]: item for item in self.ledger.list_transactions()}, other_transactions,
        )

    def test_undo_removes_only_generated_entries_and_allows_regeneration(self):
        self.store.create_expense("房租", 125_000, "住房", "2024-01-31")
        unrelated = self.ledger.add_transaction("2024-02-10", "午餐", -2_500, "餐饮")

        generated = self.store.confirm_month("2024-02")
        generated_id = generated["occurrences"][0]["transaction_id"]
        undone = self.store.undo_month("2024-02")

        self.assertEqual(undone["removed_count"], 1)
        self.assertEqual(undone["transaction_ids"], [generated_id])
        self.assertIsNone(self.ledger.get_transaction(generated_id))
        self.assertIsNotNone(self.ledger.get_transaction(unrelated["id"]))
        self.assertFalse(self.store.preview_month("2024-02")["occurrences"][0]["duplicate"])

        regenerated = self.store.confirm_month("2024-02")
        self.assertEqual(regenerated["generated_count"], 1)
        self.assertIsNotNone(
            self.ledger.get_transaction(regenerated["occurrences"][0]["transaction_id"])
        )
        self.assertEqual(len(self.ledger.list_transactions()), 2)
        self.assertTrue(all(item["generated"] == 1 for item in self.ledger.list_payments()))

    def test_legacy_payment_migration_defaults_to_not_generated(self):
        legacy_path = Path(self.temp.name) / "legacy.sqlite3"
        TransactionLedger(legacy_path)
        with sqlite3.connect(legacy_path) as connection:
            connection.executescript(
                """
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
                INSERT INTO transactions(id, date, description, amount_cents, category, source_hash)
                VALUES (1, '2024-02-29', '旧账单', -1000, '固定支出', 'legacy-payment');
                INSERT INTO bills(id, name, amount_cents, cadence, next_due_date, anchor_day)
                VALUES (1, '旧账单', 1000, 'monthly', '2024-03-31', 31);
                INSERT INTO bill_payments(bill_id, transaction_id, occurrence_date)
                VALUES (1, 1, '2024-02-29');
                """
            )

        migrated = RecurringExpenseStore(legacy_path)
        try:
            payment = migrated.ledger.list_payments()[0]
            self.assertEqual(payment["generated"], 0)
            before = self.snapshot(legacy_path)
            self.assertEqual(migrated.confirm_month("2024-02")["generated_count"], 0)
            self.assertEqual(migrated.undo_month("2024-02")["removed_count"], 0)
            self.assertEqual(self.snapshot(legacy_path), before)
        finally:
            migrated.close()

    def assert_undo_preserves_linked_data(self, dependency):
        self.store.create_expense("无关联账单", 5_000, "通信", "2024-02-01")
        self.store.create_expense("有关联账单", 10_000, "购物", "2024-02-02")
        confirmed = self.store.confirm_month("2024-02")
        linked_id = confirmed["occurrences"][1]["transaction_id"]
        transactions = TransactionLedger(self.path)
        if dependency == "splits":
            connection = database.connect(self.path)
            try:
                split_service.set_splits(connection, linked_id, [
                    {"category": "食品", "amount_cents": 6_000},
                    {"category": "日用品", "amount_cents": 4_000},
                ])
            finally:
                connection.close()
        else:
            transactions.register_refund(linked_id, 2_500, date="2024-02-05")

        before = self.snapshot()
        before_stats = transactions.summary("2024-02")
        self.assertTrue(before[dependency])
        if dependency == "refund_links":
            self.assertTrue(before["refund_allocations"])

        with self.assertRaisesRegex(ValueError, "关联数据"):
            self.store.undo_month("2024-02")

        self.assertEqual(self.snapshot(), before)
        self.assertEqual(transactions.summary("2024-02"), before_stats)
        self.assertEqual(self.store.preview_month("2024-02")["duplicate_count"], 2)

    def test_undo_with_split_dependency_is_atomic_and_preserves_statistics(self):
        self.assert_undo_preserves_linked_data("splits")

    def test_undo_with_refund_dependency_is_atomic_and_preserves_statistics(self):
        self.assert_undo_preserves_linked_data("refund_links")

    def test_rejects_invalid_expense_inputs(self):
        for amount in (0, -1, True, 1.5, "100"):
            with self.subTest(amount=amount), self.assertRaises(ValueError):
                self.store.create_expense("房租", amount, "住房", "2024-01-01")

        for start_date in ("2024-2-01", "2024-02-30", "not-a-date"):
            with self.subTest(start_date=start_date), self.assertRaises(ValueError):
                self.store.create_expense("房租", 125_000, "住房", start_date)

        for month in ("2024-2", "2024-13", "not-a-month"):
            with self.subTest(month=month), self.assertRaises(ValueError):
                self.store.preview_month(month)


if __name__ == "__main__":
    unittest.main()
