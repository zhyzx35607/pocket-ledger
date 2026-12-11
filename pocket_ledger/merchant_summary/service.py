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
    clauses = ["kind = 'expense'", "amount_cents < 0", "trim(description) <> ''"]
    params: list[str] = []
    if start:
        clauses.append("date >= ?")
        params.append(start)
    if end:
        clauses.append("date <= ?")
        params.append(end)
    return " AND ".join(clauses), params


def list_merchants(ledger, start_date: str | date | None = None, end_date: str | date | None = None) -> list[dict[str, object]]:
    """按商家汇总时间范围内的支出，最新消费日期优先。金额为正数分。"""
    start, end = _range(start_date, end_date)
    where, params = _conditions(start, end)
    with ledger._connection() as db:
        rows = db.execute(
            f"""SELECT trim(description) AS merchant, COUNT(*) AS transaction_count,
                       -SUM(amount_cents) AS total_spend_cents, MAX(date) AS latest_date
                  FROM transactions WHERE {where}
                 GROUP BY trim(description)
                 ORDER BY total_spend_cents DESC, merchant COLLATE NOCASE""",
            params,
        ).fetchall()
    return [
        {
            "merchant": str(row["merchant"]),
            "transaction_count": int(row["transaction_count"]),
            "total_cents": int(row["total_spend_cents"]),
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
    clauses = [where, "trim(description) = ?"]
    query_params = [*params, name]
    with ledger._connection() as db:
        summary = db.execute(
            f"""SELECT COUNT(*) AS transaction_count, -COALESCE(SUM(amount_cents), 0) AS total_spend_cents,
                       MAX(date) AS latest_date
                  FROM transactions WHERE {' AND '.join(clauses)}""",
            query_params,
        ).fetchone()
        trend_rows = db.execute(
            f"""SELECT substr(date, 1, 7) AS month, COUNT(*) AS transaction_count,
                       -SUM(amount_cents) AS total_spend_cents
                  FROM transactions WHERE {' AND '.join(clauses)}
                 GROUP BY substr(date, 1, 7) ORDER BY month""",
            query_params,
        ).fetchall()
        transaction_rows = db.execute(
            f"""SELECT id, date, description, amount_cents, category, kind
                  FROM transactions WHERE {' AND '.join(clauses)}
                 ORDER BY date DESC, id DESC""",
            query_params,
        ).fetchall()

    cents = int(summary["total_spend_cents"])
    transactions = [
        {
            "id": int(row["id"]),
            "date": str(row["date"]),
            "description": str(row["description"]),
            "amount_cents": int(row["amount_cents"]),
            "amount": int(row["amount_cents"]) / 100,
            "category": str(row["category"]),
            "kind": str(row["kind"]),
        }
        for row in transaction_rows
    ]
    return {
        "merchant": name,
        "start_date": start,
        "end_date": end,
        "transaction_count": int(summary["transaction_count"]),
        "total_cents": cents,
        "latest_date": summary["latest_date"],
        "trend": [
            {
                "month": str(row["month"]),
                "transaction_count": int(row["transaction_count"]),
                "total_spend_cents": int(row["total_spend_cents"]),
            }
            for row in trend_rows
        ],
        "transactions": transactions,
    }
