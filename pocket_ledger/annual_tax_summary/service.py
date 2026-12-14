"""按账本现有交易生成年度收支清单。金额统一以整数分计算。"""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path
from typing import TextIO

from pocket_ledger.refund_linking import calculate_summary
from pocket_ledger.store import UNCATEGORIZED


def build_annual_summary(
    ledger,
    year: int,
    *,
    category: str | None = None,
    kind: str | None = None,
) -> dict[str, object]:
    """汇总年度来源交易；退款现金流按到账年，消费抵扣按原支出年归属。"""
    if isinstance(year, bool) or not isinstance(year, int):
        raise ValueError("年份须为有效的 YYYY 日期")
    try:
        date(year, 1, 1)
    except (TypeError, ValueError) as exc:
        raise ValueError("年份须为有效的 YYYY 日期") from exc
    if category is not None:
        category = category.strip()
        if not category:
            raise ValueError("分类不能为空")
    if kind not in (None, "income", "expense"):
        raise ValueError("收支类型须为 income 或 expense")

    first, last = f"{year:04d}-01-01", f"{year:04d}-12-31"
    with ledger._connection() as db:
        rows = db.execute(
            "SELECT t.id,t.date,t.description,t.amount_cents,t.category,t.kind,"
            "t.source_name,t.account_id,a.name AS account_name "
            "FROM transactions t LEFT JOIN accounts a ON a.id=t.account_id "
            "WHERE t.date>=? AND t.date<=? ORDER BY t.date,t.id",
            (first, last),
        ).fetchall()
        split_rows = [
            dict(row)
            for row in db.execute(
                "SELECT s.transaction_id,s.category,s.amount_cents,s.note "
                "FROM splits s JOIN transactions t ON t.id=s.transaction_id "
                "WHERE t.kind='expense' ORDER BY s.position,s.id"
            ).fetchall()
        ]
        allocation_rows = [
            dict(row)
            for row in db.execute(
                "SELECT refund_id, category, amount_cents FROM refund_allocations "
                "ORDER BY position, id"
            ).fetchall()
        ]
        refund_transactions, refund_links = ledger._refund_state(db)

    splits_by_id: dict[int, list[dict[str, object]]] = {}
    for split in split_rows:
        splits_by_id.setdefault(int(split["transaction_id"]), []).append(split)

    transactions: list[dict[str, object]] = []
    for row in rows:
        transaction_id = int(row["id"])
        signed_cents = int(row["amount_cents"])
        transaction_kind = str(row["kind"])
        source = {
            "id": transaction_id,
            "date": str(row["date"]),
            "description": str(row["description"]),
            "kind": transaction_kind,
            "source_name": str(row["source_name"] or ""),
            "account_id": row["account_id"],
            "account_name": row["account_name"],
        }
        splits = splits_by_id.get(transaction_id, [])
        # 展开拆分后的支出分类金额，同时让每行保留原交易编号和来源金额。
        entries = splits if splits and sum(int(item["amount_cents"]) for item in splits) == abs(signed_cents) else [
            {"category": row["category"] or UNCATEGORIZED, "amount_cents": abs(signed_cents), "note": ""}
        ]
        for entry in entries:
            entry_category = str(entry["category"] or UNCATEGORIZED)
            entry_cents = int(entry["amount_cents"])
            amount_cents = -entry_cents if transaction_kind == "expense" else signed_cents
            if category is not None and entry_category != category:
                continue
            if kind is not None and transaction_kind != kind:
                continue
            transactions.append({
                **source,
                "category": entry_category,
                "amount_cents": amount_cents,
                "source_amount_cents": signed_cents,
                "split_note": str(entry.get("note") or ""),
            })

    category_data: dict[str, dict[str, int]] = {}
    income_cents = expense_cents = refunds_cents = 0
    for item in transactions:
        transaction_kind = item["kind"]
        amount = int(item["amount_cents"])
        if transaction_kind == "refund":
            refunds_cents += amount
        elif transaction_kind in ("income", "expense"):
            bucket = category_data.setdefault(str(item["category"]), {
                "income_cents": 0, "expense_cents": 0,
                "refund_cents": 0, "pending_refund_cents": 0,
            })
            if transaction_kind == "income":
                income_cents += amount
                bucket["income_cents"] += amount
            else:
                expense = abs(amount)
                expense_cents += expense
                bucket["expense_cents"] += expense

    # 沿用月度账本的退款及拆分分摊口径，包括跨年退款和整数分舍入。
    if kind != "income":
        for month in range(1, 13):
            monthly = calculate_summary(
                refund_transactions,
                refund_links,
                f"{year:04d}-{month:02d}",
                split_rows,
                allocation_rows,
            )
            for item in monthly["categories"]:
                name = item["category"]
                if category is not None and name != category:
                    continue
                category_data[name]["refund_cents"] += item["refund_cents"]
                category_data[name]["pending_refund_cents"] += item["pending_refund_cents"]

    linked_refund_cents = sum(item["refund_cents"] for item in category_data.values())
    pending_refunds_cents = sum(item["pending_refund_cents"] for item in category_data.values())

    return {
        "year": year,
        "income_cents": income_cents,
        "expense_cents": expense_cents,
        "refund_cents": refunds_cents,
        "refunds_cents": refunds_cents,
        "pending_refund_cents": pending_refunds_cents,
        "pending_refunds_cents": pending_refunds_cents,
        "linked_refund_cents": linked_refund_cents,
        "net_expense_cents": expense_cents - linked_refund_cents,
        "net_cents": income_cents + refunds_cents - expense_cents,
        "categories": [
            {
                "category": name,
                "income_cents": values["income_cents"],
                "expense_cents": values["expense_cents"],
                "refund_cents": values["refund_cents"],
                "pending_refund_cents": values["pending_refund_cents"],
                "net_expense_cents": values["expense_cents"] - values["refund_cents"],
                "net_cents": values["income_cents"] - values["expense_cents"],
            }
            for name, values in sorted(category_data.items())
        ],
        "transactions": transactions,
    }


def _money(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    amount = abs(cents)
    return f"{sign}{amount // 100}.{amount % 100:02d}"


def export_annual_csv(summary: dict[str, object], destination: str | Path | TextIO) -> int:
    """导出清单为 UTF-8 BOM CSV；目标可以是文件路径或文本流。"""
    close_stream = not hasattr(destination, "write")
    if close_stream:
        stream = Path(destination).open("w", encoding="utf-8-sig", newline="")
    else:
        stream = destination
    try:
        writer = csv.writer(stream)
        writer.writerow(["交易编号", "日期", "收支类型", "摘要", "分类", "金额（元）", "来源金额（元）", "来源文件", "账户", "备注"])
        labels = {"income": "收入", "expense": "支出", "refund": "退款", "refund_pending": "待退款"}
        transactions = summary["transactions"]
        for item in transactions:
            writer.writerow([
                item["id"], item["date"], labels.get(str(item["kind"]), item["kind"]),
                item["description"], item["category"], _money(int(item["amount_cents"])),
                _money(int(item["source_amount_cents"])), item.get("source_name", ""),
                item.get("account_name") or "", item.get("split_note", ""),
            ])
        return len(transactions)
    finally:
        if close_stream:
            stream.close()
