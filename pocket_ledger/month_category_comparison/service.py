"""按原消费月比较分类净支出，并返回分类交易贡献明细。"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from pocket_ledger.refund_links import calculate_summary
from pocket_ledger.store import Ledger, _currency, _month


def _previous_month(month: str) -> str:
    year, month_number = map(int, month.split("-"))
    return (date(year, month_number, 1) - timedelta(days=1)).strftime("%Y-%m")


def compare_months(
    ledger: Ledger, month: str, base_month: str | None = None, *, currency: str = "CNY"
) -> dict[str, Any]:
    """比较指定月份和基准月份的净支出，金额单位为整数分。

    ``month`` 是对比月，``base_month`` 是基准月。省略基准月时使用
    对比月的上一个自然月。分类按净支出差额降序排列，增加的分类优先。
    只比较 ``currency`` 指定的币种，不做汇率换算，默认使用 CNY。
    """
    month = _month(month)
    base_month = (
        _month(base_month) if base_month is not None else _previous_month(month)
    )
    currency = _currency(currency)
    summary = ledger.summary(month, currency=currency)
    base_summary = ledger.summary(base_month, currency=currency)
    with ledger._connection() as db:
        currencies = sorted(
            {"CNY", currency}
            | {
                str(row["currency"])
                for row in db.execute("SELECT DISTINCT currency FROM transactions")
            }
        )
    current_total_cents = int(summary["consumption"]["net_expense_cents"])
    base_total_cents = int(base_summary["consumption"]["net_expense_cents"])
    current_by_category = {
        str(item["category"]): int(item["net_expense_cents"])
        for item in summary["categories"]
    }
    base_by_category = {
        str(item["category"]): int(item["net_expense_cents"])
        for item in base_summary["categories"]
    }

    categories = []
    for category in current_by_category.keys() | base_by_category.keys():
        current_cents = current_by_category.get(category, 0)
        base_cents = base_by_category.get(category, 0)
        if current_cents == 0 and base_cents == 0:
            continue
        delta_cents = current_cents - base_cents
        change_percent = delta_cents * 100 / base_cents if base_cents else None
        categories.append(
            {
                "category": category,
                "current_cents": current_cents,
                "base_cents": base_cents,
                "delta_cents": delta_cents,
                "change_percent": change_percent,
            }
        )
    categories.sort(key=lambda item: (-item["delta_cents"], item["category"]))

    return {
        "month": month,
        "base_month": base_month,
        "currency": currency,
        "currencies": currencies,
        "total_cents": current_total_cents,
        "base_total_cents": base_total_cents,
        "delta_cents": current_total_cents - base_total_cents,
        "summary": summary,
        "base_summary": base_summary,
        "categories": categories,
    }


def category_transactions(
    ledger: Ledger, month: str, category: str, *, currency: str = "CNY"
) -> list[dict[str, Any]]:
    """列出原消费月中归属某分类的源支出贡献和已到账退款分配。

    拆分支出会按分类生成多行。同一笔支出的退款仍归回原消费月，退款明细
    保留实际到账日期。每行 ``amount_cents`` 是该笔支出的分类净贡献，
    只包含 ``currency`` 指定的币种，默认使用 CNY；所有行相加等于
    同币种月度分类摘要的 ``net_expense_cents``。
    """
    month = _month(month)
    category = category.strip() if isinstance(category, str) else ""
    if not category:
        raise ValueError("分类不能为空")
    currency = _currency(currency)

    with ledger._connection() as db:
        transactions, links = ledger._refund_state(db)
        transactions = [
            item for item in transactions if item["currency"] == currency
        ]
        transaction_ids = {str(item["id"]) for item in transactions}
        links = [
            item for item in links
            if str(item["refund_id"]) in transaction_ids
            and str(item["expense_id"]) in transaction_ids
        ]
        expense_ids = {
            str(item["id"])
            for item in transactions
            if item.get("kind") == "expense" and str(item.get("date", ""))[:7] == month
        }
        splits = (
            [
                dict(row)
                for row in db.execute(
                    "SELECT transaction_id, category, amount_cents FROM splits "
                    "WHERE transaction_id IN ("
                    + ",".join("?" for _ in expense_ids)
                    + ") ORDER BY position, id",
                    tuple(sorted(int(expense_id) for expense_id in expense_ids)),
                )
            ]
            if expense_ids
            else []
        )
        allocations = [
            dict(row)
            for row in db.execute(
                "SELECT refund_id, category, amount_cents FROM refund_allocations "
                "ORDER BY position, id"
            )
            if str(row["refund_id"]) in transaction_ids
        ]

    by_id = {str(item["id"]): item for item in transactions}
    refunds_by_expense: dict[str, list[dict[str, Any]]] = {}
    for link in links:
        expense_id = str(link["expense_id"])
        refund = by_id.get(str(link["refund_id"]))
        if expense_id in expense_ids and refund and refund.get("kind") == "refund":
            refunds_by_expense.setdefault(expense_id, []).append(dict(refund))

    splits_by_expense: dict[str, list[dict[str, Any]]] = {}
    for split in splits:
        splits_by_expense.setdefault(str(split["transaction_id"]), []).append(split)
    allocations_by_refund: dict[str, list[dict[str, Any]]] = {}
    for allocation in allocations:
        allocations_by_refund.setdefault(str(allocation["refund_id"]), []).append(
            allocation
        )

    results: list[dict[str, Any]] = []
    expenses = sorted(
        (by_id[expense_id] for expense_id in expense_ids),
        key=lambda item: (str(item["date"]), int(item["id"])),
    )
    for expense in expenses:
        expense_id = str(expense["id"])
        refund_transactions = sorted(
            refunds_by_expense.get(expense_id, []),
            key=lambda item: (str(item["date"]), str(item["id"])),
        )
        refund_by_category: dict[str, int] = {}
        refund_details: list[dict[str, Any]] = []
        prior_refund_by_category: dict[str, int] = {}
        for index, refund in enumerate(refund_transactions):
            prefix = refund_transactions[: index + 1]
            prefix_ids = {str(item["id"]) for item in prefix}
            refund_summary = calculate_summary(
                [expense, *prefix],
                [link for link in links if str(link["refund_id"]) in prefix_ids],
                month,
                splits_by_expense.get(expense_id, []),
                [
                    allocation
                    for refund_id in prefix_ids
                    for allocation in allocations_by_refund.get(refund_id, [])
                ],
            )
            current_refund_by_category = {
                str(item["category"]): int(item["refund_cents"])
                for item in refund_summary["categories"]
            }
            for refund_category, cents in current_refund_by_category.items():
                allocated_cents = cents - prior_refund_by_category.get(
                    refund_category, 0
                )
                if allocated_cents:
                    refund_by_category[refund_category] = (
                        refund_by_category.get(refund_category, 0) + allocated_cents
                    )
                    if refund_category == category:
                        refund_details.append(
                            {
                                "id": int(refund["id"]),
                                "date": str(refund["date"]),
                                "description": str(refund["description"]),
                                "currency": str(refund["currency"]),
                                "amount_cents": allocated_cents,
                            }
                        )
            prior_refund_by_category = current_refund_by_category

        category_summary = calculate_summary(
            [expense, *refund_transactions],
            [link for link in links if str(link["expense_id"]) == expense_id],
            month,
            splits_by_expense.get(expense_id, []),
            [
                allocation
                for refund in refund_transactions
                for allocation in allocations_by_refund.get(str(refund["id"]), [])
            ],
        )
        category_totals = {
            str(item["category"]): item for item in category_summary["categories"]
        }
        item = category_totals.get(category)
        if item is None:
            continue
        gross_cents = int(item["gross_expense_cents"])
        refund_cents = int(item["refund_cents"])
        results.append(
            {
                "id": int(expense["id"]),
                "date": str(expense["date"]),
                "description": str(expense["description"]),
                "note": str(expense["note"]),
                "category": category,
                "currency": str(expense["currency"]),
                "gross_expense_cents": gross_cents,
                "refund_cents": refund_cents,
                "amount_cents": gross_cents - refund_cents,
                "refunds": refund_details,
            }
        )
    return results


__all__ = ["category_transactions", "compare_months"]
