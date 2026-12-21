"""只读识别至少连续三个自然月出现的同商户、同币种、同金额支出。"""

from __future__ import annotations

from datetime import date

from pocket_ledger.store import Ledger, _month


_MIN_MONTHS = 3
_SCOPE = (
    "按商户摘要去除首尾空白后、相同币种和相同单笔金额匹配普通负支出，"
    "至少连续三个自然月出现才列为候选。"
    "已关联退款的原支出全部排除，包含部分退款和待退款。"
    "同月多笔逐笔保留，连续月份数按自然月去重。"
    "月度合计仅统计所选月份候选的实际扣款，各币种分别列示。"
)


def recurring_charges(ledger: Ledger) -> list[dict[str, object]]:
    """按全历史支出返回最大连续月份段，所有金额均以整数分表示。

    顶层 ``amount_cents`` 是每笔扣款的正数绝对值，``transactions``
    保留原始负数金额。同月的多笔同额支出全部保留，但该月仅计一次。
    有退款关联的原支出全部排除，包含部分到账退款和待退款。
    """
    with ledger._connection() as db:
        rows = db.execute(
            """SELECT t.id, t.date, t.description, t.amount_cents, t.category,
                      t.currency, t.note, t.kind, t.account_id
                 FROM transactions AS t
                WHERE t.kind = 'expense' AND t.amount_cents < 0
                  AND trim(t.description) <> ''
                  AND NOT EXISTS (
                      SELECT 1 FROM refund_links AS link WHERE link.expense_id = t.id
                  )
                ORDER BY t.date, t.id"""
        ).fetchall()

    grouped: dict[
        tuple[str, str, int], dict[str, list[dict[str, object]]]
    ] = {}
    for row in rows:
        merchant = str(row["description"]).strip()
        if not merchant:
            continue
        currency = str(row["currency"]).strip().upper()
        amount_cents = -int(row["amount_cents"])
        month = str(row["date"])[:7]
        transaction = dict(row)
        transaction["month"] = month
        grouped.setdefault((merchant, currency, amount_cents), {}).setdefault(
            month, []
        ).append(transaction)

    candidates: list[dict[str, object]] = []
    for (merchant, currency, amount_cents), monthly_transactions in grouped.items():
        runs: list[list[str]] = []
        previous_month_number = None
        for month in sorted(monthly_transactions):
            year, month_number = map(int, month.split("-"))
            current_month_number = year * 12 + month_number
            if (
                previous_month_number is None
                or current_month_number != previous_month_number + 1
            ):
                runs.append([])
            runs[-1].append(month)
            previous_month_number = current_month_number

        for months in runs:
            if len(months) < _MIN_MONTHS:
                continue
            transactions = [
                transaction
                for month in months
                for transaction in monthly_transactions[month]
            ]
            candidates.append(
                {
                    "merchant": merchant,
                    "currency": currency,
                    "amount_cents": amount_cents,
                    "months": months,
                    "month_count": len(months),
                    "first_month": months[0],
                    "last_month": months[-1],
                    "transaction_ids": [item["id"] for item in transactions],
                    "transactions": transactions,
                }
            )

    candidates.sort(
        key=lambda item: (
            str(item["merchant"]).casefold(),
            str(item["currency"]),
            item["amount_cents"],
            str(item["first_month"]),
            str(item["merchant"]),
        )
    )
    return candidates


def recurring_charges_report(
    ledger: Ledger, month: str | None = None
) -> dict[str, object]:
    """返回全历史候选及所选月份的分币种实际扣款合计。"""
    if month is None:
        month = date.today().strftime("%Y-%m")
    if not isinstance(month, str):
        raise ValueError("月份格式应为 YYYY-MM")
    month = _month(month)
    candidates = recurring_charges(ledger)
    totals: dict[str, int] = {}
    for candidate in candidates:
        currency = str(candidate["currency"])
        for transaction in candidate["transactions"]:
            if transaction["month"] == month:
                totals[currency] = totals.get(currency, 0) - transaction["amount_cents"]
    return {
        "month": month,
        "min_months": _MIN_MONTHS,
        "candidates": candidates,
        "monthly_totals_by_currency_cents": dict(sorted(totals.items())),
        "scope": _SCOPE,
    }
