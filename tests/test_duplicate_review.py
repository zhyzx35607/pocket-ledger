"""Exact duplicate candidate grouping for ledger expenses."""

import tempfile
import unittest
from pathlib import Path

from pocket_ledger.duplicate_review import find_duplicate_candidates
from pocket_ledger.store import Ledger
from pocket_ledger.web import _render_duplicate_review_report


class DuplicateReviewTest(unittest.TestCase):
    def test_report_renders_service_schema_and_escapes_user_content(self):
        candidate = {
            "date": "2026-01-02",
            "description": "<Blue & Cafe>",
            "currency": "USD",
            "amount_cents": 1250,
            "transactions": [
                {
                    "id": 3,
                    "date": "2026-01-02",
                    "description": "",
                    "currency": "USD",
                    "amount_cents": -1250,
                    "source_name": "bank & card.csv",
                    "note": "<check>",
                }
            ],
        }

        report = _render_duplicate_review_report([candidate])

        self.assertIn("2026-01-02 · &lt;Blue &amp; Cafe&gt;", report)
        self.assertIn("USD 12.50", report)
        self.assertIn('href="/transactions/3"', report)
        self.assertIn("bank &amp; card.csv", report)
        self.assertIn("&lt;check&gt;", report)
        self.assertNotIn("<Blue & Cafe>", report)

    def test_report_shows_empty_state(self):
        report = _render_duplicate_review_report([])

        self.assertIn('id="duplicate-review-empty"', report)
        self.assertIn("待核对候选（0 组）", report)

    def test_groups_only_exact_normalized_expense_matches(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = Ledger(Path(directory) / "ledger.db")
            first = ledger.add_transaction(
                "2026/01/02", "  Blue Cafe  ", -1250, "餐饮", note="午餐", currency="usd"
            )
            second = ledger.add_transaction(
                "2026-01-02", "Blue Cafe", 1250, "餐饮", kind="expense", note="外带", currency="USD"
            )
            ledger.add_transaction("2026-01-03", "Blue Cafe", -1250, "餐饮", currency="USD")
            ledger.add_transaction("2026-01-02", "Blue Cafe West", -1250, "餐饮", currency="USD")
            ledger.add_transaction("2026-01-02", "Blue Cafe", -1251, "餐饮", currency="USD")
            ledger.add_transaction("2026-01-02", "Blue Cafe", -1250, "餐饮", currency="EUR")
            ledger.add_transaction("2026-01-02", "blue cafe", -1250, "餐饮", currency="USD")
            ledger.add_transaction("2026-01-02", "Blue Cafe", 1250, "收入", kind="income", currency="USD")
            ledger.add_transaction("2026-01-02", "Blue Cafe", 1250, "退款", kind="refund", currency="USD")
            ledger.add_transaction("2026-01-02", "Blue Cafe", 0, "支出", kind="expense", currency="USD")

            with ledger._connection() as db:
                db.execute("INSERT INTO accounts (id, name) VALUES (?, ?)", (7, "测试账户"))
                db.execute(
                    "UPDATE transactions SET source_name = ?, account_id = ? WHERE id = ?",
                    ("card-statement.csv", 7, first["id"]),
                )
                db.execute(
                    "UPDATE transactions SET source_name = ? WHERE id = ?",
                    ("bank-export.csv", second["id"]),
                )

            candidates = find_duplicate_candidates(ledger)

            self.assertEqual(len(candidates), 1)
            candidate = candidates[0]
            self.assertEqual(
                (candidate["date"], candidate["description"], candidate["currency"], candidate["amount_cents"]),
                ("2026-01-02", "Blue Cafe", "USD", 1250),
            )
            self.assertEqual(
                [
                    {
                        "id": transaction["id"],
                        "date": transaction["date"],
                        "description": transaction["description"],
                        "currency": transaction["currency"],
                        "amount_cents": transaction["amount_cents"],
                        "category": transaction["category"],
                        "source_name": transaction["source_name"],
                        "note": transaction["note"],
                        "account_id": transaction["account_id"],
                    }
                    for transaction in candidate["transactions"]
                ],
                [
                    {
                        "id": first["id"],
                        "date": "2026-01-02",
                        "description": "Blue Cafe",
                        "currency": "USD",
                        "amount_cents": -1250,
                        "category": "餐饮",
                        "source_name": "card-statement.csv",
                        "note": "午餐",
                        "account_id": 7,
                    },
                    {
                        "id": second["id"],
                        "date": "2026-01-02",
                        "description": "Blue Cafe",
                        "currency": "USD",
                        "amount_cents": -1250,
                        "category": "餐饮",
                        "source_name": "bank-export.csv",
                        "note": "外带",
                        "account_id": None,
                    },
                ],
            )

    def test_single_expense_is_not_a_candidate_and_service_is_read_only(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = Ledger(Path(directory) / "ledger.db")
            ledger.add_transaction("2026-02-01", "Single Shop", -500, "购物")
            with ledger._connection() as db:
                before = [tuple(row) for row in db.execute(
                    "SELECT id, date, description, amount_cents, source_name, note, account_id "
                    "FROM transactions ORDER BY id"
                )]

            self.assertEqual(find_duplicate_candidates(ledger), [])

            with ledger._connection() as db:
                after = [tuple(row) for row in db.execute(
                    "SELECT id, date, description, amount_cents, source_name, note, account_id "
                    "FROM transactions ORDER BY id"
                )]
            self.assertEqual(after, before)


if __name__ == "__main__":
    unittest.main()
