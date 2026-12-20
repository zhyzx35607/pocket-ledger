"""按原消费月比较分类净支出，并返回分类交易贡献明细。"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from pocket_ledger.refund_links import calculate_summary
from pocket_ledger.store import Ledger, _month


def _previous_month(month: str) -> str:
    year, month_number = map(int, month.split("-"))
    return (date(year, month_number, 1) - timedelta(days=1)).strftime("%Y-%m")


def compare_months(
    ledger: Ledger, month: str, base_month: str | None = None
) -> dict[str, Any]:
    """比较指定月份和基准月份的净支出，金额单位为整数分。

    ``month`` 是对比月，``base_month`` 是基准月。省略基准月时使用
    对比月的上一个自然月。分类按净支出差额降序排列，增加的分类优先。
    """
    month = _month(month)
    base_month = (
        _month(base_month) if base_month is not None else _previous_month(month)
    )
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

    with ledger._connection() as db:
        transactions, links = ledger._refund_state(db)
        currency_by_id = {
            str(row["id"]): str(row["currency"] or "CNY").strip().upper()
            for row in db.execute("SELECT id, currency FROM transactions")
        }
        for item in transactions:
            item["currency"] = currency_by_id.get(str(item["id"]), "CNY")
        split_rows = [
            dict(row)
            for row in db.execute(
                "SELECT s.transaction_id, s.category, s.amount_cents "
                "FROM splits s JOIN transactions t ON t.id = s.transaction_id "
                "WHERE t.kind = 'expense' ORDER BY s.position, s.id"
            )
        ]
        allocation_rows = [
            dict(row)
            for row in db.execute(
                "SELECT refund_id, category, amount_cents FROM refund_allocations "
                "ORDER BY position, id"
            )
        ]

    currencies = sorted(
        {
            str(item.get("currency") or "CNY").strip().upper()
            for item in transactions
            if item.get("kind") == "expense"
            and str(item.get("date", ""))[:7] in {month, base_month}
        }
    )
    by_currency: dict[str, list[dict[str, Any]]] = {}
    for item in transactions:
        currency = str(item.get("currency") or "CNY").strip().upper()
        by_currency.setdefault(currency, []).append(item)
    transaction_currency = {
        str(item["id"]): str(item.get("currency") or "CNY").strip().upper()
        for item in transactions
    }
    currencies_result = []
    for currency in currencies:
        currency_transactions = by_currency.get(currency, [])
        currency_links = [
            link
            for link in links
            if transaction_currency.get(str(link["refund_id"])) == currency
            and transaction_currency.get(str(link["expense_id"])) == currency
        ]
        current_currency_summary = calculate_summary(
            currency_transactions, currency_links, month, split_rows, allocation_rows
        )
        base_currency_summary = calculate_summary(
            currency_transactions, currency_links, base_month, split_rows, allocation_rows
        )
        current_currency_cents = int(
            current_currency_summary["consumption"]["net_expense_cents"]
        )
        base_currency_cents = int(
            base_currency_summary["consumption"]["net_expense_cents"]
        )
        current_currency_categories = {
            str(item["category"]): int(item["net_expense_cents"])
            for item in current_currency_summary["categories"]
        }
        base_currency_categories = {
            str(item["category"]): int(item["net_expense_cents"])
            for item in base_currency_summary["categories"]
        }
        currency_categories = []
        for category in current_currency_categories.keys() | base_currency_categories.keys():
            current_cents = current_currency_categories.get(category, 0)
            base_cents = base_currency_categories.get(category, 0)
            if current_cents == 0 and base_cents == 0:
                continue
            delta_cents = current_cents - base_cents
            currency_categories.append(
                {
                    "category": category,
                    "base_cents": base_cents,
                    "current_cents": current_cents,
                    "delta_cents": delta_cents,
                    "change_percent": delta_cents * 100 / base_cents if base_cents else None,
                }
            )
        currency_categories.sort(
            key=lambda item: (-item["delta_cents"], item["category"])
        )
        currencies_result.append(
            {
                "currency": currency,
                "base_cents": base_currency_cents,
                "current_cents": current_currency_cents,
                "delta_cents": current_currency_cents - base_currency_cents,
                "categories": currency_categories,
            }
        )

    return {
        "month": month,
        "base_month": base_month,
        "total_cents": current_total_cents,
        "base_total_cents": base_total_cents,
        "delta_cents": current_total_cents - base_total_cents,
        "summary": summary,
        "base_summary": base_summary,
        "categories": categories,
        "currencies": currencies_result,
    }


def category_transactions(
    ledger: Ledger, month: str, category: str, currency: str | None = None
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
    if currency is not None:
        currency = currency.strip().upper() if isinstance(currency, str) else ""
        if not currency:
            raise ValueError("币种不能为空")

    with ledger._connection() as db:
        transactions, links = ledger._refund_state(db)
        currency_by_id = {
            str(row["id"]): str(row["currency"] or "CNY").strip().upper()
            for row in db.execute("SELECT id, currency FROM transactions")
        }
        for item in transactions:
            item["currency"] = currency_by_id.get(str(item["id"]), "CNY")
        expense_ids = {
            str(item["id"])
            for item in transactions
            if item.get("kind") == "expense" and str(item.get("date", ""))[:7] == month
            and (
                currency is None
                or str(item.get("currency") or "CNY").strip().upper() == currency
            )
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
    transaction_currency = {
        transaction_id: str(item.get("currency") or "CNY").strip().upper()
        for transaction_id, item in by_id.items()
    }
    refunds_by_expense: dict[str, list[dict[str, Any]]] = {}
    for link in links:
        expense_id = str(link["expense_id"])
        refund_id = str(link["refund_id"])
        refund = by_id.get(refund_id)
        if expense_id in expense_ids and refund and refund.get("kind") == "refund":
            if currency is not None and (
                transaction_currency.get(expense_id) != currency
                or transaction_currency.get(refund_id) != currency
            ):
                continue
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
                                "currency": transaction_currency[str(refund["id"])],
                                "note": str(refund.get("note") or ""),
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
                "note": str(expense.get("note") or ""),
                "category": category,
                "currency": transaction_currency[expense_id],
                "gross_expense_cents": gross_cents,
                "refund_cents": refund_cents,
                "amount_cents": gross_cents - refund_cents,
                "refunds": refund_details,
            }
        )
    return results


__all__ = ["category_transactions", "compare_months"]
