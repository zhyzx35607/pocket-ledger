"""按实际交易生成月历数据、日期明细和逐日 CSV。"""

from __future__ import annotations

import calendar
import csv
import io
from datetime import date
from typing import Any

from pocket_ledger.refund_links import calculate_summary
from pocket_ledger.store import Ledger, _month


def _iso_date(value: str) -> date:
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("日期格式应为 YYYY-MM-DD") from exc
    if parsed.isoformat() != value:
        raise ValueError("日期格式应为 YYYY-MM-DD")
    return parsed


def _load_month(
    ledger: Ledger, month: str
) -> tuple[
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
]:
    """读取主账本交易、退款关联和拆分，预计账单不参与实际消费。"""
    with ledger._connection() as db:
        transactions, links = ledger._refund_state(db)
        splits = [
            dict(row)
            for row in db.execute(
                """SELECT s.transaction_id, s.category, s.amount_cents
                   FROM splits s JOIN transactions t ON t.id = s.transaction_id
                   WHERE t.kind = 'expense' AND substr(t.date, 1, 7) = ?
                   ORDER BY s.position, s.id""",
                (month,),
            )
        ]
        allocations = [
            dict(row)
            for row in db.execute(
                "SELECT refund_id, category, amount_cents FROM refund_allocations "
                "ORDER BY position, id"
            )
        ]
    return transactions, links, splits, allocations


def month_data(ledger: Ledger, month: str) -> dict[str, Any]:
    """返回月历逐日金额及现有月度概览。

    日净消费按照现有月度消费口径计算：拆分行只用于分类金额分配，
    不会重复计为交易；已关联退款回到原支出日期。到账日退款单独统计。
    """
    month = _month(month)
    year, month_number = map(int, month.split("-"))
    transactions, links, splits, allocations = _load_month(ledger, month)
    by_id = {str(item["id"]): item for item in transactions}
    expense_ids_by_date: dict[str, set[str]] = {}
    raw_by_date: dict[str, list[dict[str, Any]]] = {}
    for item in transactions:
        when = str(item["date"])
        if when[:7] != month:
            continue
        raw_by_date.setdefault(when, []).append(item)
        if item["kind"] == "expense":
            expense_ids_by_date.setdefault(when, set()).add(str(item["id"]))

    refund_ids_by_expense: dict[str, set[str]] = {}
    for link in links:
        refund_ids_by_expense.setdefault(str(link["expense_id"]), set()).add(str(link["refund_id"]))

    days: list[dict[str, Any]] = []
    for day_number in range(1, calendar.monthrange(year, month_number)[1] + 1):
        when = date(year, month_number, day_number).isoformat()
        raw_day = raw_by_date.get(when, [])
        expense_ids = expense_ids_by_date.get(when, set())

        # 净消费统计需要原支出和所有关联退款，即使退款发生在别的月份。
        relevant_ids = set(expense_ids)
        for expense_id in expense_ids:
            relevant_ids.update(refund_ids_by_expense.get(expense_id, set()))
        day_transactions = [by_id[transaction_id] for transaction_id in relevant_ids if transaction_id in by_id]
        day_splits = [split for split in splits if str(split["transaction_id"]) in expense_ids]
        consumption = calculate_summary(
            day_transactions, links, month, day_splits, allocations
        )["consumption"]

        gross_expense_cents = int(consumption["gross_expense_cents"])
        refund_cents = int(consumption["refund_cents"])
        income_cents = sum(int(item["amount_cents"]) for item in raw_day if item["kind"] == "income")
        refund_received_cents = sum(int(item["amount_cents"]) for item in raw_day if item["kind"] == "refund")
        days.append({
            "date": when,
            "gross_expense_cents": gross_expense_cents,
            "refund_cents": refund_cents,
            "expense_cents": gross_expense_cents - refund_cents,
            "income_cents": income_cents,
            "refund_received_cents": refund_received_cents,
            "net_cents": income_cents + refund_received_cents - gross_expense_cents,
            "transaction_count": len(raw_day),
        })

    return {"month": month, "days": days, "summary": ledger.summary(month)}


def transactions_for_date(ledger: Ledger, transaction_date: str) -> list[dict[str, Any]]:
    """返回指定日期的原始交易，拆分不会成为额外列表项。"""
    when = _iso_date(transaction_date)
    return [item for item in ledger.transactions(month=when.strftime("%Y-%m")) if item["date"] == when.isoformat()]


def _money(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    whole, fraction = divmod(abs(cents), 100)
    return f"{sign}{whole}.{fraction:02d}"


def export_month_csv(ledger: Ledger, month: str) -> str:
    """导出全月逐日汇总；无交易日期也以零值保留，使用 Excel 友好的 UTF-8 BOM。"""
    data = month_data(ledger, month)
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["日期", "总支出", "已关联退款", "实际消费", "收入", "到账退款", "净额", "交易笔数"])
    for item in data["days"]:
        writer.writerow([
            item["date"],
            _money(item["gross_expense_cents"]),
            _money(item["refund_cents"]),
            _money(item["expense_cents"]),
            _money(item["income_cents"]),
            _money(item["refund_received_cents"]),
            _money(item["net_cents"]),
            item["transaction_count"],
        ])
    return "\ufeff" + output.getvalue()


__all__ = ["export_month_csv", "month_data", "transactions_for_date"]
