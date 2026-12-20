"""按原消费月比较分类净支出，并返回分类交易贡献明细。"""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from typing import Any

from pocket_ledger.refund_links import calculate_summary
from pocket_ledger.store import Ledger, _month


def _previous_month(month: str) -> str:
    year, month_number = map(int, month.split("-"))
    return (date(year, month_number, 1) - timedelta(days=1)).strftime("%Y-%m")


def _date_range(month: str, period: str, as_of: date) -> tuple[str, str]:
    year, month_number = map(int, month.split("-"))
    last_day = calendar.monthrange(year, month_number)[1]
    end_day = last_day if period == "full_month" else min(as_of.day, last_day)
    return date(year, month_number, 1).isoformat(), date(year, month_number, end_day).isoformat()


def _money(cents: int) -> float:
    return cents / 100


def _period_summary(
    ledger: Ledger,
    month: str,
    start_date: str,
    end_date: str,
) -> dict[str, Any]:
    with ledger._connection() as db:
        transactions, links = ledger._refund_state(db)
        split_rows = [
            dict(row)
            for row in db.execute(
                "SELECT transaction_id, category, amount_cents FROM splits "
                "ORDER BY position, id"
            )
        ]
        allocations = [
            dict(row)
            for row in db.execute(
                "SELECT refund_id, category, amount_cents FROM refund_allocations "
                "ORDER BY position, id"
            )
        ]

    period_transactions = [
        item for item in transactions if start_date <= str(item["date"]) <= end_date
    ]
    selected_expenses = [item for item in period_transactions if item.get("kind") == "expense"]
    selected_expense_ids = {str(item["id"]) for item in selected_expenses}
    by_id = {str(item["id"]): item for item in transactions}
    selected_links = [
        link
        for link in links
        if str(link["expense_id"]) in selected_expense_ids
        and str(link["refund_id"]) in by_id
        and by_id[str(link["refund_id"])].get("kind") in {"refund", "refund_pending"}
    ]
    refund_ids = {str(link["refund_id"]) for link in selected_links}
    linked_refunds = [by_id[refund_id] for refund_id in refund_ids]
    selected_transactions = [*selected_expenses, *linked_refunds]
    selected_splits = [
        split for split in split_rows if str(split["transaction_id"]) in selected_expense_ids
    ]
    selected_allocations = [
        allocation for allocation in allocations if str(allocation["refund_id"]) in refund_ids
    ]
    consumption = calculate_summary(
        selected_transactions,
        selected_links,
        month,
        selected_splits,
        selected_allocations,
    )

    income_by_category: dict[str, int] = {}
    income_cents = 0
    refund_cents = 0
    expense_cents = 0
    for item in period_transactions:
        amount_cents = int(item["amount_cents"])
        kind = item.get("kind")
        if kind == "income":
            income_cents += amount_cents
            category = str(item.get("category") or "未分类")
            income_by_category[category] = income_by_category.get(category, 0) + amount_cents
        elif kind == "refund":
            refund_cents += amount_cents
        elif kind == "expense":
            expense_cents += amount_cents

    category_data: dict[str, dict[str, int]] = {
        category: {
            "income_cents": amount_cents,
            "gross_expense_cents": 0,
            "refund_cents": 0,
            "pending_refund_cents": 0,
            "net_expense_cents": 0,
        }
        for category, amount_cents in income_by_category.items()
    }
    for item in consumption["categories"]:
        category = str(item["category"])
        category_data[category] = {
            "income_cents": category_data.get(category, {}).get("income_cents", 0),
            "gross_expense_cents": int(item["gross_expense_cents"]),
            "refund_cents": int(item["refund_cents"]),
            "pending_refund_cents": int(item["pending_refund_cents"]),
            "net_expense_cents": int(item["net_expense_cents"]),
        }
    net_cents = income_cents + refund_cents - expense_cents
    return {
        "month": month,
        "income": _money(income_cents),
        "expenses": _money(expense_cents),
        "refunds": _money(refund_cents),
        "net": _money(net_cents),
        "cashflow": {
            "income_cents": income_cents,
            "refund_cents": refund_cents,
            "expense_cents": expense_cents,
            "net_cents": net_cents,
        },
        "consumption": consumption["consumption"],
        "categories": [
            {
                "category": category,
                "income": _money(values["income_cents"]),
                "expenses": _money(values["gross_expense_cents"]),
                "refund_cents": values["refund_cents"],
                "pending_refund_cents": values["pending_refund_cents"],
                "net_expense_cents": values["net_expense_cents"],
            }
            for category, values in sorted(category_data.items())
        ],
    }


def compare_months(
    ledger: Ledger,
    month: str,
    base_month: str | None = None,
    period: str = "full_month",
    as_of: date | str | None = None,
) -> dict[str, Any]:
    """比较指定月份和基准月份的净支出，金额单位为整数分。

    ``month`` 是对比月，``base_month`` 是基准月。省略基准月时使用
    对比月的上一个自然月。``period`` 支持 ``full_month`` 和 ``same_period``；
    后者按 ``as_of`` 的日号截取两个月。分类按净支出差额降序排列，增加的分类优先。
    """
    month = _month(month)
    base_month = (
        _month(base_month) if base_month is not None else _previous_month(month)
    )
    if period not in {"same_period", "full_month"}:
        raise ValueError("比较范围须为 same_period 或 full_month")
    if as_of is None:
        as_of_date = date.today()
    elif isinstance(as_of, date):
        as_of_date = as_of
    elif isinstance(as_of, str):
        try:
            as_of_date = date.fromisoformat(as_of)
        except ValueError as exc:
            raise ValueError("截至日期须采用有效的 YYYY-MM-DD 格式") from exc
        if as_of_date.isoformat() != as_of:
            raise ValueError("截至日期须采用 YYYY-MM-DD 格式")
    else:
        raise ValueError("截至日期须为 date 或 YYYY-MM-DD")

    start_date, end_date = _date_range(month, period, as_of_date)
    base_start_date, base_end_date = _date_range(base_month, period, as_of_date)
    if period == "full_month":
        summary = ledger.summary(month)
        base_summary = ledger.summary(base_month)
    else:
        summary = _period_summary(ledger, month, start_date, end_date)
        base_summary = _period_summary(ledger, base_month, base_start_date, base_end_date)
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
        "period": period,
        "start_date": start_date,
        "end_date": end_date,
        "base_start_date": base_start_date,
        "base_end_date": base_end_date,
        "total_cents": current_total_cents,
        "base_total_cents": base_total_cents,
        "delta_cents": current_total_cents - base_total_cents,
        "summary": summary,
        "base_summary": base_summary,
        "categories": categories,
    }


def category_transactions(
    ledger: Ledger,
    month: str,
    category: str,
    start_date: str | date | None = None,
    end_date: str | date | None = None,
) -> list[dict[str, Any]]:
    """列出原消费月中归属某分类的源支出贡献和已到账退款分配。

    拆分支出会按分类生成多行。同一笔支出的退款仍归回原消费月，退款明细
    保留实际到账日期。每行 ``amount_cents`` 是该笔支出的分类净贡献，
    所有行相加等于月度分类摘要的 ``net_expense_cents``。
    """
    month = _month(month)
    start_date = start_date.isoformat() if isinstance(start_date, date) else start_date
    end_date = end_date.isoformat() if isinstance(end_date, date) else end_date
    category = category.strip() if isinstance(category, str) else ""
    if not category:
        raise ValueError("分类不能为空")

    with ledger._connection() as db:
        transactions, links = ledger._refund_state(db)
        expense_ids = {
            str(item["id"])
            for item in transactions
            if item.get("kind") == "expense"
            and str(item.get("date", ""))[:7] == month
            and (start_date is None or str(item.get("date", "")) >= start_date)
            and (end_date is None or str(item.get("date", "")) <= end_date)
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
                "category": category,
                "gross_expense_cents": gross_cents,
                "refund_cents": refund_cents,
                "amount_cents": gross_cents - refund_cents,
                "refunds": refund_details,
            }
        )
    return results


__all__ = ["category_transactions", "compare_months"]
