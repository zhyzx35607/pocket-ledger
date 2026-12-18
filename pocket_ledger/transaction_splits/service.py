"""既有账本上的交易拆分、分类汇总与 CSV 导出。金额统一以整数分计算。"""

from __future__ import annotations

import csv
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Iterable, Mapping

from pocket_ledger.store import _month as store_month


def _month(value: str) -> str:
    return store_month(value)


def _money(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d}"


def _integer_cents(value: object) -> int:
    try:
        amount = Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"无效分金额：{value}") from exc
    if not amount.is_finite() or amount != amount.to_integral_value():
        raise ValueError(f"分金额必须是整数：{value}")
    return int(amount)


def _raw_transaction(conn, transaction_id: int):
    row = conn.execute("SELECT * FROM transactions WHERE id=?", (transaction_id,)).fetchone()
    if row is None:
        raise ValueError(f"找不到交易：{transaction_id}")
    return row


def _transaction_dict(row):
    signed_cents = row["amount_cents"]
    return {
        "id": row["id"],
        "date": row["date"],
        "merchant": row["description"],
        "description": row["description"],
        "amount_cents": abs(signed_cents),
        "signed_amount_cents": signed_cents,
        "is_expense": signed_cents < 0,
        "category": row["category"],
        "source": row["source_name"] if "source_name" in row.keys() else "",
        "note": "",
    }


def get_transaction(conn, transaction_id: int):
    return _transaction_dict(_raw_transaction(conn, transaction_id))


def get_splits(conn, transaction_id: int):
    _raw_transaction(conn, transaction_id)
    return [dict(row) for row in conn.execute(
        "SELECT id,transaction_id,category,amount_cents,note,position "
        "FROM splits WHERE transaction_id=? ORDER BY position,id", (transaction_id,)
    ).fetchall()]


def set_splits(conn, transaction_id: int, rows: Iterable[Mapping[str, object]]):
    transaction = _raw_transaction(conn, transaction_id)
    if transaction["kind"] != "expense" or transaction["amount_cents"] >= 0:
        raise ValueError("只有支出交易可以拆分")
    normalized = []
    for row in rows:
        category = str(row.get("category") or "").strip()
        amount_cents = _integer_cents(row.get("amount_cents", 0))
        note = str(row.get("note") or "").strip()
        if not category or amount_cents <= 0:
            raise ValueError("每项拆分都需要分类和正金额")
        normalized.append((category, amount_cents, note))
    if len(normalized) < 2:
        raise ValueError("拆分至少需要两个分类")
    if sum(row[1] for row in normalized) != -transaction["amount_cents"]:
        raise ValueError("拆分金额之和必须与原支出金额相等")
    with conn:
        conn.execute("DELETE FROM splits WHERE transaction_id=?", (transaction_id,))
        conn.executemany(
            "INSERT INTO splits(transaction_id,category,amount_cents,note,position) "
            "VALUES(?,?,?,?,?)",
            [(transaction_id, category, cents, note, index)
             for index, (category, cents, note) in enumerate(normalized)],
        )
    return get_splits(conn, transaction_id)


def undo_splits(conn, transaction_id: int) -> None:
    _raw_transaction(conn, transaction_id)
    with conn:
        conn.execute("DELETE FROM splits WHERE transaction_id=?", (transaction_id,))


def monthly_total(conn, month: str) -> int:
    month = _month(month)
    return -conn.execute(
        """SELECT COALESCE(SUM(amount_cents),0) FROM transactions
           WHERE substr(date,1,7)=? AND kind='expense' AND amount_cents<0""",
        (month,),
    ).fetchone()[0]


def category_totals(conn, month: str) -> dict[str, int]:
    """返回正数分值的月支出分类合计，拆分交易仅按明细入类。"""
    month = _month(month)
    totals: dict[str, int] = {}
    rows = conn.execute(
        """
        SELECT s.category, SUM(s.amount_cents) AS total
          FROM splits s JOIN transactions t ON t.id=s.transaction_id
         WHERE substr(t.date,1,7)=? AND t.kind='expense' AND t.amount_cents<0
         GROUP BY s.category
        UNION ALL
        SELECT t.category, SUM(-t.amount_cents) AS total
          FROM transactions t
         WHERE substr(t.date,1,7)=? AND t.kind='expense' AND t.amount_cents<0
           AND NOT EXISTS (SELECT 1 FROM splits s WHERE s.transaction_id=t.id)
         GROUP BY t.category
        """, (month, month))
    for row in rows:
        totals[row["category"]] = totals.get(row["category"], 0) + row["total"]
    return dict(sorted(totals.items()))


def budget_status(conn, month: str):
    month = _month(month)
    spent = category_totals(conn, month)
    rows = conn.execute(
        "SELECT category,amount_cents FROM budgets WHERE month=? ORDER BY category",
        (month,),
    ).fetchall()
    return [
        {"month": month, "category": row["category"],
         "budget_cents": row["amount_cents"],
         "spent_cents": spent.get(row["category"], 0),
         "remaining_cents": row["amount_cents"] - spent.get(row["category"], 0)}
        for row in rows
    ]


def export_splits(conn, csv_file, month: str | None = None) -> int:
    """导出拆分明细，并保留原交易编号、日期、商户及导入文件名。"""
    query = (
        "SELECT t.id AS transaction_id,t.date,t.description AS merchant,"
        "t.source_name AS source,s.category,s.amount_cents,s.note "
        "FROM splits s JOIN transactions t ON t.id=s.transaction_id "
        "WHERE t.kind='expense' AND t.amount_cents<0"
    )
    params: tuple[object, ...] = ()
    if month:
        query += " AND substr(t.date,1,7)=?"
        params = (_month(month),)
    query += " ORDER BY t.date,t.id,s.position,s.id"
    rows = conn.execute(query, params).fetchall()
    path = Path(csv_file)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["transaction_id", "date", "merchant", "source", "category", "amount", "note"])
        writer.writerows([
            [row["transaction_id"], row["date"], row["merchant"], row["source"],
             row["category"], _money(row["amount_cents"]), row["note"]]
            for row in rows
        ])
    return len(rows)
