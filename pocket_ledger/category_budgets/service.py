"""分类月预算及真实消费进度。"""

from __future__ import annotations

from pathlib import Path

from pocket_ledger.store import Ledger, _month


def _ledger(value: Ledger | str | Path) -> Ledger:
    return value if isinstance(value, Ledger) else Ledger(value)


def _budget_row(month: str, category: str, amount_cents: int, spent_cents: int) -> dict[str, object]:
    remaining_cents = amount_cents - spent_cents
    progress = spent_cents / amount_cents
    over_budget = remaining_cents < 0
    if over_budget:
        status = f"超支 {abs(remaining_cents) / 100:,.2f} 元"
    else:
        status = f"剩余 {remaining_cents / 100:,.2f} 元"
    return {
        "month": month,
        "category": category,
        "amount_cents": amount_cents,
        "spent_cents": spent_cents,
        "remaining_cents": remaining_cents,
        "amount": amount_cents / 100,
        "spent": spent_cents / 100,
        "remaining": remaining_cents / 100,
        "progress": progress,
        "over_budget": over_budget,
        "near_budget": not over_budget and progress >= 0.8,
        "status": status,
    }


def monthly_progress(ledger_or_path: Ledger | str | Path, month: str) -> list[dict[str, object]]:
    """返回指定月份已设预算分类的预算、净消费、剩余额度和状态。"""
    month = _month(month)
    ledger = _ledger(ledger_or_path)
    spent_by_category = {
        str(item["category"]): int(item["net_expense_cents"])
        for item in ledger.summary(month)["categories"]
    }
    with ledger._connection() as db:
        rows = db.execute(
            "SELECT category, amount_cents FROM budgets WHERE month = ? ORDER BY category",
            (month,),
        ).fetchall()
    return [
        _budget_row(
            month,
            str(row["category"]),
            int(row["amount_cents"]),
            spent_by_category.get(str(row["category"]), 0),
        )
        for row in rows
    ]


def save_budget(
    ledger_or_path: Ledger | str | Path,
    month: str,
    category: str,
    amount: object,
) -> dict[str, object]:
    """新增或更新分类月预算，并返回该分类按真实交易计算的当前进度。"""
    month = _month(month)
    category = str(category or "").strip()
    if not category:
        raise ValueError("分类不能为空")
    ledger = _ledger(ledger_or_path)
    ledger.set_budget(month, category, amount)
    return next(item for item in monthly_progress(ledger, month) if item["category"] == category)


def delete_budget(ledger_or_path: Ledger | str | Path, month: str, category: str) -> bool:
    """删除指定分类的月预算，返回是否删除了一行。"""
    month = _month(month)
    category = str(category or "").strip()
    if not category:
        raise ValueError("分类不能为空")
    ledger = _ledger(ledger_or_path)
    with ledger._connection() as db:
        cursor = db.execute(
            "DELETE FROM budgets WHERE month = ? AND category = ?",
            (month, category),
        )
    return cursor.rowcount > 0
