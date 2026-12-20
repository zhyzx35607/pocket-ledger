import sqlite3
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from pocket_ledger.store import Ledger
from pocket_ledger.transaction_splits import service as split_service


class UncategorizedBatchAssignmentTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ledger = Ledger(Path(self.temp.name) / "ledger.sqlite3")
        self.ledger.add_transaction("2026-12-01", "分类样本", -100, "日用")

    def database_dump(self, ledger=None):
        ledger = ledger or self.ledger
        with closing(sqlite3.connect(ledger.db_path)) as database:
            return tuple(database.iterdump())

    def raw_transactions(self):
        with closing(sqlite3.connect(self.ledger.db_path)) as database:
            database.row_factory = sqlite3.Row
            return {
                row["id"]: dict(row)
                for row in database.execute("SELECT * FROM transactions ORDER BY id")
            }

    def test_preview_is_read_only_and_filters_description_and_inclusive_dates(self):
        first = self.ledger.add_transaction("2026-12-03", "青禾超市 一", -100, "未分类")
        last = self.ledger.add_transaction("2026-12-05", "青禾超市 二", -200, "未分类")
        self.ledger.add_transaction("2026-12-02", "青禾超市 之前", -300, "未分类")
        self.ledger.add_transaction("2026-12-06", "青禾超市 之后", -400, "未分类")
        self.ledger.add_transaction("2026-12-04", "青禾超市 已分类", -500, "日用")
        self.ledger.add_transaction(
            "2026-12-04", "其他商店", -600, "未分类", note="青禾超市"
        )
        before = self.database_dump()

        preview = self.ledger.preview_uncategorized_category(
            "  青禾超市  ", date(2026, 12, 3), "2026-12-05"
        )

        self.assertEqual(preview["keyword"], "青禾超市")
        self.assertEqual(preview["from_date"], "2026-12-03")
        self.assertEqual(preview["to_date"], "2026-12-05")
        self.assertEqual(preview["count"], 2)
        self.assertEqual(
            [row["id"] for row in preview["transactions"]], [last["id"], first["id"]]
        )
        self.assertEqual(
            preview,
            self.ledger.preview_uncategorized_category(
                "青禾超市", "2026-12-03", date(2026, 12, 5)
            ),
        )
        self.assertEqual(self.database_dump(), before)

    def test_keyword_is_a_literal_casefolded_substring(self):
        match = self.ledger.add_transaction("2026-12-03", "CAFÉ 100%_店", -100, "未分类")
        self.ledger.add_transaction("2026-12-03", "Café 100xx店", -200, "未分类")

        preview = self.ledger.preview_uncategorized_category("café 100%_")

        self.assertEqual(preview["count"], 1)
        self.assertEqual(preview["transactions"][0]["id"], match["id"])

    def test_preview_totals_use_integer_cents_and_separate_currencies(self):
        for currency, amount in (
            ("CNY", -10), ("CNY", -20), ("USD", -125), ("USD", 50), ("EUR", -40)
        ):
            self.ledger.add_transaction(
                "2026-12-03", "青禾超市", amount, "未分类", currency=currency
            )

        preview = self.ledger.preview_uncategorized_category("青禾超市")

        self.assertEqual(preview["count"], 5)
        self.assertEqual(preview["totals_by_currency_cents"], {"CNY": -30, "EUR": -40, "USD": -75})
        self.assertEqual(preview["totals_by_currency"], {"CNY": -0.3, "EUR": -0.4, "USD": -0.75})
        self.assertEqual(
            preview["totals_by_currency_text"], {"CNY": "-0.30", "EUR": "-0.40", "USD": "-0.75"}
        )

    def test_preview_money_text_preserves_cents_beyond_javascript_number_precision(self):
        amount_cents = -9_007_199_254_740_001
        self.ledger.add_transaction("2026-12-03", "青禾超市 大额", amount_cents, "未分类")

        preview = self.ledger.preview_uncategorized_category("青禾超市")

        self.assertEqual(preview["transactions"][0]["amount_cents"], amount_cents)
        self.assertEqual(preview["transactions"][0]["amount_text"], "-90071992547400.01")
        self.assertEqual(preview["totals_by_currency_cents"], {"CNY": amount_cents})
        self.assertEqual(preview["totals_by_currency_text"], {"CNY": "-90071992547400.01"})

    def test_confirmation_only_changes_categories_of_previewed_transactions(self):
        with closing(sqlite3.connect(self.ledger.db_path)) as database, database:
            account_id = database.execute("INSERT INTO accounts(name) VALUES ('现金')").lastrowid
        first = self.ledger.add_transaction(
            "2026-12-03", "青禾超市 一", -100, "未分类", account_id=account_id,
            note="保留备注", currency="CNY",
        )
        second = self.ledger.add_transaction(
            "2026-12-04", "青禾超市 二", -250, "未分类", currency="USD"
        )
        self.ledger.add_transaction("2026-12-04", "青禾超市 已分类", -300, "日用")
        self.ledger.add_transaction("2026-12-04", "其他商店", -400, "未分类")
        self.ledger.add_transaction("2026-11-30", "青禾超市 之前", -500, "未分类")
        with closing(sqlite3.connect(self.ledger.db_path)) as database, database:
            database.execute(
                "UPDATE transactions SET source_name = 'bank.csv' WHERE id = ?", (first["id"],)
            )
        before = self.raw_transactions()
        preview = self.ledger.preview_uncategorized_category("青禾超市", "2026-12-01")

        count = self.ledger.confirm_uncategorized_category(
            "青禾超市", " 日用 ", preview["token"], "2026-12-01"
        )

        self.assertEqual(count, 2)
        for transaction_id in (first["id"], second["id"]):
            before[transaction_id]["category"] = "日用"
        self.assertEqual(self.raw_transactions(), before)

    def test_unrelated_changes_do_not_expire_preview_or_get_updated(self):
        match = self.ledger.add_transaction("2026-12-03", "青禾超市", -100, "未分类")
        preview = self.ledger.preview_uncategorized_category("青禾超市", "2026-12-01")
        self.ledger.add_transaction("2026-11-30", "青禾超市", -200, "未分类")
        self.ledger.add_transaction("2026-12-04", "其他商店", -300, "未分类")
        self.ledger.add_transaction("2026-12-04", "青禾超市", -400, "日用")
        with closing(sqlite3.connect(self.ledger.db_path)) as database, database:
            database.execute("UPDATE transactions SET note = '其他修改' WHERE id = 1")
        before = self.raw_transactions()

        self.assertEqual(self.ledger.confirm_uncategorized_category(
            "青禾超市", "日用", preview["token"], "2026-12-01"
        ), 1)

        before[match["id"]]["category"] = "日用"
        self.assertEqual(self.raw_transactions(), before)

    def test_zero_matches_preview_and_confirmation_leave_database_unchanged(self):
        before = self.database_dump()

        preview = self.ledger.preview_uncategorized_category("不存在的商店")
        count = self.ledger.confirm_uncategorized_category(
            "不存在的商店", "日用", preview["token"]
        )

        self.assertEqual(preview["count"], 0)
        self.assertEqual(preview["transactions"], [])
        self.assertEqual(preview["totals_by_currency"], {})
        self.assertEqual(preview["totals_by_currency_cents"], {})
        self.assertEqual(count, 0)
        self.assertEqual(self.database_dump(), before)

    def test_matching_changes_expire_preview_without_partial_updates(self):
        mutations = (
            ("date", "2026-12-04"),
            ("description", "青禾超市 更新"),
            ("amount_cents", -101),
            ("category", "日用"),
            ("currency", "USD"),
            ("note", "修改备注"),
            ("source_hash", "replacement-source-hash"),
            ("source_name", "replacement.csv"),
            ("account_id", 1),
            ("kind", "refund_pending"),
            ("insert", None),
            ("delete", None),
        )
        for column, value in mutations:
            with self.subTest(mutation=column):
                ledger = Ledger(Path(self.temp.name) / f"{column}.sqlite3")
                ledger.add_transaction("2026-12-01", "分类样本", -100, "日用")
                match = ledger.add_transaction("2026-12-03", "青禾超市 一", -100, "未分类")
                ledger.add_transaction("2026-12-03", "青禾超市 二", -200, "未分类")
                preview = ledger.preview_uncategorized_category("青禾超市")
                if column == "insert":
                    ledger.add_transaction("2026-12-03", "青禾超市 新增", -300, "未分类")
                else:
                    with closing(sqlite3.connect(ledger.db_path)) as database, database:
                        if column == "delete":
                            database.execute("DELETE FROM transactions WHERE id = ?", (match["id"],))
                        else:
                            if column == "account_id":
                                database.execute("INSERT INTO accounts(id, name) VALUES (1, '现金')")
                            database.execute(
                                f"UPDATE transactions SET {column} = ? WHERE id = ?",
                                (value, match["id"]),
                            )
                before = self.database_dump(ledger)

                with self.assertRaisesRegex(ValueError, "预览已失效"):
                    ledger.confirm_uncategorized_category("青禾超市", "日用", preview["token"])

                self.assertEqual(self.database_dump(ledger), before)
                refreshed = ledger.preview_uncategorized_category("青禾超市")
                self.assertEqual(ledger.confirm_uncategorized_category(
                    "青禾超市", "日用", refreshed["token"]
                ), refreshed["count"])

    def test_changed_filters_and_missing_or_wrong_tokens_are_rejected(self):
        self.ledger.add_transaction("2026-12-03", "青禾超市", -100, "未分类")
        preview = self.ledger.preview_uncategorized_category("青禾超市")
        before = self.database_dump()
        cases = (
            ("青禾", preview["token"], None, None),
            ("青禾超市", preview["token"], "2026-12-01", None),
            ("青禾超市", preview["token"], None, "2026-12-31"),
            ("青禾超市", None, None, None),
            ("青禾超市", "", None, None),
            ("青禾超市", "wrong-token", None, None),
        )
        for keyword, token, from_date, to_date in cases:
            with self.subTest(keyword=keyword, token=token, from_date=from_date, to_date=to_date):
                with self.assertRaisesRegex(ValueError, "预览已失效"):
                    self.ledger.confirm_uncategorized_category(
                        keyword, "日用", token, from_date, to_date
                    )
                self.assertEqual(self.database_dump(), before)

    def test_invalid_filters_and_target_categories_do_not_write(self):
        self.ledger.add_transaction("2026-12-03", "青禾超市", -100, "未分类")
        preview = self.ledger.preview_uncategorized_category("青禾超市")
        before = self.database_dump()
        for keyword, from_date, to_date in (
            ("", None, None), ("  ", None, None), (None, None, None),
            ("青禾超市", "not-a-date", None),
            ("青禾超市", None, "2026-02-30"),
            ("青禾超市", "2026-12-05", "2026-12-03"),
        ):
            with self.subTest(keyword=keyword, from_date=from_date, to_date=to_date):
                with self.assertRaises(ValueError):
                    self.ledger.preview_uncategorized_category(keyword, from_date, to_date)
                with self.assertRaises(ValueError):
                    self.ledger.confirm_uncategorized_category(
                        keyword, "日用", preview["token"], from_date, to_date
                    )
        for category in ("", "  ", "未分类", " 未分类 ", "从未使用的新分类", None, 123):
            with self.subTest(category=category):
                with self.assertRaises(ValueError):
                    self.ledger.confirm_uncategorized_category("青禾超市", category, preview["token"])
        self.assertEqual(self.database_dump(), before)

    def test_target_category_can_exist_only_in_splits_budgets_or_rules(self):
        self.ledger.add_transaction(
            "2026-12-01", "拆分样本", -100, "日用",
            splits=[
                {"category": "拆分专用", "amount_cents": 50},
                {"category": "日用", "amount_cents": 50},
            ],
        )
        self.ledger.set_budget("2026-12", "预算专用", 100)
        self.ledger.add_rule("永不匹配的规则样本", "规则专用")

        for category in ("拆分专用", "预算专用", "规则专用"):
            with self.subTest(category=category):
                self.ledger.add_transaction("2026-12-03", category + " 青禾超市", -100, "未分类")
                self.assertFalse(any(
                    row["category"] == category for row in self.ledger.transactions()
                ))
                preview = self.ledger.preview_uncategorized_category(category)

                self.assertEqual(self.ledger.confirm_uncategorized_category(
                    category, category, preview["token"]
                ), 1)

    def test_split_transactions_are_neither_previewed_nor_updated(self):
        for split_category in ("日用", "未分类"):
            self.ledger.add_transaction(
                "2026-12-03", "青禾超市 " + split_category, -100, "未分类",
                splits=[
                    {"category": split_category, "amount_cents": 50},
                    {"category": "餐饮", "amount_cents": 50},
                ],
            )
        before = self.database_dump()

        preview = self.ledger.preview_uncategorized_category("青禾超市")

        self.assertEqual(preview["count"], 0)
        self.assertEqual(self.ledger.confirm_uncategorized_category(
            "青禾超市", "日用", preview["token"]
        ), 0)
        self.assertEqual(self.database_dump(), before)

    def test_adding_splits_after_preview_expires_token(self):
        match = self.ledger.add_transaction("2026-12-03", "青禾超市", -100, "未分类")
        preview = self.ledger.preview_uncategorized_category("青禾超市")
        with closing(sqlite3.connect(self.ledger.db_path)) as database:
            database.row_factory = sqlite3.Row
            split_service.set_splits(database, match["id"], [
                {"category": "未分类", "amount_cents": 50},
                {"category": "餐饮", "amount_cents": 50},
            ])
        before = self.database_dump()

        with self.assertRaisesRegex(ValueError, "预览已失效"):
            self.ledger.confirm_uncategorized_category("青禾超市", "日用", preview["token"])

        self.assertEqual(self.database_dump(), before)
        self.assertEqual(self.ledger.preview_uncategorized_category("青禾超市")["count"], 0)

    def test_database_write_failure_rolls_back_all_category_updates(self):
        first = self.ledger.add_transaction("2026-12-03", "青禾超市 一", -100, "未分类")
        self.ledger.add_transaction("2026-12-03", "青禾超市 二", -200, "未分类")
        preview = self.ledger.preview_uncategorized_category("青禾超市")
        with closing(sqlite3.connect(self.ledger.db_path)) as database, database:
            database.execute(
                "CREATE TRIGGER stop_batch BEFORE UPDATE OF category ON transactions "
                f"WHEN OLD.id = {first['id']} BEGIN SELECT RAISE(ABORT, 'stop batch'); END"
            )
        before = self.database_dump()

        with self.assertRaisesRegex(sqlite3.IntegrityError, "stop batch"):
            self.ledger.confirm_uncategorized_category("青禾超市", "日用", preview["token"])

        self.assertEqual(self.database_dump(), before)

    def test_single_category_assignment_preserves_existing_validation(self):
        match = self.ledger.add_transaction("2026-12-03", "青禾超市", -100, "未分类")

        self.ledger.set_category(match["id"], " 日用 ")

        self.assertEqual(self.raw_transactions()[match["id"]]["category"], "日用")
        with self.assertRaisesRegex(ValueError, "找不到交易"):
            self.ledger.set_category(99999, "日用")
        with self.assertRaisesRegex(ValueError, "分类不能为空"):
            self.ledger.set_category(match["id"], "  ")


if __name__ == "__main__":
    unittest.main()
