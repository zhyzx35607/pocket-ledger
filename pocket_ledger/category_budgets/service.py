"""分类月预算及真实消费进度。"""

from __future__ import annotations

from pathlib import Path

from pocket_ledger.month_category_comparison.service import (
    category_transactions as _category_transactions,
)
from pocket_ledger.store import Ledger, _month


def _ledger(value: Ledger | str | Path) -> Ledger:
    return value if isinstance(value, Ledger) else Ledger(value)


def _validated_month(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("月份格式应为 YYYY-MM")
    return _month(value)


def _category(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("分类格式无效")
    category = value.strip()
    if not category:
        raise ValueError("分类不能为空")
    return category


def _budget_row(
    month: str,
    category: str,
    amount_cents: int,
    spent_cents: int,
    active: bool,
) -> dict[str, object]:
    if amount_cents <= 0:
        raise ValueError("预算金额必须大于 0")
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
        "active": active,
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


def monthly_progress(
    ledger_or_path: Ledger | str | Path,
    month: str,
    include_inactive: bool = False,
) -> list[dict[str, object]]:
    """返回指定月份已设预算分类的预算、净消费、剩余额度和状态。"""
    month = _validated_month(month)
    ledger = _ledger(ledger_or_path)
    spent_by_category = {
        str(item["category"]): int(item["net_expense_cents"])
        for item in ledger.summary(month)["categories"]
    }
    with ledger._connection() as db:
        active_filter = "" if include_inactive else " AND active = 1"
        rows = db.execute(
            "SELECT category, amount_cents, active FROM budgets "
            "WHERE month = ?" + active_filter + " ORDER BY category",
            (month,),
        ).fetchall()
    return [
        _budget_row(
            month,
            str(row["category"]),
            int(row["amount_cents"]),
            spent_by_category.get(str(row["category"]), 0),
            bool(row["active"]),
        )
        for row in rows
    ]


def monthly_overview(
    ledger_or_path: Ledger | str | Path, month: str
) -> list[dict[str, object]]:
    """返回启用预算分类及当月实际支出分类的精简预算概览。"""
    month = _validated_month(month)
    ledger = _ledger(ledger_or_path)
    spent_by_category = {
        str(item["category"]): int(item["net_expense_cents"])
        for item in ledger.summary(month)["categories"]
        if float(item["expenses"]) > 0
    }
    with ledger._connection() as db:
        budget_rows = db.execute(
            "SELECT category, amount_cents FROM budgets "
            "WHERE month = ? AND active = 1 ORDER BY category",
            (month,),
        ).fetchall()

    budget_by_category = {
        str(row["category"]): int(row["amount_cents"]) for row in budget_rows
    }
    categories = sorted(budget_by_category.keys() | spent_by_category.keys())
    overview = []
    for category in categories:
        spent_cents = spent_by_category.get(category, 0)
        budget_cents = budget_by_category.get(category)
        if budget_cents is None:
            overview.append(
                {
                    "category": category,
                    "budget_cents": None,
                    "spent_cents": spent_cents,
                    "remaining_cents": None,
                    "progress": None,
                    "over_budget": None,
                    "status": "未设置预算",
                }
            )
            continue

        progress_row = _budget_row(month, category, budget_cents, spent_cents, True)
        overview.append(
            {
                "category": category,
                "budget_cents": budget_cents,
                "spent_cents": spent_cents,
                "remaining_cents": int(progress_row["remaining_cents"]),
                "progress": float(progress_row["progress"]),
                "over_budget": bool(progress_row["over_budget"]),
                "status": str(progress_row["status"]),
            }
        )
    return overview


def category_transactions(
    ledger_or_path: Ledger | str | Path,
    month: str,
    category: str,
) -> list[dict[str, object]]:
    """返回预算分类在原消费月中的交易净贡献明细。

    拆分支出按分类单独统计，已到账退款归回原支出月份并逐笔列出；待退款
    不计入抵扣。每行 ``amount_cents`` 是该笔交易对分类预算的净贡献。
    """
    month = _validated_month(month)
    category = _category(category)
    transactions = _category_transactions(_ledger(ledger_or_path), month, category)
    return [
        {
            key: value
            for key, value in transaction.items()
            if key not in {"currency", "note"}
        }
        | {
            "refunds": [
                {
                    key: value
                    for key, value in refund.items()
                    if key not in {"currency", "note"}
                }
                for refund in transaction["refunds"]
            ]
        }
        for transaction in transactions
    ]


def copy_previous_month(
    ledger_or_path: Ledger | str | Path,
    target_month: str,
) -> dict[str, int]:
    """将上月启用的预算复制到目标月，不覆盖目标月已有预算。"""
    target_month = _validated_month(target_month)
    year, month_number = int(target_month[:4]), int(target_month[5:7])
    if month_number == 1:
        year -= 1
        month_number = 12
    else:
        month_number -= 1
    source_month = f"{year:04d}-{month_number:02d}"
    ledger = _ledger(ledger_or_path)
    with ledger._connection() as db:
        source_rows = db.execute(
            "SELECT category, amount_cents FROM budgets "
            "WHERE month = ? AND active = 1 ORDER BY category",
            (source_month,),
        ).fetchall()
        copied = 0
        for row in source_rows:
            cursor = db.execute(
                "INSERT OR IGNORE INTO budgets(month, category, amount_cents, active) "
                "VALUES (?, ?, ?, 1)",
                (target_month, row["category"], row["amount_cents"]),
            )
            copied += cursor.rowcount > 0
    return {"copied": copied, "skipped": len(source_rows) - copied}


def save_budget(
    ledger_or_path: Ledger | str | Path,
    month: str,
    category: str,
    amount: object,
) -> dict[str, object]:
    """新增或更新分类月预算，并返回该分类按真实交易计算的当前进度。"""
    month = _validated_month(month)
    category = _category(category)
    ledger = _ledger(ledger_or_path)
    ledger.set_budget(month, category, amount)
    return next(
        item
        for item in monthly_progress(ledger, month, include_inactive=True)
        if item["category"] == category
    )


def delete_budget(ledger_or_path: Ledger | str | Path, month: str, category: str) -> bool:
    """删除指定分类的月预算，返回是否删除了一行。"""
    month = _validated_month(month)
    category = _category(category)
    ledger = _ledger(ledger_or_path)
    with ledger._connection() as db:
        cursor = db.execute(
            "DELETE FROM budgets WHERE month = ? AND category = ?",
            (month, category),
        )
    return cursor.rowcount > 0


def set_budget_active(
    ledger_or_path: Ledger | str | Path,
    month: str,
    category: str,
    active: bool,
) -> bool:
    """设置指定分类月预算的启用状态，返回是否匹配到预算记录。"""
    month = _validated_month(month)
    category = _category(category)
    if not isinstance(active, bool):
        raise ValueError("预算状态无效")
    ledger = _ledger(ledger_or_path)
    with ledger._connection() as db:
        cursor = db.execute(
            "UPDATE budgets SET active = ? WHERE month = ? AND category = ?",
            (1 if active else 0, month, category),
        )
    return cursor.rowcount > 0
