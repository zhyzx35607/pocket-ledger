"""基于现有账本数据管理分类月预算。"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from pocket_ledger.store import Ledger, _month


def _ledger(value: Ledger | str | Path) -> Ledger:
    return value if isinstance(value, Ledger) else Ledger(value)


def _cents(value: object) -> int:
    return int(Decimal(str(value)) * 100)


def monthly_progress(ledger_or_path: Ledger | str | Path, month: str) -> list[dict[str, object]]:
    """返回指定月份已设预算分类的预算、已用、剩余和使用比例。"""
    month = _month(month)
    ledger = _ledger(ledger_or_path)
    spent_by_category = {
        item["category"]: int(item["net_expense_cents"])
        for item in ledger.summary(month)["categories"]
    }
    result = []
    for item in ledger.budgets(month):
        amount_cents = _cents(item["amount"])
        spent_cents = spent_by_category.get(item["category"], 0)
        result.append({
            "month": month,
            "category": item["category"],
            "amount_cents": amount_cents,
            "spent_cents": spent_cents,
            "remaining_cents": amount_cents - spent_cents,
            "amount": amount_cents / 100,
            "spent": spent_cents / 100,
            "remaining": (amount_cents - spent_cents) / 100,
            "progress": spent_cents / amount_cents,
        })
    return result


def save_budget(ledger_or_path: Ledger | str | Path, month: str, category: str, amount: object) -> dict[str, object]:
    """新增或更新分类月预算，并返回保存后的进度。"""
    ledger = _ledger(ledger_or_path)
    ledger.set_budget(month, category, amount)
    normalized_category = category.strip()
    return next(item for item in monthly_progress(ledger, month) if item["category"] == normalized_category)


def delete_budget(ledger_or_path: Ledger | str | Path, month: str, category: str) -> bool:
    """删除指定分类的月预算，返回是否确实删除了一行。"""
    month = _month(month)
    category = category.strip()
    if not category:
        raise ValueError("分类不能为空")
    ledger = _ledger(ledger_or_path)
    with ledger._connection() as db:
        cursor = db.execute(
            "DELETE FROM budgets WHERE month = ? AND category = ?",
            (month, category),
        )
    return cursor.rowcount > 0
