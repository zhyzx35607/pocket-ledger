"""银行 CSV 流水核对、手动关联和补记服务。"""

from __future__ import annotations

from datetime import date, datetime, timedelta
import json
from pathlib import Path
import sqlite3
from typing import Any
import uuid

from pocket_ledger.database import connect
from pocket_ledger.import_transactions.service import preview_import, read_csv
from pocket_ledger.store import UNCATEGORIZED, _parse_date


def _initialize(db: sqlite3.Connection) -> None:
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS statement_reconciliations (
            id TEXT PRIMARY KEY,
            source_name TEXT NOT NULL,
            account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
            date_from TEXT,
            date_to TEXT,
            date_window_days INTEGER NOT NULL,
            headers_json TEXT NOT NULL,
            mapping_json TEXT NOT NULL,
            amount_direction TEXT NOT NULL,
            date_format TEXT NOT NULL,
            decimal_separator TEXT NOT NULL,
            thousands_separator TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS statement_reconciliation_items (
            id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL REFERENCES statement_reconciliations(id) ON DELETE CASCADE,
            line_number INTEGER NOT NULL,
            statement_date TEXT,
            description TEXT NOT NULL DEFAULT '',
            amount_cents INTEGER,
            category TEXT NOT NULL DEFAULT '未分类',
            kind TEXT NOT NULL DEFAULT 'expense',
            status TEXT NOT NULL,
            duplicate_suspected INTEGER NOT NULL DEFAULT 0,
            matched_transaction_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
            confirmed_transaction_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
            raw_json TEXT NOT NULL,
            error TEXT,
            UNIQUE(session_id, line_number)
        );
        CREATE INDEX IF NOT EXISTS statement_reconciliation_items_session_idx
            ON statement_reconciliation_items(session_id, line_number);
        """
    )


def _database(db_path: str | Path):
    db = connect(db_path)
    _initialize(db)
    return db


def _source_input(source: str | Path | bytes | bytearray) -> str | Path | bytes:
    if isinstance(source, (bytes, bytearray, Path)):
        return source
    if "\n" in source or "\r" in source:
        return source.encode("utf-8")
    path = Path(source).expanduser()
    if path.is_file():
        return path
    return source.encode("utf-8")


def _date_bound(value: str | date | None, field: str) -> str | None:
    if value in (None, ""):
        return None
    try:
        normalized = _parse_date(value.isoformat() if isinstance(value, date) else str(value))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} 日期无效") from exc
    return normalized


def _account_id(db: sqlite3.Connection, account_id: int | str | None) -> int:
    try:
        selected = int(account_id) if account_id not in (None, "") else 0
    except (TypeError, ValueError) as exc:
        raise ValueError("请选择账本账户") from exc
    if selected <= 0 or not db.execute("SELECT 1 FROM accounts WHERE id = ?", (selected,)).fetchone():
        raise ValueError("请选择有效的账本账户")
    return selected


def _within_range(tx_date: str, date_from: str | None, date_to: str | None) -> bool:
    return not (date_from and tx_date < date_from or date_to and tx_date > date_to)


def _classify(status: str) -> str:
    return {
        "matched": "已匹配",
        "statement_only": "流水独有",
        "duplicate_suspected": "疑似重复",
        "invalid": "无效流水",
        "recorded": "已补记",
    }.get(status, status)


def _transaction_rows(
    db: sqlite3.Connection,
    account_id: int,
    date_from: str | None,
    date_to: str | None,
) -> list[sqlite3.Row]:
    clauses = ["account_id = ?"]
    values: list[Any] = [account_id]
    if date_from:
        clauses.append("date >= ?")
        values.append(date_from)
    if date_to:
        clauses.append("date <= ?")
        values.append(date_to)
    return db.execute(
        "SELECT id, date, description, amount_cents, category, kind, account_id "
        "FROM transactions WHERE " + " AND ".join(clauses) + " ORDER BY date, id",
        values,
    ).fetchall()


def _candidate_transaction_rows(
    db: sqlite3.Connection,
    account_id: int,
    date_from: str | None,
    date_to: str | None,
    window_days: int,
) -> list[sqlite3.Row]:
    expanded_from = (
        (date.fromisoformat(date_from) - timedelta(days=window_days)).isoformat()
        if date_from
        else None
    )
    expanded_to = (
        (date.fromisoformat(date_to) + timedelta(days=window_days)).isoformat()
        if date_to
        else None
    )
    return _transaction_rows(db, account_id, expanded_from, expanded_to)


def _candidate_transactions(
    item: sqlite3.Row,
    transactions: list[sqlite3.Row],
    window_days: int,
) -> list[dict[str, Any]]:
    if item["status"] == "invalid" or item["statement_date"] is None:
        return []
    statement_date = date.fromisoformat(item["statement_date"])
    candidates = []
    for transaction in transactions:
        if int(transaction["amount_cents"]) != int(item["amount_cents"]):
            continue
        ledger_date = date.fromisoformat(transaction["date"])
        difference = abs((ledger_date - statement_date).days)
        if difference <= window_days:
            candidates.append(
                {
                    "transaction_id": int(transaction["id"]),
                    "date": transaction["date"],
                    "amount_cents": int(transaction["amount_cents"]),
                    "description": transaction["description"],
                    "category": transaction["category"],
                    "kind": transaction["kind"],
                    "days_apart": difference,
                }
            )
    return candidates


def _session_data(db: sqlite3.Connection, session_id: str) -> dict[str, Any]:
    session = db.execute(
        "SELECT * FROM statement_reconciliations WHERE id = ?", (session_id,)
    ).fetchone()
    if session is None:
        raise ValueError(f"找不到核对记录：{session_id}")

    account_id = int(session["account_id"])
    date_from, date_to = session["date_from"], session["date_to"]
    window_days = int(session["date_window_days"])
    transactions = _transaction_rows(db, account_id, date_from, date_to)
    candidate_transactions = _candidate_transaction_rows(
        db, account_id, date_from, date_to, window_days
    )
    transaction_ids = {int(row["id"]) for row in transactions}
    items = db.execute(
        "SELECT * FROM statement_reconciliation_items WHERE session_id = ? ORDER BY line_number",
        (session_id,),
    ).fetchall()

    output_items: list[dict[str, Any]] = []
    associated_ids: set[int] = set()
    for item in items:
        status = item["status"]
        matched_id = item["confirmed_transaction_id"] or item["matched_transaction_id"]
        if status == "matched" and matched_id is None:
            status = "duplicate_suspected" if item["duplicate_suspected"] else "statement_only"
        if matched_id is not None:
            associated_ids.add(int(matched_id))
        candidates = _candidate_transactions(item, candidate_transactions, window_days)
        output_items.append(
            {
                "id": item["id"],
                "line_number": int(item["line_number"]),
                "statement_date": item["statement_date"],
                "date": item["statement_date"],
                "amount_cents": item["amount_cents"],
                "amount": item["amount_cents"] / 100 if item["amount_cents"] is not None else None,
                "description": item["description"],
                "classification": _classify(status),
                "category": item["category"],
                "kind": item["kind"],
                "status": status,
                "duplicate_suspected": bool(item["duplicate_suspected"]),
                "matched_transaction_id": int(matched_id) if matched_id is not None else None,
                "confirmed_transaction_id": (
                    int(item["confirmed_transaction_id"])
                    if item["confirmed_transaction_id"] is not None
                    else None
                ),
                "ledger_candidates": candidates,
                "raw": json.loads(item["raw_json"]),
                "error": item["error"],
            }
        )
    ledger_only = [
        {
            "transaction_id": int(row["id"]),
            "date": row["date"],
            "amount_cents": int(row["amount_cents"]),
            "amount": int(row["amount_cents"]) / 100,
            "description": row["description"],
            "category": row["category"],
            "kind": row["kind"],
            "account_id": int(row["account_id"]),
            "status": "ledger_only",
            "classification": "账本独有",
        }
        for row in transactions
        if int(row["id"]) not in associated_ids and int(row["id"]) in transaction_ids
    ]
    summary = {
        "total": len(output_items),
        "matched": sum(item["status"] == "matched" for item in output_items),
        "recorded": sum(item["status"] == "recorded" for item in output_items),
        "statement_only": sum(item["status"] == "statement_only" for item in output_items),
        "duplicate_suspected": sum(item["duplicate_suspected"] for item in output_items),
        "invalid": sum(item["status"] == "invalid" for item in output_items),
        "ledger_only": len(ledger_only),
    }
    return {
        "session_id": session["id"],
        "source_name": session["source_name"],
        "account_id": account_id,
        "date_from": date_from,
        "date_to": date_to,
        "date_window_days": window_days,
        "headers": json.loads(session["headers_json"]),
        "mapping": json.loads(session["mapping_json"]),
        "amount_direction": session["amount_direction"],
        "date_format": session["date_format"],
        "decimal_separator": session["decimal_separator"],
        "thousands_separator": session["thousands_separator"],
        "items": output_items,
        "rows": output_items,
        "ledger_only": ledger_only,
        "summary": summary,
    }


def preview_statement(
    db_path: str | Path,
    source: str | Path | bytes | bytearray,
    mapping: dict[str, Any] | None = None,
    account_id: int | str | None = None,
    date_from: str | date | None = None,
    date_to: str | date | None = None,
    date_window_days: int = 3,
    amount_direction: str = "signed",
    encoding: str | None = None,
    date_format: str = "auto",
    decimal_separator: str = ".",
    thousands_separator: str | None = ",",
    source_name: str | None = None,
) -> dict[str, Any]:
    """解析 CSV，生成匹配候选并保存可恢复的核对会话。"""
    if isinstance(date_window_days, bool) or not isinstance(date_window_days, int) or date_window_days < 0:
        raise ValueError("匹配日期范围须为不小于零的整数天")
    selected_from = _date_bound(date_from, "开始")
    selected_to = _date_bound(date_to, "结束")
    if selected_from and selected_to and selected_from > selected_to:
        raise ValueError("核对开始日期不能晚于结束日期")

    raw_csv = _source_input(source)
    parsed = read_csv(raw_csv, encoding)
    if source_name:
        parsed["source_name"] = Path(source_name).name or "银行流水.csv"
    # The selected ledger account is the reconciliation target. A bank export's
    # account label is often an external name and must not be interpreted as a
    # local ledger account by the general-purpose transaction importer.
    reconciliation_mapping = dict(mapping or {})
    reconciliation_mapping["account"] = None
    preview = preview_import(
        db_path,
        parsed["headers"],
        parsed["rows"],
        mapping=reconciliation_mapping,
        amount_direction=amount_direction,
        date_format=date_format,
        decimal_separator=decimal_separator,
        thousands_separator=thousands_separator,
        default_account_id=account_id,
    )

    db = _database(db_path)
    session_id = uuid.uuid4().hex
    try:
        db.execute("BEGIN IMMEDIATE")
        selected_account = _account_id(db, account_id)
        db.execute(
            "INSERT INTO statement_reconciliations "
            "(id, source_name, account_id, date_from, date_to, date_window_days, headers_json, mapping_json, "
            "amount_direction, date_format, decimal_separator, thousands_separator) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                session_id,
                parsed["source_name"],
                selected_account,
                selected_from,
                selected_to,
                date_window_days,
                json.dumps(parsed["headers"], ensure_ascii=False),
                json.dumps(preview["mapping"], ensure_ascii=False),
                preview["amount_direction"],
                preview["date_format"],
                preview["decimal_separator"],
                preview["thousands_separator"],
            ),
        )
        seen: set[tuple[str, str, int]] = set()
        for row in preview["rows"]:
            row_status = row.get("status")
            tx_date = row.get("date")
            amount_cents = row.get("amount_cents")
            description = str(row.get("description") or "")
            duplicate = False
            if row_status != "error" and tx_date and amount_cents is not None:
                if not _within_range(tx_date, selected_from, selected_to):
                    row_status = "out_of_range"
                signature = (tx_date, description.casefold(), int(amount_cents))
                duplicate = signature in seen
                seen.add(signature)
                # Existing same-day records with identical details can be a duplicate.
                if not duplicate:
                    duplicate = bool(
                        db.execute(
                            "SELECT 1 FROM transactions WHERE account_id = ? AND date = ? AND amount_cents = ? "
                            "AND lower(description) = lower(?) LIMIT 1",
                            (selected_account, tx_date, int(amount_cents), description),
                        ).fetchone()
                    )
                status = "duplicate_suspected" if duplicate else "statement_only"
                error = None
                if row_status == "out_of_range":
                    status = "invalid"
                    error = "流水日期不在所选核对范围内"
            else:
                status = "invalid"
                error = row.get("error") or "流水日期或金额无效"
            db.execute(
                "INSERT INTO statement_reconciliation_items "
                "(id, session_id, line_number, statement_date, description, amount_cents, category, kind, "
                "status, duplicate_suspected, raw_json, error) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    uuid.uuid4().hex,
                    session_id,
                    int(row.get("line_number") or 0),
                    tx_date,
                    description,
                    int(amount_cents) if amount_cents is not None else None,
                    row.get("category") or UNCATEGORIZED,
                    row.get("kind") or ("income" if amount_cents and int(amount_cents) > 0 else "expense"),
                    status,
                    int(duplicate),
                    json.dumps(row.get("raw") or {}, ensure_ascii=False),
                    error,
                ),
            )
        result = _session_data(db, session_id)
        db.commit()
        result.update(encoding=parsed["encoding"])
        return result
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def get_reconciliation(db_path: str | Path, session_id: str) -> dict[str, Any]:
    """读取并刷新已保存核对进度。"""
    db = _database(db_path)
    try:
        return _session_data(db, str(session_id))
    finally:
        db.close()


def _session_item(db: sqlite3.Connection, session_id: str, item_id: str):
    row = db.execute(
        "SELECT i.*, s.account_id, s.date_from, s.date_to, s.date_window_days "
        "FROM statement_reconciliation_items i "
        "JOIN statement_reconciliations s ON s.id = i.session_id "
        "WHERE i.session_id = ? AND i.id = ?",
        (session_id, item_id),
    ).fetchone()
    if row is None:
        raise ValueError("找不到这条流水")
    return row


def link_statement_item(
    db_path: str | Path,
    session_id: str,
    item_id: str,
    transaction_id: int | str | None,
) -> dict[str, Any]:
    """手动确认一条流水与账本交易的关联。"""
    if transaction_id in (None, ""):
        return unlink_statement_item(db_path, session_id, item_id)
    try:
        selected_transaction = int(transaction_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("账本交易编号无效") from exc
    db = _database(db_path)
    try:
        db.execute("BEGIN IMMEDIATE")
        item = _session_item(db, str(session_id), str(item_id))
        if item["status"] in ("invalid", "recorded"):
            raise ValueError("无效流水或已补记流水不能关联")
        if db.execute(
            "SELECT 1 FROM statement_reconciliation_items WHERE session_id = ? "
            "AND matched_transaction_id = ? AND id != ?",
            (session_id, selected_transaction, item_id),
        ).fetchone():
            raise ValueError("这笔账本交易已关联到其他流水")
        transaction = db.execute(
            "SELECT date, amount_cents, account_id FROM transactions WHERE id = ?",
            (selected_transaction,),
        ).fetchone()
        if transaction is None or int(transaction["account_id"] or 0) != int(item["account_id"]):
            raise ValueError("请选择所选账户中的账本交易")
        if int(transaction["amount_cents"]) != int(item["amount_cents"]):
            raise ValueError("账本交易金额与流水不一致")
        days_apart = abs((date.fromisoformat(transaction["date"]) - date.fromisoformat(item["statement_date"])).days)
        if days_apart > int(item["date_window_days"]):
            raise ValueError("账本交易日期超出匹配范围")
        if not _within_range(transaction["date"], item["date_from"], item["date_to"]):
            raise ValueError("账本交易不在所选核对日期范围内")
        db.execute(
            "UPDATE statement_reconciliation_items SET status = 'matched', matched_transaction_id = ? "
            "WHERE id = ?",
            (selected_transaction, item_id),
        )
        result = _session_data(db, str(session_id))
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def unlink_statement_item(
    db_path: str | Path,
    session_id: str,
    item_id: str,
) -> dict[str, Any]:
    """解除流水和账本交易的手动关联。"""
    db = _database(db_path)
    try:
        db.execute("BEGIN IMMEDIATE")
        item = _session_item(db, str(session_id), str(item_id))
        if item["status"] == "recorded":
            raise ValueError("已补记流水不能解除关联")
        if item["status"] == "invalid":
            raise ValueError("无效流水不能解除关联")
        status = "duplicate_suspected" if item["duplicate_suspected"] else "statement_only"
        db.execute(
            "UPDATE statement_reconciliation_items SET status = ?, matched_transaction_id = NULL "
            "WHERE id = ?",
            (status, item_id),
        )
        result = _session_data(db, str(session_id))
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def confirm_missing(
    db_path: str | Path,
    session_id: str,
    item_id: str,
    category: str = UNCATEGORIZED,
    account_id: int | str | None = None,
) -> dict[str, Any]:
    """将选定流水补记为现有交易，并原子保存核对状态。"""
    category = str(category or UNCATEGORIZED).strip()
    if not category:
        category = UNCATEGORIZED
    db = _database(db_path)
    try:
        db.execute("BEGIN IMMEDIATE")
        item = _session_item(db, str(session_id), str(item_id))
        if item["status"] == "invalid":
            raise ValueError("无效流水不能补记")
        if item["status"] == "recorded":
            raise ValueError("这条流水已补记")
        if item["matched_transaction_id"] is not None:
            raise ValueError("已匹配的流水不能补记")
        chosen_account = int(item["account_id"])
        if account_id not in (None, "") and int(account_id) != chosen_account:
            raise ValueError("补记账户须与本次核对账户一致")
        if not _within_range(item["statement_date"], item["date_from"], item["date_to"]):
            raise ValueError("流水日期不在所选核对范围内")
        if not db.execute("SELECT 1 FROM accounts WHERE id = ?", (chosen_account,)).fetchone():
            raise ValueError("本次核对账户已不存在")
        tx_date = _parse_date(item["statement_date"])
        amount_cents = int(item["amount_cents"])
        kind = "income" if amount_cents > 0 else "expense"
        cursor = db.execute(
            "INSERT INTO transactions(date, description, amount_cents, category, source_hash, source_name, kind, account_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                tx_date,
                item["description"],
                amount_cents,
                category,
                uuid.uuid4().hex,
                "银行流水补记",
                kind,
                chosen_account,
            ),
        )
        transaction_id = int(cursor.lastrowid)
        db.execute(
            "UPDATE statement_reconciliation_items SET status = 'recorded', category = ?, "
            "confirmed_transaction_id = ?, matched_transaction_id = NULL WHERE id = ?",
            (category, transaction_id, item_id),
        )
        result = _session_data(db, str(session_id))
        db.commit()
        result["recorded_transaction_id"] = transaction_id
        return result
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def create_reconciliation(
    db_path: str | Path,
    csv_source: str | Path | bytes | bytearray,
    mapping: dict[str, Any] | None = None,
    account_id: int | str | None = None,
    date_from: str | date | None = None,
    date_to: str | date | None = None,
    date_tolerance_days: int = 1,
    amount_direction: str = "signed",
    date_format: str = "auto",
    decimal_separator: str = ".",
    thousands_separator: str | None = ",",
    filename: str | None = None,
    encoding: str | None = None,
) -> dict[str, Any]:
    """建立核对会话；金额按账本的收入为正、支出为负规则解析。"""
    return preview_statement(
        db_path=db_path,
        source=csv_source,
        mapping=mapping,
        account_id=account_id,
        date_from=date_from,
        date_to=date_to,
        date_window_days=date_tolerance_days,
        amount_direction=amount_direction,
        encoding=encoding,
        date_format=date_format,
        decimal_separator=decimal_separator,
        thousands_separator=thousands_separator,
        source_name=filename,
    )


def confirm_statement_item(
    db_path: str | Path,
    session_id: str,
    item_id: str,
    category: str = UNCATEGORIZED,
) -> dict[str, Any]:
    """显式确认并补记一条流水，返回更新后的核对会话。"""
    return confirm_missing(
        db_path,
        session_id,
        item_id,
        category=category,
    )


# Web/API integration name retained for the UI adapter.
preview_statement_reconciliation = preview_statement
