"""银行流水核对的精简持久化回归测试。"""

import sqlite3
from pathlib import Path

from pocket_ledger.statement_reconciliation import (
    confirm_missing,
    get_reconciliation,
    link_statement_item,
    preview_statement,
)
from pocket_ledger.account_transfers import Ledger


def test_statement_mapping_matching_confirmation_and_restart(tmp_path: Path) -> None:
    db_path = tmp_path / "ledger.sqlite3"
    ledger = Ledger(db_path)
    account = ledger.create_account("日常账户", 0)
    known = ledger.add_transaction(
        "2026-12-02", "酒店", 123450, "住宿", account["id"], "expense"
    )
    # CSV decimal commas are quoted so each amount remains one field.
    csv_text = (
        "日期,金额,摘要,分类\n"
        '2026-12-02,"1.234,50",酒店,住宿\n'
        '2026-12-03,"1.234,50",酒店,住宿\n'
        '2026-12-04,"8,00",漏记咖啡,餐饮\n'
    )

    session = preview_statement(
        db_path,
        csv_text,
        mapping={"date": "日期", "amount": "金额", "description": "摘要", "category": "分类"},
        account_id=account["id"],
        date_from="2026-12-01",
        date_to="2026-12-31",
        date_window_days=3,
        amount_direction="expense_positive",
        decimal_separator=",",
        thousands_separator=".",
    )

    duplicate, near_match, missing = session["items"]
    assert session["mapping"]["amount"] == "金额"
    assert duplicate["amount_cents"] == -123450
    assert duplicate["status"] == "duplicate_suspected"
    assert near_match["status"] == "statement_only"
    assert near_match["ledger_candidates"][0]["transaction_id"] == known["id"]
    assert near_match["ledger_candidates"][0]["days_apart"] == 1
    assert missing["status"] == "statement_only"
    assert missing["amount_cents"] == -800

    linked = link_statement_item(db_path, session["session_id"], near_match["id"], known["id"])
    assert linked["items"][1]["status"] == "matched"
    recorded = confirm_missing(
        db_path, session["session_id"], missing["id"], category="餐饮"
    )
    assert recorded["items"][2]["status"] == "recorded"

    # Reopening the saved session preserves associations and the confirmed transaction.
    restored = get_reconciliation(db_path, session["session_id"])
    assert [item["status"] for item in restored["items"]] == [
        "duplicate_suspected", "matched", "recorded"
    ]
    with sqlite3.connect(db_path) as db:
        rows = db.execute(
            "SELECT date, description, amount_cents, category, account_id "
            "FROM transactions ORDER BY id"
        ).fetchall()
    assert len(rows) == 2
    assert rows[1] == ("2026-12-04", "漏记咖啡", -800, "餐饮", account["id"])
