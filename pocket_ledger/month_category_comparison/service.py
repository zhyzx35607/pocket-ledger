"""按原消费月比较分类净支出，并返回分类交易贡献明细。"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from pocket_ledger.refund_links import calculate_summary
from pocket_ledger.store import Ledger, _month


def _previous_month(month: str) -> str:
    year, month_number = map(int, month.split("-"))
    return (date(year, month_number, 1) - timedelta(days=1)).strftime("%Y-%m")


def _single_currency(currencies: set[str], scope: str) -> str | None:
    if len(currencies) > 1:
        currency_names = "、".join(sorted(currencies))
        raise ValueError(
            f"{scope}包含多种币种（{currency_names}），无法直接合计。"
            "请使用单一币种账本进行比较"
        )
    return next(iter(currencies), None)


def compare_months(
    ledger: Ledger, month: str, base_month: str | None = None
) -> dict[str, Any]:
    """比较指定月份和基准月份的净支出，金额单位为整数分。

    ``month`` 是对比月，``base_month`` 是基准月。省略基准月时使用
    对比月的上一个自然月。分类按净支出差额降序排列，增加的分类优先。
    所选月份的源支出及其已到账关联退款必须使用同一币种，全额退款的支出也参与币种检查。
    """
    month = _month(month)
    base_month = (
        _month(base_month) if base_month is not None else _previous_month(month)
    )
    with ledger._connection() as db:
        currencies = {
            str(row["currency"])
            for row in db.execute(
                """WITH expenses AS (
                       SELECT id, currency FROM transactions
                       WHERE kind = 'expense' AND (date LIKE ? OR date LIKE ?)
                   )
                   SELECT currency FROM expenses
                   UNION
                   SELECT refund.currency FROM expenses
                   JOIN refund_links link ON link.expense_id = expenses.id
                   JOIN transactions refund ON refund.id = link.refund_id
                   WHERE refund.kind = 'refund'""",
                (month + "-%", base_month + "-%"),
            )
        }
    currency = _single_currency(currencies, "所选月份的支出")
    summary = ledger.summary(month)
    base_summary = ledger.summary(base_month)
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
    today = date.today().isoformat()

    return {
        "month": month,
        "base_month": base_month,
        "currency": currency,
        "as_of_date": today if month == today[:7] else None,
        "base_as_of_date": today if base_month == today[:7] else None,
        "total_cents": current_total_cents,
        "base_total_cents": base_total_cents,
        "delta_cents": current_total_cents - base_total_cents,
        "summary": summary,
        "base_summary": base_summary,
        "categories": categories,
    }


def compare_spending_change(
    ledger: Ledger, as_of: str | date | None = None
) -> dict[str, Any]:
    """按币种比较本月截至指定日期与上月同期的分类净支出。

    日期范围包含首尾，上月没有对应日期时截断到月末。退款沿用账本的原消费
    归属口径：全部已到账关联退款抵扣原支出，不按截至日期截断退款到账时间。
    待退款、未关联退款、收入和转账不抵扣净支出，也不进行跨币种换算。
    """
    if as_of is None:
        comparison_date = date.today()
    elif isinstance(as_of, date):
        comparison_date = date(as_of.year, as_of.month, as_of.day)
    else:
        try:
            comparison_date = date.fromisoformat(as_of)
        except (TypeError, ValueError):
            raise ValueError("截至日期必须是有效的 YYYY-MM-DD 日期") from None
        if comparison_date.isoformat() != as_of:
            raise ValueError("截至日期必须是有效的 YYYY-MM-DD 日期")

    current_start = comparison_date.replace(day=1)
    try:
        previous_month_end = current_start - timedelta(days=1)
    except OverflowError:
        raise ValueError("截至日期所在月份没有可比较的上月") from None
    base_start = previous_month_end.replace(day=1)
    base_end = previous_month_end.replace(
        day=min(comparison_date.day, previous_month_end.day)
    )
    current_start_text = current_start.isoformat()
    current_end_text = comparison_date.isoformat()
    base_start_text = base_start.isoformat()
    base_end_text = base_end.isoformat()

    with ledger._connection() as db:
        transactions, links = ledger._refund_state(db)
        transaction_currencies = {
            str(row["id"]): str(row["currency"])
            for row in db.execute("SELECT id, currency FROM transactions")
        }
        splits = [
            dict(row)
            for row in db.execute(
                "SELECT s.transaction_id, s.category, s.amount_cents FROM splits s "
                "JOIN transactions t ON t.id = s.transaction_id "
                "WHERE t.kind = 'expense' ORDER BY s.position, s.id"
            )
        ]
        allocations = [
            dict(row)
            for row in db.execute(
                "SELECT refund_id, category, amount_cents FROM refund_allocations "
                "ORDER BY position, id"
            )
        ]

    by_id = {str(item["id"]): item for item in transactions}
    expense_ids = {
        str(item["id"])
        for item in transactions
        if item.get("kind") == "expense"
        and (
            current_start_text <= str(item["date"]) <= current_end_text
            or base_start_text <= str(item["date"]) <= base_end_text
        )
    }
    selected_links = [
        link for link in links if str(link["expense_id"]) in expense_ids
    ]
    for link in selected_links:
        refund_id = str(link["refund_id"])
        expense_id = str(link["expense_id"])
        refund = by_id.get(refund_id)
        if (
            refund
            and refund.get("kind") == "refund"
            and transaction_currencies[refund_id]
            != transaction_currencies[expense_id]
        ):
            currency_names = "、".join(
                sorted(
                    {
                        transaction_currencies[refund_id],
                        transaction_currencies[expense_id],
                    }
                )
            )
            raise ValueError(
                f"关联退款包含多种币种（{currency_names}），不支持跨币种抵扣净支出"
            )

    groups = []
    currencies = {transaction_currencies[expense_id] for expense_id in expense_ids}
    for currency in sorted(currencies):
        group_expense_ids = {
            expense_id
            for expense_id in expense_ids
            if transaction_currencies[expense_id] == currency
        }
        group_links = [
            link
            for link in selected_links
            if str(link["expense_id"]) in group_expense_ids
            and transaction_currencies[str(link["refund_id"])] == currency
        ]
        group_refund_ids = {str(link["refund_id"]) for link in group_links}
        group_transactions = [
            item
            for item in transactions
            if str(item["id"]) in group_expense_ids | group_refund_ids
        ]
        group_splits = [
            split
            for split in splits
            if str(split["transaction_id"]) in group_expense_ids
        ]
        summary = calculate_summary(
            group_transactions,
            group_links,
            current_start_text[:7],
            group_splits,
            allocations,
        )
        base_summary = calculate_summary(
            group_transactions,
            group_links,
            base_start_text[:7],
            group_splits,
            allocations,
        )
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
            categories.append(
                {
                    "category": category,
                    "current_cents": current_cents,
                    "base_cents": base_cents,
                    "delta_cents": current_cents - base_cents,
                }
            )
        categories.sort(key=lambda item: (-item["delta_cents"], item["category"]))
        total_cents = int(summary["consumption"]["net_expense_cents"])
        base_total_cents = int(base_summary["consumption"]["net_expense_cents"])
        groups.append(
            {
                "currency": currency,
                "total_cents": total_cents,
                "base_total_cents": base_total_cents,
                "delta_cents": total_cents - base_total_cents,
                "categories": categories,
            }
        )

    return {
        "current_start": current_start_text,
        "current_end": current_end_text,
        "base_start": base_start_text,
        "base_end": base_end_text,
        "groups": groups,
    }


def category_transactions(
    ledger: Ledger, month: str, category: str
) -> list[dict[str, Any]]:
    """列出原消费月中归属某分类的源支出贡献和已到账退款分配。

    拆分支出会按分类生成多行。同一笔支出的退款仍归回原消费月，退款明细
    保留实际到账日期。每行 ``amount_cents`` 是该笔支出的分类净贡献，
    所有行相加等于月度分类摘要的 ``net_expense_cents``。
    """
    month = _month(month)
    category = category.strip() if isinstance(category, str) else ""
    if not category:
        raise ValueError("分类不能为空")

    with ledger._connection() as db:
        transactions, links = ledger._refund_state(db)
        transaction_currencies = {
            str(row["id"]): str(row["currency"])
            for row in db.execute(
                "SELECT id, currency FROM transactions "
                "WHERE kind IN ('expense', 'refund')"
            )
        }
        expense_ids = {
            str(item["id"])
            for item in transactions
            if item.get("kind") == "expense" and str(item.get("date", ""))[:7] == month
        }
        splits = [
            dict(row)
            for row in db.execute(
                "SELECT s.transaction_id, s.category, s.amount_cents FROM splits s "
                "JOIN transactions t ON t.id = s.transaction_id "
                "WHERE t.kind = 'expense' AND t.date LIKE ? "
                "ORDER BY s.position, s.id",
                (month + "-%",),
            )
        ]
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
                "currency": transaction_currencies[expense_id],
                "gross_expense_cents": gross_cents,
                "refund_cents": refund_cents,
                "amount_cents": gross_cents - refund_cents,
                "refunds": refund_details,
            }
        )
    currencies = {str(item["currency"]) for item in results}
    currencies.update(
        transaction_currencies[str(refund["id"])]
        for item in results
        for refund in item["refunds"]
    )
    _single_currency(currencies, "所选月份的分类支出")
    return results


__all__ = ["category_transactions", "compare_months", "compare_spending_change"]
