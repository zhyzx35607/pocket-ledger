"""按交易摘要（商家名称）汇总账本支出。"""

from __future__ import annotations

from datetime import date


def _date(value: str | date | None, label: str) -> str | None:
    if value is None:
        return None
    try:
        parsed = value if isinstance(value, date) else date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label}格式应为 YYYY-MM-DD") from exc
    return parsed.isoformat()


def _range(start_date: str | date | None, end_date: str | date | None) -> tuple[str | None, str | None]:
    start = _date(start_date, "开始日期")
    end = _date(end_date, "结束日期")
    if start and end and start > end:
        raise ValueError("开始日期不能晚于结束日期")
    return start, end


def _conditions(start: str | None, end: str | None) -> tuple[str, list[str]]:
    clauses = ["t.kind = 'expense'", "t.amount_cents < 0", "trim(t.description) <> ''"]
    params: list[str] = []
    if start:
        clauses.append("t.date >= ?")
        params.append(start)
    if end:
        clauses.append("t.date <= ?")
        params.append(end)
    return " AND ".join(clauses), params


_REFUND_JOIN = """LEFT JOIN (
    SELECT l.expense_id, SUM(r.amount_cents) AS refund_cents
      FROM refund_links AS l
      JOIN transactions AS r ON r.id = l.refund_id AND r.kind = 'refund'
     GROUP BY l.expense_id
) AS linked_refunds ON linked_refunds.expense_id = t.id"""


def _refunded_cents_expression() -> str:
    return "MIN(COALESCE(linked_refunds.refund_cents, 0), -t.amount_cents)"


def list_merchants(ledger, start_date: str | date | None = None, end_date: str | date | None = None) -> list[dict[str, object]]:
    """按商家汇总时间范围内的消费，按到账退款后的净消费排序。"""
    start, end = _range(start_date, end_date)
    where, params = _conditions(start, end)
    refunded_cents = _refunded_cents_expression()
    with ledger._connection() as db:
        rows = db.execute(
            f"""SELECT trim(t.description) AS merchant, COUNT(*) AS transaction_count,
                       -SUM(t.amount_cents) AS gross_cents,
                       SUM({refunded_cents}) AS refund_cents,
                       -SUM(t.amount_cents) - SUM({refunded_cents}) AS net_cents,
                       MAX(t.date) AS latest_date
                  FROM transactions AS t { _REFUND_JOIN }
                 WHERE {where}
                 GROUP BY trim(t.description)
                 ORDER BY net_cents DESC, merchant COLLATE NOCASE""",
            params,
        ).fetchall()
    return [
        {
            "merchant": str(row["merchant"]),
            "transaction_count": int(row["transaction_count"]),
            "total_cents": int(row["gross_cents"]),
            "gross_cents": int(row["gross_cents"]),
            "refund_cents": int(row["refund_cents"]),
            "net_cents": int(row["net_cents"]),
            "latest_date": str(row["latest_date"]),
        }
        for row in rows
    ]


def merchant_detail(
    ledger,
    merchant: str,
    start_date: str | date | None = None,
    end_date: str | date | None = None,
) -> dict[str, object]:
    """返回单个商家的汇总、逐月趋势和可跳转的原始交易。"""
    name = str(merchant).strip()
    if not name:
        raise ValueError("商家名称不能为空")
    start, end = _range(start_date, end_date)
    where, params = _conditions(start, end)
    clauses = [where, "trim(t.description) = ?"]
    query_params = [*params, name]
    refunded_cents = _refunded_cents_expression()
    with ledger._connection() as db:
        summary = db.execute(
            f"""SELECT COUNT(*) AS transaction_count, -COALESCE(SUM(t.amount_cents), 0) AS gross_cents,
                       COALESCE(SUM({refunded_cents}), 0) AS refund_cents,
                       -COALESCE(SUM(t.amount_cents), 0) - COALESCE(SUM({refunded_cents}), 0) AS net_cents,
                       MAX(t.date) AS latest_date
                  FROM transactions AS t { _REFUND_JOIN }
                 WHERE {' AND '.join(clauses)}""",
            query_params,
        ).fetchone()
        trend_rows = db.execute(
            f"""SELECT substr(t.date, 1, 7) AS month, COUNT(*) AS transaction_count,
                       -SUM(t.amount_cents) AS gross_cents,
                       SUM({refunded_cents}) AS refund_cents,
                       -SUM(t.amount_cents) - SUM({refunded_cents}) AS net_cents
                  FROM transactions AS t { _REFUND_JOIN }
                 WHERE {' AND '.join(clauses)}
                 GROUP BY substr(t.date, 1, 7) ORDER BY month""",
            query_params,
        ).fetchall()
        transaction_rows = db.execute(
            f"""SELECT t.id, t.date, t.description, t.amount_cents, t.category, t.kind,
                       COALESCE({refunded_cents}, 0) AS refund_cents
                  FROM transactions AS t { _REFUND_JOIN }
                 WHERE {' AND '.join(clauses)}
                 ORDER BY t.date DESC, t.id DESC""",
            query_params,
        ).fetchall()
        refund_rows = db.execute(
            f"""SELECT r.id, r.date, r.description, r.amount_cents, r.category, r.kind,
                       t.id AS expense_id, t.date AS expense_date, t.description AS merchant
                  FROM transactions AS t
                  JOIN refund_links AS l ON l.expense_id = t.id
                  JOIN transactions AS r ON r.id = l.refund_id AND r.kind = 'refund'
                 WHERE {' AND '.join(clauses)}
                 ORDER BY r.date DESC, r.id DESC""",
            query_params,
        ).fetchall()

    transactions = [
        {
            "id": int(row["id"]),
            "date": str(row["date"]),
            "description": str(row["description"]),
            "amount_cents": int(row["amount_cents"]),
            "amount": int(row["amount_cents"]) / 100,
            "category": str(row["category"]),
            "kind": str(row["kind"]),
            "refund_cents": int(row["refund_cents"]),
            "net_spend_cents": -int(row["amount_cents"]) - int(row["refund_cents"]),
        }
        for row in transaction_rows
    ]
    refunds = [
        {
            "id": int(row["id"]),
            "date": str(row["date"]),
            "description": str(row["description"]),
            "amount_cents": int(row["amount_cents"]),
            "amount": int(row["amount_cents"]) / 100,
            "category": str(row["category"]),
            "kind": str(row["kind"]),
            "expense_id": int(row["expense_id"]),
            "expense_date": str(row["expense_date"]),
            "merchant": str(row["merchant"]),
        }
        for row in refund_rows
    ]
    return {
        "merchant": name,
        "start_date": start,
        "end_date": end,
        "transaction_count": int(summary["transaction_count"]),
        "total_cents": int(summary["gross_cents"]),
        "gross_cents": int(summary["gross_cents"]),
        "refund_cents": int(summary["refund_cents"]),
        "net_cents": int(summary["net_cents"]),
        "latest_date": summary["latest_date"],
        "trend": [
            {
                "month": str(row["month"]),
                "transaction_count": int(row["transaction_count"]),
                "total_spend_cents": int(row["gross_cents"]),
                "gross_cents": int(row["gross_cents"]),
                "refund_cents": int(row["refund_cents"]),
                "net_cents": int(row["net_cents"]),
            }
            for row in trend_rows
        ],
        "transactions": transactions,
        "refunds": refunds,
    }
