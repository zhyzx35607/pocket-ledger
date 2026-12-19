"""Monthly fixed-expense adapter over the shared recurring-bill ledger."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from pocket_ledger.recurring_bills import Ledger


class RecurringExpenseStore:
    """Expose monthly expenses without maintaining a separate schedule or store."""

    def __init__(self, db_path: str | Path | None = None):
        self.ledger = Ledger(db_path)

    def create_expense(
        self,
        name: str,
        amount_cents: int,
        category: str,
        start_date: str,
    ) -> dict:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("固定支出名称不能为空")
        if not isinstance(category, str) or not category.strip():
            raise ValueError("支出分类不能为空")
        try:
            parsed_date = date.fromisoformat(start_date)
        except (TypeError, ValueError) as exc:
            raise ValueError("开始日期须采用有效的 YYYY-MM-DD 格式") from exc
        if parsed_date.isoformat() != start_date:
            raise ValueError("开始日期须采用 YYYY-MM-DD 格式")
        bill = self.ledger.create_bill(
            name,
            amount_cents,
            "monthly",
            start_date,
            kind="expense",
            category=category,
        )
        return {**bill, "start_date": bill["first_due_date"]}

    def list_expenses(self) -> list[dict]:
        return [
            {**bill, "start_date": bill["first_due_date"]}
            for bill in self.ledger.list_bills()
            if bill["cadence"] == "monthly" and bill["kind"] == "expense"
        ]

    @staticmethod
    def _month_result(result: dict) -> dict:
        created = result.get("created", [])
        created_by_key = {(item["bill_id"], item["due_date"]): item for item in created}
        occurrences = []
        for item in result["occurrences"]:
            occurrence = dict(created_by_key.get((item["bill_id"], item["due_date"]), item))
            occurrence.update(
                {
                    "definition_id": item["bill_id"],
                    "date": item["due_date"],
                    "duplicate": item["status"] == "paid",
                    "skipped": item["status"] == "skipped",
                    "transaction_id": occurrence.get("transaction_id"),
                }
            )
            occurrences.append(occurrence)
        return {
            **result,
            "occurrences": occurrences,
            "projected_total_cents": sum(item["amount_cents"] for item in occurrences),
            "generation_total_cents": result["total_expense_cents"],
            "duplicate_count": sum(item["duplicate"] for item in occurrences),
            "skipped_count": sum(item["skipped"] for item in occurrences),
            "generated_count": len(created),
            "generated_total_cents": sum(item["amount_cents"] for item in created),
        }

    def preview_month(self, month: str) -> dict:
        return self._month_result(self.ledger.preview_backfill(month, monthly_expenses_only=True))

    def confirm_month(self, month: str) -> dict:
        return self._month_result(self.ledger.backfill_month(month, monthly_expenses_only=True))

    def undo_month(self, month: str) -> dict:
        return self.ledger.undo_backfill_month(month, monthly_expenses_only=True)

    def close(self) -> None:
        self.ledger.close()
