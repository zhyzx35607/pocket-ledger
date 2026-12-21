"""Read-only exact duplicate candidates for ledger expenses."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from pocket_ledger.store import _parse_date


def find_duplicate_candidates(ledger) -> list[dict[str, Any]]:
    """Return groups of expenses with the same normalized date, merchant, currency, and amount.

    Each result contains the normalized match fields and a ``transactions`` list
    with the corresponding ledger records. No transaction or schema is changed.
    """
    with ledger._connection() as db:
        rows = db.execute(
            "SELECT id, date, description, currency, amount_cents, category, "
            "source_name, note, account_id "
            "FROM transactions "
            "WHERE kind = 'expense' AND amount_cents < 0"
        ).fetchall()

    groups: dict[tuple[str, str, str, int], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        transaction_date = _parse_date(str(row["date"]))
        description = str(row["description"]).strip()
        if not description:
            continue
        currency = str(row["currency"]).strip().upper()
        amount_cents = int(row["amount_cents"])
        key = (transaction_date, description, currency, abs(amount_cents))
        groups[key].append(
            {
                "id": int(row["id"]),
                "date": transaction_date,
                "description": description,
                "currency": currency,
                "amount_cents": amount_cents,
                "category": str(row["category"]),
                "source_name": str(row["source_name"]),
                "note": str(row["note"]),
                "account_id": row["account_id"],
            }
        )

    candidates = []
    for (transaction_date, description, currency, amount_cents), transactions in sorted(groups.items()):
        if len(transactions) < 2:
            continue
        transactions.sort(key=lambda transaction: transaction["id"])
        candidates.append(
            {
                "date": transaction_date,
                "description": description,
                "currency": currency,
                "amount_cents": amount_cents,
                "transactions": transactions,
            }
        )
    return candidates
