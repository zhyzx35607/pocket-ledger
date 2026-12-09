"""退款关联与消费统计的纯函数。

交易金额以正整数分保存；链接记录形如 ``{"refund_id": "r1", "expense_id": "e1"}``。
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable, Mapping, Sequence


def _transactions_by_id(transactions: Iterable[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    return {str(transaction["id"]): transaction for transaction in transactions}


def _linked_amounts(
    transactions: Mapping[str, Mapping[str, Any]],
    links: Iterable[Mapping[str, Any]],
    *,
    excluding_refund_id: str | None = None,
) -> dict[str, int]:
    totals: dict[str, int] = defaultdict(int)
    for link in links:
        refund_id = str(link["refund_id"])
        if excluding_refund_id is not None and refund_id == excluding_refund_id:
            continue
        refund = transactions.get(refund_id)
        if refund and refund.get("kind") == "refund":
            totals[str(link["expense_id"])] += int(refund["amount_cents"])
    return dict(totals)


def link_refund(
    transactions: Sequence[Mapping[str, Any]],
    links: Sequence[Mapping[str, Any]],
    refund_id: str,
    expense_id: str,
) -> list[dict[str, str]]:
    """关联一笔退款和原支出；超出原支出剩余金额时抛出 ``ValueError``。

    如果该退款原来已关联其他支出，此操作会将其移至新支出。
    """
    by_id = _transactions_by_id(transactions)
    refund_id, expense_id = str(refund_id), str(expense_id)
    refund = by_id.get(refund_id)
    expense = by_id.get(expense_id)
    if not refund or refund.get("kind") != "refund":
        raise ValueError("请选择有效的退款记录")
    if not expense or expense.get("kind") != "expense":
        raise ValueError("退款只能关联到支出记录")

    amount = int(refund["amount_cents"])
    spent = int(expense["amount_cents"])
    if amount <= 0 or spent <= 0:
        raise ValueError("交易金额必须大于零")
    linked = _linked_amounts(by_id, links, excluding_refund_id=refund_id)
    if linked.get(expense_id, 0) + amount > spent:
        raise ValueError("累计退款不能超过原支出金额")

    updated = [
        {"refund_id": str(item["refund_id"]), "expense_id": str(item["expense_id"])}
        for item in links
        if str(item["refund_id"]) != refund_id
    ]
    updated.append({"refund_id": refund_id, "expense_id": expense_id})
    return updated


def unlink_refund(
    links: Sequence[Mapping[str, Any]], refund_id: str
) -> list[dict[str, str]]:
    """解除退款关联，返回新的链接列表。"""
    refund_id = str(refund_id)
    return [
        {"refund_id": str(item["refund_id"]), "expense_id": str(item["expense_id"])}
        for item in links
        if str(item["refund_id"]) != refund_id
    ]


def search_candidates(
    transactions: Sequence[Mapping[str, Any]],
    links: Sequence[Mapping[str, Any]],
    refund_id: str,
    query: str = "",
) -> list[dict[str, Any]]:
    """搜索仍有可退款余额的支出，返回已关联退款额和可用余额。"""
    by_id = _transactions_by_id(transactions)
    refund_id = str(refund_id)
    refund = by_id.get(refund_id)
    query = query.strip().casefold()
    linked = _linked_amounts(by_id, links)
    available = _linked_amounts(by_id, links, excluding_refund_id=refund_id)
    candidates: list[dict[str, Any]] = []
    for transaction in transactions:
        if transaction.get("kind") != "expense":
            continue
        haystack = " ".join(
            str(transaction.get(key, "")) for key in ("id", "date", "description", "category")
        ).casefold()
        if query and query not in haystack:
            continue
        amount = int(transaction["amount_cents"])
        expense_id = str(transaction["id"])
        linked_amount = linked.get(expense_id, 0)
        remaining = max(0, amount - linked_amount)
        available_remaining = max(0, amount - available.get(expense_id, 0))
        if available_remaining <= 0:
            continue
        candidate = dict(transaction)
        candidate["linked_refund_cents"] = linked_amount
        candidate["remaining_cents"] = remaining
        candidate["available_remaining_cents"] = available_remaining
        candidate["can_link_refund"] = bool(
            refund
            and refund.get("kind") == "refund"
            and int(refund["amount_cents"]) > 0
            and int(refund["amount_cents"]) <= available_remaining
        )
        candidates.append(candidate)
    candidates.sort(key=lambda item: (str(item.get("date", "")), str(item.get("id", ""))), reverse=True)
    return candidates


def calculate_summary(
    transactions: Sequence[Mapping[str, Any]],
    links: Sequence[Mapping[str, Any]],
    month: str,
    splits: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """计算指定月份现金流和按原消费月/分类归属的净消费。

    月度现金流遵循退款实际到账日期。消费统计把已关联退款归回原支出月份和分类；
    未关联退款不会扣减消费。普通收入始终与退款分列。若提供主账本的拆分行，
    退款影响按原交易各分类的拆分金额比例分配。
    """
    by_id = _transactions_by_id(transactions)
    month = str(month)
    month_transactions = [item for item in transactions if str(item.get("date", ""))[:7] == month]
    income = sum(int(item["amount_cents"]) for item in month_transactions if item.get("kind") == "income")
    refund = sum(int(item["amount_cents"]) for item in month_transactions if item.get("kind") == "refund")
    cash_expense = sum(int(item["amount_cents"]) for item in month_transactions if item.get("kind") == "expense")

    # 主账本拆分 API 返回扁平行；按交易编号归组，保持未拆分记录的旧调用兼容。
    splits_by_expense: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for split in splits:
        expense_id = str(split["transaction_id"])
        split_cents = int(split["amount_cents"])
        if split_cents > 0:
            category = str(split.get("category") or "未分类")
            splits_by_expense[expense_id][category] += split_cents

    expense_amounts = {
        str(item["id"]): int(item["amount_cents"])
        for item in transactions
        if item.get("kind") == "expense"
    }

    def expense_categories(expense: Mapping[str, Any]) -> dict[str, int]:
        expense_id = str(expense["id"])
        amount = expense_amounts[expense_id]
        split_categories = splits_by_expense.get(expense_id)
        # Split service enforces equality. Fall back to the source category for legacy or
        # incomplete rows instead of losing part of the original transaction amount.
        if split_categories and sum(split_categories.values()) == amount:
            return dict(split_categories)
        return {str(expense.get("category") or "未分类"): amount}

    gross_by_category: dict[str, int] = defaultdict(int)
    for item in transactions:
        if item.get("kind") == "expense" and str(item.get("date", ""))[:7] == month:
            for category, amount in expense_categories(item).items():
                gross_by_category[category] += amount

    refunds_by_expense: dict[str, int] = defaultdict(int)
    for link in links:
        refund_transaction = by_id.get(str(link["refund_id"]))
        expense_transaction = by_id.get(str(link["expense_id"]))
        if (
            refund_transaction
            and refund_transaction.get("kind") == "refund"
            and expense_transaction
            and expense_transaction.get("kind") == "expense"
            and str(expense_transaction.get("date", ""))[:7] == month
        ):
            refunds_by_expense[str(link["expense_id"])] += int(refund_transaction["amount_cents"])

    refund_by_category: dict[str, int] = defaultdict(int)
    for expense_id, refund_amount in refunds_by_expense.items():
        source = by_id[expense_id]
        categories = expense_categories(source)
        total = sum(categories.values())
        allocated = min(refund_amount, expense_amounts[expense_id])
        # Apportion integer cents by largest remainder so category refunds always add
        # back to the exact linked amount, independent of the number of split rows.
        shares: list[tuple[str, int, int]] = []
        for category, category_amount in categories.items():
            cents, remainder = divmod(allocated * category_amount, total)
            shares.append((category, cents, remainder))
        leftover = allocated - sum(cents for _, cents, _ in shares)
        shares.sort(key=lambda item: (-item[2], item[0]))
        for index, (category, cents, _) in enumerate(shares):
            refund_by_category[category] += cents + (1 if index < leftover else 0)

    categories = []
    for category in sorted(gross_by_category):
        gross = gross_by_category[category]
        linked_refund = min(refund_by_category.get(category, 0), gross)
        categories.append({
            "category": category,
            "gross_expense_cents": gross,
            "refund_cents": linked_refund,
            "net_expense_cents": gross - linked_refund,
        })
    consumption_refund = sum(category["refund_cents"] for category in categories)
    gross_expense = sum(gross_by_category.values())
    return {
        "month": month,
        "cashflow": {
            "income_cents": income,
            "refund_cents": refund,
            "expense_cents": cash_expense,
            "net_cents": income + refund - cash_expense,
        },
        "consumption": {
            "gross_expense_cents": gross_expense,
            "refund_cents": consumption_refund,
            "net_expense_cents": gross_expense - consumption_refund,
        },
        "categories": categories,
    }


__all__ = [
    "calculate_summary",
    "link_refund",
    "search_candidates",
    "unlink_refund",
]
