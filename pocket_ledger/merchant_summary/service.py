"""按交易摘要（商家名称）汇总账本支出。"""

from __future__ import annotations

from datetime import date, datetime
import re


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


def _month(value: str | date) -> str:
    if isinstance(value, date):
        month = value.isoformat()[:7]
    else:
        month = str(value)
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise ValueError("月份格式应为 YYYY-MM")
    try:
        datetime.strptime(month, "%Y-%m")
    except ValueError as exc:
        raise ValueError("月份格式应为 YYYY-MM") from exc
    return month


def _payee_metrics(
    expense_cents: int = 0,
    refund_cents: int = 0,
    expense_count: int = 0,
    refund_count: int = 0,
) -> dict[str, int]:
    return {
        "expense_cents": expense_cents,
        "refund_cents": refund_cents,
        "net_cents": expense_cents - refund_cents,
        "expense_count": expense_count,
        "refund_count": refund_count,
    }


def monthly_payee_summary(ledger, month: str | date) -> dict[str, object]:
    """按支出月份与到账月份汇总收款方净支出，金额以整数分表示。"""
    selected_month = _month(month)
    with ledger._connection() as db:
        # Keep expense and refund totals on the same database snapshot.
        db.execute("BEGIN")
        expense_rows = db.execute(
            """SELECT trim(description) AS payee, -SUM(amount_cents) AS expense_cents,
                      COUNT(*) AS expense_count
                 FROM transactions
                WHERE kind = 'expense' AND amount_cents < 0
                  AND trim(description) <> '' AND substr(date, 1, 7) = ?
                GROUP BY trim(description) COLLATE BINARY""",
            (selected_month,),
        ).fetchall()
        refund_rows = db.execute(
            """SELECT trim(expense.description) AS payee,
                      SUM(refund.amount_cents) AS refund_cents, COUNT(*) AS refund_count
                 FROM transactions AS refund
                 JOIN refund_links AS link ON link.refund_id = refund.id
                 JOIN transactions AS expense ON expense.id = link.expense_id
                WHERE refund.kind = 'refund' AND expense.kind = 'expense'
                  AND refund.amount_cents > 0 AND expense.amount_cents < 0
                  AND trim(expense.description) <> ''
                  AND substr(refund.date, 1, 7) = ?
                GROUP BY trim(expense.description) COLLATE BINARY""",
            (selected_month,),
        ).fetchall()

    payees: dict[str, dict[str, int]] = {}
    for row in expense_rows:
        payees[str(row["payee"])] = _payee_metrics(
            expense_cents=int(row["expense_cents"]),
            expense_count=int(row["expense_count"]),
        )
    for row in refund_rows:
        payee = str(row["payee"])
        metrics = payees.setdefault(payee, _payee_metrics())
        metrics["refund_cents"] = int(row["refund_cents"])
        metrics["net_cents"] = metrics["expense_cents"] - metrics["refund_cents"]
        metrics["refund_count"] = int(row["refund_count"])

    rows = [{"payee": payee, **metrics} for payee, metrics in payees.items()]
    rows.sort(key=lambda row: (-int(row["net_cents"]), str(row["payee"]).casefold(), str(row["payee"])))
    return {"month": selected_month, "payees": rows}


def payee_detail(ledger, payee: str, month: str | date) -> dict[str, object]:
    """返回收款方指定支出月份和退款到账月份的关联交易明细。"""
    selected_month = _month(month)
    # SQLite trim() uses U+0020 by default, so normalize with the same rule.
    name = str(payee).strip(" ")
    if not name:
        raise ValueError("收款方不能为空")

    with ledger._connection() as db:
        db.execute("BEGIN")
        expense_rows = db.execute(
            """SELECT id, date, description, amount_cents, category, kind
                 FROM transactions
                WHERE kind = 'expense' AND amount_cents < 0
                  AND trim(description) = ? COLLATE BINARY
                  AND substr(date, 1, 7) = ?
                ORDER BY date DESC, id DESC""",
            (name, selected_month),
        ).fetchall()
        refund_rows = db.execute(
            """SELECT refund.id, refund.date, refund.description, refund.amount_cents,
                      refund.category, refund.kind, expense.id AS linked_expense_id
                 FROM transactions AS refund
                 JOIN refund_links AS link ON link.refund_id = refund.id
                 JOIN transactions AS expense ON expense.id = link.expense_id
                WHERE refund.kind = 'refund' AND refund.amount_cents > 0
                  AND expense.kind = 'expense' AND expense.amount_cents < 0
                  AND trim(expense.description) = ? COLLATE BINARY
                  AND substr(refund.date, 1, 7) = ?
                ORDER BY refund.date DESC, refund.id DESC""",
            (name, selected_month),
        ).fetchall()

    expenses = [
        {
            "id": int(row["id"]),
            "date": str(row["date"]),
            "description": str(row["description"]),
            "amount_cents": int(row["amount_cents"]),
            "category": str(row["category"]),
            "kind": str(row["kind"]),
        }
        for row in expense_rows
    ]
    refunds = [
        {
            "id": int(row["id"]),
            "date": str(row["date"]),
            "description": str(row["description"]),
            "amount_cents": int(row["amount_cents"]),
            "category": str(row["category"]),
            "kind": str(row["kind"]),
            "linked_expense_id": int(row["linked_expense_id"]),
        }
        for row in refund_rows
    ]
    expense_cents = -sum(int(row["amount_cents"]) for row in expenses)
    refund_cents = sum(int(row["amount_cents"]) for row in refunds)
    return {
        "month": selected_month,
        "payee": name,
        **_payee_metrics(expense_cents, refund_cents, len(expenses), len(refunds)),
        "expenses": expenses,
        "refunds": refunds,
    }
