"""退款关联与消费统计的纯函数。

交易金额以正整数分保存；链接记录形如 ``{"refund_id": "r1", "expense_id": "e1"}``。
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable, Mapping, Sequence


REFUND_KINDS = {"refund", "refund_pending"}


def _transactions_by_id(transactions: Iterable[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    return {str(transaction["id"]): transaction for transaction in transactions}


def _linked_amounts(
    transactions: Mapping[str, Mapping[str, Any]],
    links: Iterable[Mapping[str, Any]],
    *,
    excluding_refund_id: str | None = None,
    kinds: set[str] | None = None,
) -> dict[str, int]:
    totals: dict[str, int] = defaultdict(int)
    included_kinds = kinds or REFUND_KINDS
    for link in links:
        refund_id = str(link["refund_id"])
        if excluding_refund_id is not None and refund_id == excluding_refund_id:
            continue
        refund = transactions.get(refund_id)
        if refund and refund.get("kind") in included_kinds:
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
    if not refund or refund.get("kind") not in REFUND_KINDS:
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
    linked_paid = _linked_amounts(by_id, links, kinds={"refund"})
    linked_pending = _linked_amounts(by_id, links, kinds={"refund_pending"})
    available_paid = _linked_amounts(
        by_id, links, excluding_refund_id=refund_id, kinds={"refund"}
    )
    available_pending = _linked_amounts(
        by_id, links, excluding_refund_id=refund_id, kinds={"refund_pending"}
    )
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
        paid_amount = linked_paid.get(expense_id, 0)
        pending_amount = linked_pending.get(expense_id, 0)
        linked_amount = paid_amount + pending_amount
        available_paid_amount = available_paid.get(expense_id, 0)
        available_pending_amount = available_pending.get(expense_id, 0)
        available_amount = available_paid_amount + available_pending_amount
        # Keep cash received distinct from pending claims. Both reserve the source
        # expense's refund limit, while only received refunds reduce actual spending.
        remaining = max(0, amount - paid_amount)
        available_remaining = max(0, amount - available_amount)
        if available_remaining <= 0:
            continue
        candidate = dict(transaction)
        candidate["linked_refund_cents"] = paid_amount
        candidate["pending_refund_cents"] = pending_amount
        candidate["reserved_refund_cents"] = linked_amount
        candidate["remaining_cents"] = remaining
        candidate["available_refund_cents"] = available_paid_amount
        candidate["available_pending_refund_cents"] = available_pending_amount
        candidate["available_remaining_cents"] = available_remaining
        candidate["can_link_refund"] = bool(
            refund
            and refund.get("kind") in REFUND_KINDS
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
    allocations: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """计算指定月份现金流和按原消费月/分类归属的净消费。

    月度现金流遵循退款实际到账日期。消费统计把已到账退款和待退款都归回原支出月份
    和分类；只有已到账退款会扣减净消费，待退款单独展示且不进入现金流。未关联退款
    不会扣减消费。普通收入始终与退款分列。有效的持久化退款分类分配会优先保留，
    其他退款按原交易拆分金额比例分配。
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

    refunds_by_expense: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    pending_by_expense: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for link in links:
        refund_transaction = by_id.get(str(link["refund_id"]))
        expense_transaction = by_id.get(str(link["expense_id"]))
        if (
            refund_transaction
            and refund_transaction.get("kind") in REFUND_KINDS
            and expense_transaction
            and expense_transaction.get("kind") == "expense"
            and str(expense_transaction.get("date", ""))[:7] == month
        ):
            target = refunds_by_expense if refund_transaction.get("kind") == "refund" else pending_by_expense
            target[str(link["expense_id"])].append(refund_transaction)

    allocations_by_refund: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for row in allocations:
        allocations_by_refund[str(row["refund_id"])].append(
            (str(row.get("category") or ""), int(row["amount_cents"]))
        )

    def allocate(categories: Mapping[str, int], amount: int) -> dict[str, int]:
        """用最大余数分摊整数分，类别合计始终等于实际退款额。"""
        total = sum(categories.values())
        if total <= 0:
            return {}
        allocated = min(amount, total)
        shares = [
            (category, *divmod(allocated * category_amount, total))
            for category, category_amount in categories.items()
        ]
        leftover = allocated - sum(cents for _, cents, _ in shares)
        shares.sort(key=lambda item: (-item[2], item[0]))
        return {
            category: cents + (1 if index < leftover else 0)
            for index, (category, cents, _) in enumerate(shares)
        }

    def allocate_refunds(
        categories: Mapping[str, int], refunds: Sequence[Mapping[str, Any]]
    ) -> dict[str, dict[str, int]]:
        remaining = dict(categories)
        result: dict[str, dict[str, int]] = {}
        ordered_refunds = sorted(refunds, key=lambda item: (str(item.get("date", "")), str(item["id"])))
        for refund_transaction in ordered_refunds:
            refund_id = str(refund_transaction["id"])
            amount = int(refund_transaction["amount_cents"])
            explicit_rows = allocations_by_refund.get(refund_id, [])
            explicit: dict[str, int] = {}
            valid = bool(explicit_rows) and amount > 0
            for category, cents in explicit_rows:
                if cents <= 0 or category not in categories or category in explicit:
                    valid = False
                explicit[category] = cents
            if sum(explicit.values()) != amount:
                valid = False
            if valid and all(cents <= remaining.get(category, 0) for category, cents in explicit.items()):
                result[refund_id] = explicit
                for category, cents in explicit.items():
                    remaining[category] -= cents
            else:
                fallback = allocate(remaining, amount)
                result[refund_id] = fallback
                for category, cents in fallback.items():
                    remaining[category] -= cents
        return result

    refund_by_category: dict[str, int] = defaultdict(int)
    pending_by_category: dict[str, int] = defaultdict(int)
    for expense_id in refunds_by_expense.keys() | pending_by_expense.keys():
        categories = expense_categories(by_id[expense_id])
        paid = allocate_refunds(categories, refunds_by_expense.get(expense_id, []))
        paid_by_category: dict[str, int] = defaultdict(int)
        for allocation in paid.values():
            for category, cents in allocation.items():
                paid_by_category[category] += cents
        remaining_categories = {
            category: amount - paid_by_category.get(category, 0)
            for category, amount in categories.items()
        }
        pending = allocate_refunds(remaining_categories, pending_by_expense.get(expense_id, []))
        for category in categories:
            refund_by_category[category] += paid_by_category.get(category, 0)
            pending_by_category[category] += sum(
                allocation.get(category, 0) for allocation in pending.values()
            )

    categories = []
    for category in sorted(gross_by_category):
        gross = gross_by_category[category]
        linked_refund = min(refund_by_category.get(category, 0), gross)
        categories.append({
            "category": category,
            "gross_expense_cents": gross,
            "refund_cents": linked_refund,
            "pending_refund_cents": pending_by_category.get(category, 0),
            "net_expense_cents": gross - linked_refund,
        })
    consumption_refund = sum(category["refund_cents"] for category in categories)
    consumption_pending = sum(category["pending_refund_cents"] for category in categories)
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
            "pending_refund_cents": consumption_pending,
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
