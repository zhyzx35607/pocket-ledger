"""基于真实交易和未付款固定账单计算月度余额预测。"""

from __future__ import annotations

import calendar
from datetime import date, datetime


def _month_range(month: str) -> tuple[date, date]:
    try:
        parsed = datetime.strptime(month, "%Y-%m").date()
    except (TypeError, ValueError) as exc:
        raise ValueError("月份格式应为 YYYY-MM") from exc
    if parsed.strftime("%Y-%m") != month:
        raise ValueError("月份格式应为 YYYY-MM")
    start = parsed.replace(day=1)
    end = parsed.replace(day=calendar.monthrange(parsed.year, parsed.month)[1])
    return start, end


def month_forecast(ledger, month: str) -> dict:
    """返回一个月的逐日余额与现金流事件，整个过程只读取账本数据。

    月初余额由账户期初余额和月首前所有已记录交易组成。月内交易按
    交易日期计入；未付款、未跳过的固定账单按计划日期计入。
    """
    start, end = _month_range(month)
    start_text, end_text = start.isoformat(), end.isoformat()

    with ledger._connect() as db:
        opening = db.execute(
            "SELECT COALESCE(SUM(opening_balance_cents), 0) FROM accounts"
        ).fetchone()[0]
        opening += db.execute(
            "SELECT COALESCE(SUM(amount_cents), 0) FROM transactions "
            "WHERE date < ? AND kind != 'refund_pending'",
            (start_text,),
        ).fetchone()[0]
        transactions = db.execute(
            """SELECT id, date, description, amount_cents, category, kind
                 FROM transactions WHERE date BETWEEN ? AND ? AND kind != 'refund_pending'
                 ORDER BY date, id""",
            (start_text, end_text),
        ).fetchall()

    events_by_date: dict[str, list[dict]] = {}
    for row in transactions:
        amount = int(row["amount_cents"])
        description = row["description"]
        event = {
            "date": row["date"],
            "amount_cents": amount,
            "kind": row["kind"],
            "source": "actual",
            "status": "actual",
            "label": description,
            "name": description,
            "description": description,
            "category": row["category"],
            "transaction_id": row["id"],
        }
        events_by_date.setdefault(row["date"], []).append(event)

    for occurrence in ledger.occurrences(start, end):
        due_date = occurrence["due_date"]
        if occurrence["status"] not in {"pending", "overdue"}:
            continue
        # occurrences() can include an older overdue item; a monthly forecast
        # only places planned cash flows on dates in the selected month.
        if not start_text <= due_date <= end_text:
            continue
        kind = occurrence["kind"]
        amount = int(occurrence["amount_cents"])
        if kind == "expense":
            amount = -amount
        name = occurrence["name"]
        event = {
            "date": due_date,
            "amount_cents": amount,
            "kind": kind,
            "source": "planned",
            "status": "planned",
            "label": name,
            "name": name,
            "description": name,
            "category": occurrence["category"],
            "bill_id": occurrence["bill_id"],
        }
        events_by_date.setdefault(due_date, []).append(event)

    opening_balance = int(opening)
    balance = opening_balance
    days: list[dict] = []
    all_events: list[dict] = []
    day = start
    while day <= end:
        day_text = day.isoformat()
        day_opening = balance
        events = events_by_date.get(day_text, [])
        # Actual rows were read in id order. Planned rows follow in bill ID order
        # as returned by occurrences(). Keep that order stable for CLI and UI.
        events.sort(key=lambda event: (event["source"] != "actual", event.get("transaction_id", event.get("bill_id", 0))))
        for event in events:
            balance += event["amount_cents"]
        days.append({
            "date": day_text,
            "opening_balance_cents": day_opening,
            "closing_balance_cents": balance,
            "net_change_cents": balance - day_opening,
            "events": events,
        })
        all_events.extend(events)
        day = date.fromordinal(day.toordinal() + 1)

    return {
        "month": month,
        "opening_balance_cents": opening_balance,
        "closing_balance_cents": balance,
        "days": days,
        "events": all_events,
    }


def forecast_months(ledger, start_month: str, months: int) -> list[dict]:
    """按月汇总逐月预测，并将每月期末余额承接到下月。"""
    if type(months) is not int or months <= 0:
        raise ValueError("月份数量必须为正整数")

    first_month, _ = _month_range(start_month)
    year, month_number = first_month.year, first_month.month
    opening_balance = None
    forecasts: list[dict] = []

    for index in range(months):
        month = f"{year:04d}-{month_number:02d}"
        forecast = month_forecast(ledger, month)
        if opening_balance is None:
            opening_balance = int(forecast["opening_balance_cents"])

        totals = {
            "actual_inflows_cents": 0,
            "actual_outflows_cents": 0,
            "planned_inflows_cents": 0,
            "planned_outflows_cents": 0,
        }
        for event in forecast["events"]:
            source = event["source"]
            amount = int(event["amount_cents"])
            if source == "actual":
                key = "actual_inflows_cents" if amount > 0 else "actual_outflows_cents"
            elif source == "planned":
                key = "planned_inflows_cents" if amount > 0 else "planned_outflows_cents"
            else:
                continue
            if amount < 0:
                amount = -amount
            totals[key] += amount

        closing_balance = (
            opening_balance
            + totals["actual_inflows_cents"]
            - totals["actual_outflows_cents"]
            + totals["planned_inflows_cents"]
            - totals["planned_outflows_cents"]
        )
        forecasts.append({
            "month": month,
            "opening_balance_cents": opening_balance,
            **totals,
            "closing_balance_cents": closing_balance,
        })
        opening_balance = closing_balance

        if index < months - 1:
            if month_number == 12:
                if year == 9999:
                    raise ValueError("预测月份超出支持范围")
                year += 1
                month_number = 1
            else:
                month_number += 1

    return forecasts
