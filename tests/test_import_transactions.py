import sqlite3
import tempfile
import unittest
from pathlib import Path

from pocket_ledger.csv_import import (
    auto_mapping,
    commit_import,
    list_mappings,
    preview_csv,
    read_csv,
    save_mapping,
    undo_import,
)
from pocket_ledger.store import Ledger


def test_encoding_detection_keeps_utf8_and_reads_utf16(tmp_path: Path) -> None:
    samples = (
        ("utf8.csv", "日期,金额,摘要\n2026-12-01,1.00,咖啡\n".encode("utf-8"), "utf-8", "日期"),
        ("utf16.csv", "日期,金额,摘要\n2026-12-01,1.00,咖啡\n".encode("utf-16"), "utf-16", "日期"),
        ("ascii.csv", b"date,amount,description\n2026-12-01,1.00,cafe\n", "utf-8", "date"),
    )
    for filename, content, encoding, first_header in samples:
        source = tmp_path / filename
        source.write_bytes(content)
        parsed = read_csv(source)
        assert parsed["encoding"] == encoding
        assert parsed["headers"][0] == first_header
        assert len(parsed["rows"]) == 1


def test_bank_csv_preview_import_duplicate_and_undo(tmp_path: Path) -> None:
    db_path = tmp_path / "ledger.sqlite3"
    source = tmp_path / "bank.csv"
    original = (
        "交易日,对方,收支金额,我的分类\n"
        "2026/12/01,早餐店,12.30,餐饮\n"
        "2026/12/01,早餐店,12.30,餐饮\n"
        "2026/12/02,工资,-3200.00,收入\n"
        "错误日期,坏行,1.00,其他\n"
    ).encode("gb18030")
    source.write_bytes(original)

    parsed = read_csv(source)
    mapping = auto_mapping(parsed["headers"])
    assert parsed["encoding"] == "gb18030"
    preview = preview_csv(db_path, source, mapping, "expense_positive")
    assert preview["summary"] == {"total": 4, "ready": 2, "duplicates": 1, "errors": 1}
    assert preview["rows"][0]["amount_cents"] == -1230
    assert preview["rows"][2]["amount_cents"] == 320000
    assert preview["rows"][2]["kind"] == "income"

    save_mapping(db_path, "常用银行", mapping, "expense_positive")
    assert list_mappings(db_path)[0]["name"] == "常用银行"
    result = commit_import(db_path, preview)
    assert result["imported"] == 2
    assert result["duplicates"] == 1
    assert result["batch_id"]
    assert len(result["errors"]) == 1
    assert [tx["amount_cents"] for tx in Ledger(db_path).transactions()] == [320000, -1230]
    assert preview_csv(db_path, source, mapping, "expense_positive")["summary"]["duplicates"] == 3
    assert source.read_bytes() == original

    undo = undo_import(db_path, result["batch_id"])
    assert undo["removed"] == 2
    assert Ledger(db_path).transactions() == []


def test_negative_refund_and_chinese_merchant_reach_monthly_ledger(tmp_path: Path) -> None:
    db_path = tmp_path / "ledger.sqlite3"
    source = tmp_path / "bank.csv"
    source.write_text(
        "交易日,对方商户,收支金额,交易类型,分类\n"
        "2026/12/01,中文早餐店,12.30,支出,餐饮\n"
        "2026/12/03,中文早餐店退款,-3.20,退款,餐饮\n",
        encoding="utf-8",
    )
    mapping = {
        "date": "交易日", "description": "对方商户", "amount": "收支金额",
        "type": "交易类型", "category": "分类",
    }

    preview = preview_csv(db_path, source, mapping, "signed")
    assert preview["summary"] == {"total": 2, "ready": 2, "duplicates": 0, "errors": 0}
    assert preview["rows"][0]["date"] == "2026-12-01"
    assert preview["rows"][1]["amount_cents"] == 320
    assert preview["rows"][1]["kind"] == "refund"

    result = commit_import(db_path, preview)
    assert result["imported"] == 2
    ledger = Ledger(db_path)
    saved = ledger.transactions(month="2026-12", search="中文早餐店")
    assert [(tx["date"], tx["description"], tx["amount_cents"], tx["kind"]) for tx in saved] == [
        ("2026-12-03", "中文早餐店退款", 320, "refund"),
        ("2026-12-01", "中文早餐店", -1230, "expense"),
    ]
    assert len(ledger.transactions(month="2026-12", category="餐饮")) == 2
    summary = ledger.summary("2026-12")
    assert summary["expenses"] == 12.3
    assert summary["refunds"] == 3.2
    dining = next(item for item in summary["categories"] if item["category"] == "餐饮")
    assert dining["expenses"] == 12.3


class TestImportSafetyAndOverrides(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.temp_dir.name)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_income_and_refund_with_same_details_can_coexist(self) -> None:
        db_path = self.tmp_path / "ledger.sqlite3"
        source = self.tmp_path / "bank.csv"
        source.write_text(
            "日期,商户,金额,类型\n"
            "2026-12-02,同一家商户,12.00,收入\n"
            "2026-12-02,同一家商户,12.00,退款\n"
            "2026-12-02,同一家商户,12.00,收入\n"
            "2026-12-02,同一家商户,12.00,退款\n",
            encoding="utf-8",
        )

        preview = preview_csv(db_path, source)

        self.assertEqual(preview["summary"], {"total": 4, "ready": 2, "duplicates": 2, "errors": 0})
        self.assertEqual([row["status"] for row in preview["rows"]], ["ready", "ready", "duplicate", "duplicate"])
        result = commit_import(db_path, preview)
        self.assertEqual(result["imported"], 2)
        self.assertEqual(result["duplicates"], 2)
        self.assertEqual(result["errors"], [])
        saved = Ledger(db_path).transactions(month="2026-12")
        self.assertEqual(sorted((row["kind"], row["amount_cents"]) for row in saved), [("income", 1200), ("refund", 1200)])

    def test_existing_income_or_refund_does_not_duplicate_other_kind(self) -> None:
        source = self.tmp_path / "bank.csv"
        for existing_kind, new_kind in (("income", "refund"), ("refund", "income")):
            with self.subTest(existing_kind=existing_kind):
                db_path = self.tmp_path / f"{existing_kind}.sqlite3"
                ledger = Ledger(db_path)
                ledger.add_transaction("2026-12-02", "同一家商户", 1200, kind=existing_kind)
                source.write_text(
                    f"date,description,amount,kind\n2026-12-02,同一家商户,12.00,{new_kind}\n",
                    encoding="utf-8",
                )

                preview = preview_csv(db_path, source)

                self.assertEqual(preview["summary"], {"total": 1, "ready": 1, "duplicates": 0, "errors": 0})
                result = commit_import(db_path, preview)
                self.assertEqual(result["imported"], 1)
                self.assertEqual(result["duplicates"], 0)
                self.assertEqual(result["errors"], [])
                self.assertEqual(sorted(row["kind"] for row in ledger.transactions()), ["income", "refund"])

    def test_repeated_preview_and_commit_do_not_create_batches(self) -> None:
        db_path = self.tmp_path / "ledger.sqlite3"
        source = self.tmp_path / "bank.csv"
        source.write_text(
            "日期,商户,金额,类型\n"
            "2026-12-02,同一家商户,12.00,收入\n"
            "2026-12-02,同一家商户,12.00,退款\n",
            encoding="utf-8",
        )
        preview = preview_csv(db_path, source)
        first_result = commit_import(db_path, preview)
        self.assertEqual(first_result["imported"], 2)
        self.assertIsNotNone(first_result["batch_id"])
        before_transactions = Ledger(db_path).transactions()

        repeated_preview = preview_csv(db_path, source)

        self.assertEqual(repeated_preview["summary"], {"total": 2, "ready": 0, "duplicates": 2, "errors": 0})
        for report in (repeated_preview, preview):
            with self.subTest(original_preview=report is preview):
                self.assertEqual(commit_import(db_path, report), {
                    "imported": 0, "duplicates": 2, "errors": [], "batch_id": None,
                })
                self.assertEqual(Ledger(db_path).transactions(), before_transactions)
                with sqlite3.connect(db_path) as db:
                    self.assertEqual(db.execute("SELECT id FROM import_batches").fetchall(), [(first_result["batch_id"],)])
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM import_batch_transactions").fetchone()[0], 2)

    def test_commit_can_include_existing_and_in_file_duplicates_idempotently(self) -> None:
        db_path = self.tmp_path / "ledger.sqlite3"
        ledger = Ledger(db_path)
        ledger.add_transaction("2026-12-02", "同一家商户", -1200, "餐饮")
        source = self.tmp_path / "bank.csv"
        source.write_text(
            "日期,商户,金额,分类\n"
            "2026-12-02,同一家商户,-12.00,餐饮\n"
            "2026-12-02,同一家商户,-12.00,餐饮\n",
            encoding="utf-8",
        )

        preview = preview_csv(db_path, source)

        self.assertEqual(preview["summary"], {"total": 2, "ready": 0, "duplicates": 2, "errors": 0})
        before_transactions = ledger.transactions()
        default_result = commit_import(db_path, preview)
        self.assertEqual(default_result, {
            "imported": 0, "duplicates": 2, "errors": [], "batch_id": None,
        })
        self.assertEqual(ledger.transactions(), before_transactions)

        row_overrides = [{"line_number": 3, "category": "礼物", "note": "保留重复"}]
        included_result = commit_import(
            db_path, preview, row_overrides=row_overrides, skip_duplicates=False,
        )

        self.assertEqual(included_result["imported"], 2)
        self.assertEqual(included_result["duplicates"], 0)
        self.assertEqual(included_result["errors"], [])
        self.assertIsNotNone(included_result["batch_id"])
        saved = ledger.transactions()
        self.assertEqual(len(saved), 3)
        self.assertCountEqual(
            [(row["date"], row["description"], row["amount_cents"], row["category"], row["note"])
             for row in saved],
            [
                ("2026-12-02", "同一家商户", -1200, "餐饮", ""),
                ("2026-12-02", "同一家商户", -1200, "餐饮", ""),
                ("2026-12-02", "同一家商户", -1200, "礼物", "保留重复"),
            ],
        )

        repeated_result = commit_import(
            db_path, preview, row_overrides=row_overrides, skip_duplicates=False,
        )

        self.assertEqual(repeated_result, {
            "imported": 0, "duplicates": 2, "errors": [], "batch_id": None,
        })
        self.assertEqual(ledger.transactions(), saved)
        with sqlite3.connect(db_path) as db:
            self.assertEqual(db.execute("SELECT id FROM import_batches").fetchall(), [(included_result["batch_id"],)])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM import_batch_transactions").fetchone()[0], 2)

    def test_included_in_file_duplicate_rows_remain_idempotent_after_preview_changes(self) -> None:
        db_path = self.tmp_path / "ledger.sqlite3"
        ledger = Ledger(db_path)
        source = self.tmp_path / "bank.csv"
        source.write_text(
            "日期,商户,金额,分类\n"
            "2026-12-02,同一家商户,-12.00,餐饮\n"
            "2026-12-02,同一家商户,-12.00,餐饮\n",
            encoding="utf-8",
        )

        first_preview = preview_csv(db_path, source)
        self.assertEqual(first_preview["summary"], {"total": 2, "ready": 1, "duplicates": 1, "errors": 0})
        included_result = commit_import(db_path, first_preview, skip_duplicates=False)

        self.assertEqual(included_result["imported"], 2)
        self.assertEqual(included_result["duplicates"], 0)
        self.assertEqual(len(ledger.transactions()), 2)

        second_preview = preview_csv(db_path, source)
        self.assertEqual(second_preview["summary"], {"total": 2, "ready": 0, "duplicates": 2, "errors": 0})
        repeated_result = commit_import(db_path, second_preview, skip_duplicates=False)

        self.assertEqual(repeated_result, {
            "imported": 0, "duplicates": 2, "errors": [], "batch_id": None,
        })
        self.assertEqual(len(ledger.transactions()), 2)

    def test_cancelled_preview_preserves_existing_transactions_and_account_balance(self) -> None:
        from pocket_ledger.account_transfers.service import Ledger as AccountLedger

        db_path = self.tmp_path / "ledger.sqlite3"
        ledger = AccountLedger(db_path)
        account = ledger.create_account("日常账户", 10000)
        ledger.add_transaction("2026-12-01", "已有账本记录", -2500, "餐饮", account["id"])
        before_transactions = ledger.transactions()
        before_balance = ledger.list_accounts()[0]["balance_cents"]
        source = self.tmp_path / "待取消.csv"
        source.write_text(
            "日期,商户,金额,分类\n"
            "2026-12-02,待导入咖啡,18.50,餐饮\n"
            "坏日期,无效记录,1.00,其他\n",
            encoding="utf-8",
        )

        preview = preview_csv(db_path, source, {
            "date": "日期", "description": "商户", "amount": "金额", "category": "分类",
        }, default_account_id=account["id"])
        self.assertEqual(preview["summary"], {"total": 2, "ready": 1, "duplicates": 0, "errors": 1})
        # 取消会离开预览，不调用 commit_import。
        self.assertEqual(ledger.transactions(), before_transactions)
        self.assertEqual(ledger.list_accounts()[0]["balance_cents"], before_balance)

    def test_failed_batch_write_rolls_back_every_new_transaction(self) -> None:
        db_path = self.tmp_path / "ledger.sqlite3"
        ledger = Ledger(db_path)
        original = ledger.add_transaction("2026-12-01", "既有交易", -500, "餐饮")
        source = self.tmp_path / "bank.csv"
        source.write_text(
            "日期,商户,金额,分类\n"
            "2026-12-02,先写入的记录,10.00,餐饮\n"
            "2026-12-03,触发数据库错误,12.00,交通\n",
            encoding="utf-8",
        )
        preview = preview_csv(db_path, source, {
            "date": "日期", "description": "商户", "amount": "金额", "category": "分类",
        })
        with sqlite3.connect(db_path) as db:
            db.execute(
                "CREATE TRIGGER reject_csv_row BEFORE INSERT ON transactions "
                "WHEN NEW.description = '触发数据库错误' "
                "BEGIN SELECT RAISE(ABORT, '测试数据库约束'); END"
            )

        with self.assertRaises(sqlite3.IntegrityError):
            commit_import(db_path, preview)

        self.assertEqual([tx["id"] for tx in ledger.transactions()], [original["id"]])
        with sqlite3.connect(db_path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM import_batches").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM import_batch_transactions").fetchone()[0], 0)

    def test_old_ledger_schema_migrates_without_losing_transactions(self) -> None:
        db_path = self.tmp_path / "legacy.sqlite3"
        with sqlite3.connect(db_path) as db:
            db.execute(
                "CREATE TABLE transactions ("
                "id INTEGER PRIMARY KEY, date TEXT NOT NULL, description TEXT NOT NULL, "
                "amount_cents INTEGER NOT NULL, category TEXT NOT NULL, source_hash TEXT NOT NULL UNIQUE)"
            )
            db.execute(
                "INSERT INTO transactions(date, description, amount_cents, category, source_hash) "
                "VALUES ('2026-12-01', '旧账单交易', -4200, '住房', 'legacy-hash')"
            )

        ledger = Ledger(db_path)
        saved = ledger.transactions(month="2026-12")
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["description"], "旧账单交易")
        self.assertEqual(saved[0]["amount_cents"], -4200)
        self.assertEqual(saved[0]["kind"], "expense")
        self.assertIsNone(saved[0]["account_id"])
        self.assertEqual(saved[0]["note"], "")
        self.assertEqual(ledger.summary("2026-12")["expenses"], 42.0)

    def test_row_overrides_save_preview_category_and_note(self) -> None:
        db_path = self.tmp_path / "ledger.sqlite3"
        source = self.tmp_path / "bank.csv"
        source.write_text(
            "日期,商户,金额,分类\n"
            "2026-12-02,街角咖啡,-18.50,未分类\n"
            "2026-12-03,书店,-42.00,未分类\n",
            encoding="utf-8",
        )
        preview = preview_csv(db_path, source, {
            "date": "日期", "description": "商户", "amount": "金额", "category": "分类",
        })
        result = commit_import(db_path, preview, row_overrides=[
            {"line_number": 2, "category": "餐饮", "note": "工作日早餐"},
            {"line_number": 3, "category": "教育", "note": "购入工具书"},
        ])

        self.assertEqual(result["imported"], 2)
        saved = {row["description"]: row for row in Ledger(db_path).transactions(month="2026-12")}
        self.assertEqual((saved["街角咖啡"]["category"], saved["街角咖啡"]["note"]), ("餐饮", "工作日早餐"))
        self.assertEqual((saved["书店"]["category"], saved["书店"]["note"]), ("教育", "购入工具书"))
        summary = Ledger(db_path).summary("2026-12")
        self.assertEqual(next(row for row in summary["categories"] if row["category"] == "餐饮")["expenses"], 18.5)
        self.assertEqual(next(row for row in summary["categories"] if row["category"] == "教育")["expenses"], 42.0)
