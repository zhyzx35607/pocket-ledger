"""本地账本网页界面。"""

from __future__ import annotations

import json
import re
import sqlite3
import csv
import calendar
import io
from email.parser import BytesParser
from email.policy import default as email_policy
from html import escape
from datetime import date, datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, quote, unquote, urlparse

from . import database
from .store import Ledger, UNCATEGORIZED, parse_money
from .account_transfers.service import Ledger as AccountLedger
from .recurring_bills import Ledger as RecurringLedger
from .recurring_bills_ui.server import make_handler as make_bill_handler
from .transaction_splits import service as split_service
from .transaction_splits_ui import render_transaction_detail
from .spending_calendar import export_month_csv, month_data, transactions_for_date
from .refund_links import calculate_summary, link_refund, search_candidates, unlink_refund
from .server import csv_response as refund_csv_response, decode_csv as decode_refund_csv
from .category_budgets import service as category_budget_service
from .csv_import import service as import_service
from .statement_reconciliation import service as reconciliation_service
from .shared_expenses.service import SharedExpenseStore
from .savings_goals import SavingsGoalStore
from .annual_tax_summary import build_annual_summary, export_annual_csv
from .merchant_summary import list_merchants, merchant_detail
from .merchant_summary.ui import render_merchant_detail, render_merchant_list
from .duplicate_review import find_duplicate_candidates
from . import receipt_attachments
from .month_category_comparison.service import category_transactions, compare_months
from .recurring_charges import recurring_charges_report


_REFUND_UI = Path(__file__).resolve().parent / "refund_links_ui"
_ACCOUNT_TRANSFER_UI = Path(__file__).resolve().parent / "account_transfers_ui"
_SPENDING_CALENDAR_UI = Path(__file__).resolve().parent / "spending_calendar_ui"
_IMPORT_TRANSACTIONS_UI = Path(__file__).resolve().parent / "import_transactions_ui"
_STATEMENT_RECONCILIATION_UI = Path(__file__).resolve().parent / "statement_reconciliation_ui"
_SHARED_EXPENSES_UI = Path(__file__).resolve().parent / "shared_expenses_ui"
_SAVINGS_GOALS_UI = Path(__file__).resolve().parent / "savings_goals_ui"
_ANNUAL_TAX_SUMMARY_UI = Path(__file__).resolve().parent / "annual_tax_summary_ui"
_CATEGORY_BUDGETS_UI = Path(__file__).resolve().parent / "category_budgets_ui"
_MONTH_CATEGORY_COMPARISON_UI = Path(__file__).resolve().parent / "month_category_comparison_ui"
_RECEIPT_MAX_BYTES = 10 * 1024 * 1024


def _recurring_currency_amount(cents: object, currency: object) -> str:
    """以整数分格式化金额，避免重复扣款页面出现浮点误差。"""
    value = int(cents)
    sign = "-" if value < 0 else ""
    value = abs(value)
    return f"{escape(str(currency))} {sign}{value // 100:,}.{value % 100:02d}"


def _render_recurring_charges_report(report: dict[str, object]) -> str:
    """展示历史重复扣款候选、指定月份实际扣款与原始流水入口。"""
    month = escape(str(report["month"]), quote=True)
    totals = "".join(
        f'<div><strong>{_recurring_currency_amount(cents, currency)}</strong></div>'
        for currency, cents in report["monthly_totals_by_currency_cents"].items()
    ) or '<p class="muted">该月没有候选扣款交易。</p>'
    candidates = []
    for candidate in report["candidates"]:
        merchant = escape(str(candidate["merchant"]))
        currency_value = str(candidate["currency"])
        transactions = candidate["transactions"]
        latest_date = str(transactions[-1]["date"])
        transaction_rows = []
        for transaction in transactions:
            transaction_id = int(transaction["id"])
            transaction_rows.append(
                f'<tr><td>{escape(str(transaction["date"]))}</td>'
                f'<td>{escape(str(transaction["description"]))}</td>'
                f'<td>{escape(str(transaction["category"] or UNCATEGORIZED))}</td>'
                f'<td class="money">{_recurring_currency_amount(transaction["amount_cents"], transaction["currency"])}</td>'
                f'<td>{escape(str(transaction["note"] or "—"))}</td>'
                f'<td><a class="transaction-link" href="/transactions/{transaction_id}">'
                f'#{transaction_id} 详情</a></td></tr>'
            )
        candidates.append(
            f'<article class="recurring-charge-candidate"><h3>{merchant}</h3>'
            f'<p class="candidate-summary"><span>每笔 {_recurring_currency_amount(candidate["amount_cents"], currency_value)}</span>'
            f'<span>连续 {int(candidate["month_count"])} 个月</span>'
            f'<span>{escape(str(candidate["first_month"]))} 至 {escape(str(candidate["last_month"]))}</span>'
            f'<span>最近扣款 {escape(latest_date)}</span></p>'
            f'<details class="recurring-charge-transactions"><summary>查看 {len(transaction_rows)} 笔原始交易</summary>'
            '<div class="table-wrap"><table><thead><tr><th>日期</th><th>摘要</th><th>分类</th>'
            '<th class="money">原始金额</th><th>备注</th><th>原始账目</th></tr></thead><tbody>'
            + "".join(transaction_rows)
            + '</tbody></table></div></details></article>'
        )
    listing = "".join(candidates) or '<p class="muted" id="recurring-charges-empty">暂无连续至少三个月的重复扣款候选。</p>'
    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>月度重复扣款 · 口袋账本</title><style>
:root{{--ink:#192923;--muted:#718078;--paper:#f5f6f1;--line:#e5e9e2;--green:#226c4b}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--paper);color:var(--ink);font:15px/1.6 system-ui,-apple-system,"Noto Sans CJK SC",sans-serif}}
header{{background:#173a2c;color:white;padding:18px max(18px,calc((100% - 1040px)/2));display:flex;justify-content:space-between;align-items:center;gap:16px}}header h1{{font-size:22px;margin:0}}header a{{color:white}}
main{{max-width:1040px;margin:24px auto;padding:0 18px 48px}}section{{background:white;border:1px solid var(--line);border-radius:12px;padding:20px;margin:16px 0}}h2{{font-size:19px;margin:0 0 12px}}h3{{font-size:17px;margin:0}}a{{color:var(--green)}}.muted{{color:var(--muted)}}
form{{display:flex;align-items:end;gap:12px;flex-wrap:wrap}}label{{display:grid;gap:4px;color:var(--muted);font-size:13px}}input,button{{font:inherit;border:1px solid var(--line);border-radius:7px;padding:8px 11px}}button{{background:var(--green);color:white;cursor:pointer}}
#recurring-charges-totals{{display:flex;gap:30px;flex-wrap:wrap}}#recurring-charges-totals strong{{display:block;font-size:26px}}
.recurring-charge-candidate{{border-top:1px solid var(--line);padding:18px 0}}.recurring-charge-candidate:first-child{{border-top:0}}.candidate-summary{{display:flex;gap:8px 24px;flex-wrap:wrap;margin:6px 0 12px;color:var(--muted)}}summary{{cursor:pointer;color:var(--green)}}
.table-wrap{{overflow-x:auto;margin-top:12px}}table{{border-collapse:collapse;width:100%;font-size:14px}}th,td{{padding:10px 8px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}}th{{color:var(--muted);font-weight:500;white-space:nowrap}}.money{{text-align:right;white-space:nowrap}}.transaction-link{{white-space:nowrap}}
@media(max-width:600px){{header{{align-items:start}}header h1{{font-size:20px}}section{{padding:16px}}}}
</style></head><body><header><h1>月度重复扣款</h1><a href="/">返回账本</a></header><main>
<section><form id="recurring-charges-filters" action="/recurring-charges" method="get"><label>汇总月份<input id="recurring-charges-month" type="month" name="month" value="{month}" required></label><button>查看汇总</button></form><p class="muted" id="recurring-charges-readonly">本页提供只读分析，重复扣款候选需人工核对。</p><p class="muted" id="recurring-charges-scope">{escape(str(report["scope"]))}</p></section>
<section><h2>{month} 实际扣款</h2><div id="recurring-charges-totals">{totals}</div></section>
<section><h2>历史重复扣款候选</h2><div id="recurring-charges-candidates">{listing}</div></section>
</main></body></html>'''


def _render_duplicate_review_report(candidates: list[dict[str, object]]) -> str:
    """并列展示交易去重候选，供用户人工核对。"""
    groups = []
    for candidate in candidates:
        group_date = escape(str(candidate["date"]))
        merchant_value = str(candidate["description"]).strip()
        merchant = escape(merchant_value)
        currency = str(candidate["currency"])
        amount = _recurring_currency_amount(candidate["amount_cents"], currency)
        records = []
        for transaction in candidate["transactions"]:
            transaction_id = int(transaction["id"])
            source_name = escape(str(transaction.get("source_name") or "—"))
            note = escape(str(transaction.get("note") or "—"))
            description = escape(str(transaction.get("description") or merchant_value))
            records.append(
                f'<article class="duplicate-record"><h4><a href="/transactions/{transaction_id}">'
                f'交易 #{transaction_id} 详情</a></h4><dl><dt>摘要</dt><dd>{description}</dd>'
                f'<dt>来源文件</dt><dd>{source_name}</dd><dt>备注</dt><dd>{note}</dd></dl></article>'
            )
        groups.append(
            f'<article class="duplicate-candidate"><h3>{group_date} · {merchant}</h3>'
            f'<p class="duplicate-key">币种与金额：{amount}</p>'
            f'<div class="duplicate-records" aria-label="候选交易并列比较">{"".join(records)}</div></article>'
        )
    listing = "".join(groups) or (
        '<p class="muted" id="duplicate-review-empty">目前没有重复交易候选。</p>'
    )
    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>重复交易人工核对 · 口袋账本</title><style>
:root{{--ink:#192923;--muted:#718078;--paper:#f5f6f1;--line:#e5e9e2;--green:#226c4b}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--paper);color:var(--ink);font:15px/1.6 system-ui,-apple-system,"Noto Sans CJK SC",sans-serif}}
header{{background:#173a2c;color:white;padding:18px max(18px,calc((100% - 1040px)/2));display:flex;justify-content:space-between;align-items:center;gap:16px}}header h1{{font-size:22px;margin:0}}header a{{color:white}}
main{{max-width:1040px;margin:24px auto;padding:0 18px 48px}}section{{background:white;border:1px solid var(--line);border-radius:12px;padding:20px;margin:16px 0}}h2{{font-size:19px;margin:0 0 12px}}h3{{font-size:17px;margin:0}}h4{{font-size:15px;margin:0}}a{{color:var(--green)}}.muted{{color:var(--muted)}}
.duplicate-candidate{{border-top:1px solid var(--line);padding:18px 0}}.duplicate-candidate:first-child{{border-top:0}}.duplicate-key{{color:var(--muted);margin:4px 0 12px}}.duplicate-records{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:12px}}.duplicate-record{{min-width:0;border:1px solid var(--line);border-radius:9px;padding:14px}}dl{{display:grid;grid-template-columns:78px minmax(0,1fr);gap:6px 10px;margin:10px 0 0;font-size:14px}}dt{{color:var(--muted)}}dd{{margin:0;overflow-wrap:anywhere}}
@media(max-width:600px){{header{{align-items:start}}header h1{{font-size:20px}}section{{padding:16px}}}}
</style></head><body><header><h1>重复交易人工核对</h1><a href="/">返回账本</a></header><main>
<section><p id="duplicate-review-readonly">以下记录只是按相同日期、商家、币种和金额筛出的候选，尚未确认是重复交易；请人工核对。</p><p>本页为只读报告，不会自动删除交易，也不会修改统计。</p></section>
<section aria-labelledby="duplicate-review-heading"><h2 id="duplicate-review-heading">待核对候选（{len(candidates)} 组）</h2><div id="duplicate-review-candidates">{listing}</div></section>
</main></body></html>'''


def _render_receipt_attachments_page(transaction_id: int, attachments: list[dict]) -> str:
    """展示单笔交易的所有附件，并提供上传、替换和删除操作。"""
    rows = []
    for attachment in attachments:
        attachment_id = int(attachment["id"])
        filename = escape(str(attachment.get("filename", "凭证")))
        content_url = f"/transactions/{transaction_id}/attachments/{attachment_id}/content"
        rows.append(
            f'''<li><a href="{content_url}">{filename}</a> · {int(attachment.get("size_bytes", 0)):,} 字节
<form class="upload" action="/api/transactions/{transaction_id}/attachment/{attachment_id}" data-method="PUT">
<label>替换为<input type="file" name="file" accept="image/*,application/pdf" required></label><button>替换</button></form>
<button type="button" data-delete="{attachment_id}">删除</button></li>'''
        )
    listing = "".join(rows) if rows else "<li>还没有上传凭证。</li>"
    return f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>交易凭证 · 口袋账本</title><style>body{{max-width:760px;margin:32px auto;padding:0 18px;background:#f5f6f1;color:#192923;font:15px/1.6 system-ui,sans-serif}}section{{background:white;border:1px solid #e5e9e2;border-radius:12px;padding:20px;margin:16px 0}}li{{padding:12px 0;border-bottom:1px solid #e5e9e2}}a{{color:#226c4b}}form{{display:inline-flex;align-items:end;gap:8px;margin:8px}}label{{display:grid;gap:4px;color:#718078;font-size:13px}}button{{border:0;border-radius:7px;padding:8px 11px;background:#226c4b;color:white;cursor:pointer}}.message{{color:#c45c4d}}</style>
<body><p><a href="/">← 返回账本</a> · <a href="/transactions/{transaction_id}">交易详情</a></p>
<section><h1>交易凭证</h1><p>图片或 PDF 会保存到当前账本。单个文件最大 10 MiB。</p><ul>{listing}</ul>
<form class="upload" action="/api/transactions/{transaction_id}/attachment"><label>上传凭证<input type="file" name="file" accept="image/*,application/pdf" required></label><button>上传</button></form><p class="message" role="status"></p></section>
<script>document.querySelectorAll('.upload').forEach(form=>form.addEventListener('submit',async event=>{{event.preventDefault();try{{const response=await fetch(form.action,{{method:form.dataset.method||'POST',body:new FormData(form)}});let data={{}};try{{data=await response.json()}}catch{{}}if(!response.ok)throw new Error(data.error||'附件操作失败');location.reload()}}catch(error){{document.querySelector('.message').textContent=error.message}}}}));
document.querySelectorAll('[data-delete]').forEach(button=>button.addEventListener('click',async()=>{{if(!confirm('删除这份凭证？'))return;try{{const response=await fetch('/api/transactions/{transaction_id}/attachment/'+button.dataset.delete,{{method:'DELETE'}});let data={{}};try{{data=await response.json()}}catch{{}}if(!response.ok)throw new Error(data.error||'删除失败');location.reload()}}catch(error){{document.querySelector('.message').textContent=error.message}}}}));</script></body></html>'''


def _render_receipt_attachment_page(transaction_id: int, attachment: dict) -> str:
    """展示图片或 PDF，并提供返回凭证列表的入口。"""
    filename = escape(str(attachment.get("filename", "凭证")))
    content_url = f"/transactions/{transaction_id}/attachments/{int(attachment['id'])}/content"
    media_type = str(attachment.get("content_type", ""))
    preview = (
        f'<img src="{content_url}" alt="{filename}" style="max-width:100%;height:auto">'
        if media_type.startswith("image/")
        else f'<iframe src="{content_url}" title="{filename}" style="width:100%;height:75vh;border:0"></iframe>'
    )
    return f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{filename} · 交易凭证</title><style>body{{max-width:1000px;margin:24px auto;padding:0 18px;background:#f5f6f1;color:#192923;font:15px/1.5 system-ui,sans-serif}}section{{background:white;padding:16px;border-radius:12px}}a{{color:#226c4b}}</style>
<body><p><a href="/transactions/{transaction_id}/attachments">← 返回全部凭证</a> · <a href="/transactions/{transaction_id}">交易详情</a></p><section><h1>{filename}</h1>{preview}</section></body></html>'''


def _category_budget_data(ledger: Ledger, month: str) -> dict[str, object]:
    """按月汇总实际分类消费，并补齐没有本月交易或尚未设置预算的分类。"""
    month = _month(month)
    summary = ledger.summary(month)
    category_totals = {str(item["category"]): item for item in summary["categories"]}
    budgets = category_budget_service.monthly_progress(ledger, month, include_inactive=True)
    budget_by_category = {str(item["category"]): item for item in budgets}
    with ledger._connection() as db:
        rows = db.execute(
            "SELECT category, MAX(has_expense) AS has_expense FROM ("
            "SELECT category, 1 AS has_expense FROM transactions "
            "WHERE kind = 'expense' AND category <> '' AND date LIKE ? "
            "UNION ALL "
            "SELECT s.category, 1 AS has_expense FROM splits s "
            "JOIN transactions t ON t.id = s.transaction_id "
            "WHERE t.kind = 'expense' AND s.category <> '' AND t.date LIKE ? "
            "UNION ALL "
            "SELECT category, 0 AS has_expense FROM budgets "
            "WHERE category <> '' AND month = ?"
            ") GROUP BY category ORDER BY category",
            (f"{month}-%", f"{month}-%", month),
        ).fetchall()
    categories = []
    for row in rows:
        category = str(row["category"])
        total = category_totals.get(category, {})
        budget = budget_by_category.get(category)
        spent_cents = int(total.get("net_expense_cents", 0))
        categories.append({
            "month": month,
            "category": category,
            "income": total.get("income", 0),
            "expenses": total.get("expenses", 0),
            "refund_cents": int(total.get("refund_cents", 0)),
            "net_expense_cents": spent_cents,
            "spent_cents": spent_cents,
            "spent": spent_cents / 100,
            "amount_cents": budget["amount_cents"] if budget else None,
            "amount": budget["amount"] if budget else None,
            "remaining_cents": budget["remaining_cents"] if budget else None,
            "remaining": budget["remaining"] if budget else None,
            "progress": budget["progress"] if budget else None,
            "active": bool(budget and budget.get("active", True)),
            "over_budget": bool(budget and budget.get("active", True) and budget["over_budget"]),
            "near_budget": bool(budget and budget.get("active", True) and budget["near_budget"]),
            "budgeted": budget is not None,
            "has_expense": bool(row["has_expense"]),
            "status": budget["status"] if budget else "尚未设置月预算",
        })
    return {"month": month, "categories": categories, "budgets": budgets, "summary": summary}


def _account_id(value: object) -> int:
    """解析正整数账户编号，供网页接口统一校验。"""
    if isinstance(value, bool):
        raise ValueError("账户编号须为正整数")
    if isinstance(value, int):
        account_id = value
    elif isinstance(value, str) and re.fullmatch(r"[0-9]+", value.strip()):
        account_id = int(value.strip())
    else:
        raise ValueError("账户编号须为正整数")
    if account_id <= 0:
        raise ValueError("账户编号须为正整数")
    return account_id


def _refund_connection(db_path: str) -> sqlite3.Connection:
    """为旧退款关联页准备独立记录表，避免混淆主账本的有符号金额。"""
    conn = database.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS refund_app_transactions (
            id TEXT PRIMARY KEY,
            date TEXT NOT NULL,
            description TEXT NOT NULL,
            category TEXT NOT NULL,
            kind TEXT NOT NULL CHECK (kind IN ('income', 'expense', 'refund')),
            amount_cents INTEGER NOT NULL CHECK (amount_cents > 0)
        );
        CREATE TABLE IF NOT EXISTS refund_app_links (
            refund_id TEXT PRIMARY KEY REFERENCES refund_app_transactions(id) ON DELETE CASCADE,
            expense_id TEXT NOT NULL REFERENCES refund_app_transactions(id) ON DELETE CASCADE
        );
        """
    )
    return conn


def _refund_transactions(conn: sqlite3.Connection) -> list[dict]:
    return [dict(row) for row in conn.execute(
        "SELECT id, date, description, category, kind, amount_cents "
        "FROM refund_app_transactions ORDER BY date, id"
    )]


def _refund_links(conn: sqlite3.Connection) -> list[dict]:
    return [dict(row) for row in conn.execute(
        "SELECT refund_id, expense_id FROM refund_app_links"
    )]


def _refund_detail_data(transaction_id: str, transactions: list[dict], links: list[dict]) -> dict:
    """返回退款应用中的交易详情及其关联记录。"""
    by_id = {str(item["id"]): item for item in transactions}
    transaction = by_id.get(transaction_id)
    if transaction is None:
        raise ValueError(f"找不到交易：{transaction_id}")

    linked_expense_id = next(
        (str(link["expense_id"]) for link in links if str(link["refund_id"]) == transaction_id),
        None,
    )
    linked_expense = by_id.get(linked_expense_id) if linked_expense_id is not None else None
    linked_refunds = [
        dict(by_id[str(link["refund_id"])])
        for link in links
        if str(link["expense_id"]) == transaction_id and str(link["refund_id"]) in by_id
    ]
    linked_refund_cents = sum(int(item["amount_cents"]) for item in linked_refunds)

    detail = dict(transaction)
    detail["linked_expense_id"] = linked_expense_id
    if transaction["kind"] == "expense":
        detail["linked_refunds"] = linked_refunds
        detail["linked_refund_cents"] = linked_refund_cents
        detail["net_expense_cents"] = max(0, int(transaction["amount_cents"]) - linked_refund_cents)
    return {
        "transaction": detail,
        "linked_expense_id": linked_expense_id,
        "linked_expense": dict(linked_expense) if linked_expense is not None else None,
        "linked_refunds": linked_refunds,
    }


def _render_refund_transaction_detail(detail: dict) -> str:
    """渲染退款交易关系和可用的解除关联操作。"""
    transaction = detail["transaction"]
    kind_labels = {"income": "收入", "expense": "支出", "refund": "退款"}
    amount = int(transaction["amount_cents"])
    fields = [
        ("摘要", transaction["description"]),
        ("日期", transaction["date"]),
        ("类型", kind_labels.get(transaction["kind"], transaction["kind"])),
        ("分类", transaction["category"]),
        ("金额", f"¥{amount / 100:.2f}"),
    ]
    field_rows = "".join(
        f"<dt>{escape(str(label))}</dt><dd>{escape(str(value))}</dd>"
        for label, value in fields
    )
    linked_expense = detail["linked_expense"]
    if transaction["kind"] == "refund":
        if linked_expense is None:
            relationship = "<p>尚未关联原支出。</p>"
        else:
            relationship = (
                "<p>原支出：{} · {} · ¥{:.2f}</p>"
                "<button type=\"button\" data-unlink-refund=\"{}\">解除关联</button>"
            ).format(
                escape(str(linked_expense["date"])),
                escape(str(linked_expense["description"])),
                int(linked_expense["amount_cents"]) / 100,
                escape(str(transaction["id"]), quote=True),
            )
    elif transaction["kind"] == "expense":
        refund_rows = "".join(
            "<li>{} · {} · ¥{:.2f} "
            "<button type=\"button\" data-unlink-refund=\"{}\">解除关联</button></li>".format(
                escape(str(refund["date"])),
                escape(str(refund["description"])),
                int(refund["amount_cents"]) / 100,
                escape(str(refund["id"]), quote=True),
            )
            for refund in detail["linked_refunds"]
        )
        if refund_rows:
            relationship = (
                "<p>原额 ¥{:.2f} · 累计退款 ¥{:.2f} · 实际支出 ¥{:.2f}</p>"
                "<ul>{}</ul>"
            ).format(
                amount / 100,
                int(transaction["linked_refund_cents"]) / 100,
                int(transaction["net_expense_cents"]) / 100,
                refund_rows,
            )
        else:
            relationship = "<p>尚无关联退款。</p>"
    else:
        relationship = "<p>此交易没有退款关联。</p>"

    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>交易详情 · 口袋账本</title>
<style>body{{margin:0;background:#f5f6f1;color:#192923;font:15px/1.5 system-ui,sans-serif}}main{{max-width:760px;margin:30px auto;padding:0 18px}}section{{background:#fff;border:1px solid #e5e9e2;border-radius:12px;padding:20px;margin:16px 0}}dl{{display:grid;grid-template-columns:90px 1fr;gap:8px}}dt{{color:#718078}}dd{{margin:0}}button{{border:0;border-radius:7px;padding:8px 11px;background:#226c4b;color:#fff;cursor:pointer}}a{{color:#226c4b}}li{{margin:10px 0}}#message{{color:#c45c4d}}</style></head>
<body><main><p><a href="/refund-links">← 返回退款关联</a></p><section><h1>交易详情</h1><dl>{field_rows}</dl></section>
<section><h2>退款关联</h2>{relationship}<p id="message" role="status" aria-live="polite"></p></section></main>
<script>document.querySelectorAll('[data-unlink-refund]').forEach(button=>button.addEventListener('click',async()=>{{const message=document.getElementById('message');try{{const response=await fetch('/api/refund-links?refund_id='+encodeURIComponent(button.dataset.unlinkRefund),{{method:'DELETE'}});const result=await response.json();if(!response.ok)throw new Error(result.error||'解除关联失败');location.reload();}}catch(error){{message.textContent=error.message;}}}}));</script></body></html>'''


_PAGE = r'''<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>口袋账本</title>
  <style>
    :root{color-scheme:light;--ink:#192923;--muted:#718078;--paper:#f5f6f1;--card:#fff;--line:#e5e9e2;--green:#226c4b;--pale:#e7f2eb;--red:#c45c4d;--gold:#d8a544}
    *{box-sizing:border-box}body{margin:0;background:var(--paper);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Noto Sans CJK SC",sans-serif}
    header{background:#173a2c;color:white;padding:22px max(22px,calc((100% - 1160px)/2));display:flex;align-items:center;justify-content:space-between;gap:20px}
    header h1{font-size:22px;letter-spacing:.03em;margin:0}header p{margin:4px 0 0;color:#c5d6cc;font-size:13px}.local{font-size:12px;background:#ffffff18;border:1px solid #ffffff30;border-radius:30px;padding:7px 12px;white-space:nowrap}
    main{max-width:1160px;margin:28px auto;padding:0 22px 50px}.toolbar{display:flex;justify-content:space-between;align-items:end;gap:16px;margin-bottom:20px}.toolbar h2{margin:0;font-size:20px}.toolbar label{font-size:13px;color:var(--muted);display:grid;gap:5px}
    input,select,button{font:inherit;border:1px solid var(--line);border-radius:8px;padding:9px 11px;background:#fff;color:var(--ink)}input:focus,select:focus{outline:2px solid #83b79a;outline-offset:1px}button{cursor:pointer;background:var(--green);border-color:var(--green);color:white;font-weight:600}button:hover{background:#174f36}button.small{padding:6px 9px;font-size:13px}
    .cards{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px;margin-bottom:8px}.card,.panel{background:var(--card);border:1px solid var(--line);border-radius:13px;box-shadow:0 2px 8px #253a2b08}.card{padding:18px 20px}.card span{display:block;color:var(--muted);font-size:13px}.card strong{display:block;margin-top:4px;font-size:25px;font-variant-numeric:tabular-nums}.card small{display:block;margin-top:5px;color:var(--muted);font-size:11px;line-height:1.45}.refund-status{margin:0 0 18px;color:var(--muted);font-size:12px}.income{color:var(--green)}.expense{color:var(--red)}.bill-link{color:var(--green);font-weight:600}.bill-metrics{display:flex;gap:22px;flex-wrap:wrap;color:var(--muted);font-size:13px}.bill-metrics b{color:var(--ink);font-size:16px;margin-left:5px}.bill-list{display:grid;gap:6px;margin-top:12px}.bill-row{display:grid;grid-template-columns:105px minmax(115px,1fr) auto minmax(250px,auto);gap:10px;align-items:center;border-top:1px solid var(--line);padding:9px 0;font-size:13px}.bill-row small{display:block;color:var(--muted);font-size:11px}.bill-state{font-size:12px;color:var(--muted)}.bill-confirm{display:grid;grid-template-columns:minmax(82px,100px) minmax(120px,130px) auto;align-items:end;gap:6px}.bill-confirm label{display:grid;gap:3px;color:var(--muted);font-size:11px}.bill-confirm input{min-width:0;width:100%;padding:6px;font-size:12px}.bill-confirm button{padding:7px 9px;font-size:12px;white-space:nowrap}
    .grid{display:grid;grid-template-columns:1.2fr .8fr;gap:16px;margin-bottom:16px}.panel{padding:19px 20px}.panel h3{margin:0 0 16px;font-size:16px}.trend{display:flex;align-items:stretch;gap:10px;min-height:164px;overflow-x:auto}.month-column{min-width:62px;flex:1;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;gap:7px;color:var(--muted);font-size:11px}.bars{height:118px;display:flex;align-items:flex-end;gap:4px}.bar{width:13px;border-radius:4px 4px 1px 1px;min-height:2px}.bar.in{background:#74aa86}.bar.out{background:#e49783}.legend{display:flex;gap:14px;color:var(--muted);font-size:12px;margin-top:12px}.legend i{display:inline-block;width:9px;height:9px;border-radius:3px;margin-right:5px}.trend-breakdown-wrap{overflow-x:auto;margin-top:12px}.trend-breakdown{width:100%;min-width:480px;border-collapse:collapse;font-size:11px}.trend-breakdown th,.trend-breakdown td{padding:6px 5px;border-top:1px solid var(--line);text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}.trend-breakdown th:first-child,.trend-breakdown td:first-child{text-align:left}.trend-breakdown th{font-size:10px;font-weight:500;color:var(--muted)}.trend-breakdown .trend-month small{display:block;color:var(--muted);font-size:10px}.trend-breakdown tr.selected{background:#f1f7f2}.trend-breakdown tr.no-cashflow td{color:var(--muted)}.trend-breakdown .net-value{font-weight:600}.category-list{display:grid;gap:13px}.category-note{margin:-8px 0 12px;color:var(--muted);font-size:12px}.category-row{display:grid;grid-template-columns:minmax(72px,1fr) minmax(50px,.8fr) auto;gap:10px;align-items:center;font-size:13px;padding:5px 6px;border-radius:7px}.category-row.near-budget{background:#fff8e8}.category-row.over-budget{background:#fff0ed}.category-name{min-width:0;overflow-wrap:anywhere}.category-budget-summary{display:grid;justify-items:end;gap:1px;text-align:right;font-variant-numeric:tabular-nums}.category-budget-summary b{font-size:12px;color:var(--ink);white-space:nowrap}.category-budget-summary small{font-size:10px;color:var(--muted);white-space:nowrap}.category-budget-summary small.over{color:var(--red)}.track,.progress{background:#edf0eb;border-radius:99px;height:8px;overflow:hidden}.fill{height:100%;background:#5c9b72;border-radius:99px}.category-row .fill.over{background:var(--red)}
    .lower{display:grid;grid-template-columns:1fr 310px;gap:16px;align-items:start}.section-head{display:flex;justify-content:space-between;align-items:center;gap:12px;margin-bottom:14px}.section-head h3{margin:0}.filters{display:flex;gap:8px}.filters input{min-width:150px}.table-wrap{overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:13px}th{text-align:left;color:var(--muted);font-weight:500;padding:10px 8px;border-bottom:1px solid var(--line)}td{padding:10px 8px;border-bottom:1px solid #edf0eb;vertical-align:middle}td.amount{text-align:right;font-variant-numeric:tabular-nums;font-weight:600;white-space:nowrap}td input{width:130px;padding:6px 8px;font-size:13px}.empty{text-align:center;color:var(--muted);padding:28px}.transaction-detail{display:inline-block;margin-left:8px;color:var(--green);font-size:12px;white-space:nowrap}.account-balances{display:flex;gap:12px;flex-wrap:wrap}.account-balance{display:grid;gap:5px;min-width:155px;padding:13px 16px;border:1px solid var(--line);border-radius:10px;color:var(--ink);text-decoration:none}.account-balance span{color:var(--muted);font-size:13px}.account-balance strong{font-size:20px;font-variant-numeric:tabular-nums}.transaction-form{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;align-items:end}.transaction-form label{display:grid;gap:5px;color:var(--muted);font-size:13px}.transaction-form button{min-height:42px}.transaction-splits{grid-column:1/-1;min-width:0;border:1px solid var(--line);border-radius:9px;padding:12px}.transaction-splits legend{padding:0 6px;color:var(--ink);font-weight:600}.transaction-split-rows{display:grid;gap:9px}.transaction-split-row{display:grid;grid-template-columns:1fr 1fr 1.5fr auto;align-items:end;gap:9px}.transaction-split-row label{display:grid;gap:4px;color:var(--muted);font-size:12px}.transaction-split-row button{min-height:38px}.transaction-splits p{margin:0 0 10px;color:var(--muted);font-size:12px}.transaction-split-total{color:var(--ink)!important}.transaction-split-total output{font-weight:700;font-variant-numeric:tabular-nums}.split-actions{display:flex;gap:8px;margin-top:10px}.transaction-form button.secondary{background:#fff;border-color:var(--line);color:var(--ink)}
    .side{display:grid;gap:16px}.form-row{display:flex;gap:8px;margin:12px 0}.form-row input{min-width:0;width:100%}.form-row button{white-space:nowrap}.form-row input[readonly]{background:#f5f6f1;color:var(--muted)}.rule-list{display:grid;gap:8px;color:#4e5e54;font-size:13px}.budget-list{display:grid;gap:14px}.budget-item header{background:none;color:var(--ink);padding:0;display:flex;align-items:center;justify-content:space-between;gap:8px;font-size:13px}.budget-item small{color:var(--muted)}.budget-item .progress{margin:7px 0 3px}.budget-item .fill{background:var(--gold)}.budget-item.near .fill{background:#d8a544}.budget-item.over .fill{background:var(--red)}.budget-item .budget-actions{display:flex;align-items:center;gap:5px}.budget-item .budget-actions b{font-variant-numeric:tabular-nums;white-space:nowrap}.budget-item button{padding:4px 7px;font-size:11px}.budget-item button.danger{background:#fff;border-color:#e6b9b2;color:var(--red)}.budget-item button.danger:hover{background:#fff0ed}#message{position:fixed;right:22px;bottom:20px;background:#173a2c;color:white;padding:11px 16px;border-radius:9px;box-shadow:0 4px 18px #0002;display:none;max-width:calc(100vw - 44px)}
    .forecast-note{margin:-8px 0 14px;color:var(--muted);font-size:12px}.forecast-metrics{display:flex;gap:22px;flex-wrap:wrap;margin-bottom:14px;color:var(--muted);font-size:13px}.forecast-metrics b{display:block;color:var(--ink);font-size:18px;font-variant-numeric:tabular-nums}.forecast-table{min-width:680px}.forecast-table td:first-child{white-space:nowrap;font-weight:600}.forecast-events{display:grid;gap:5px;min-width:200px}.forecast-event{display:flex;align-items:center;gap:7px}.forecast-event .tag{border-radius:99px;padding:2px 7px;font-size:11px;white-space:nowrap}.forecast-event .tag.actual{background:#e7f2eb;color:var(--green)}.forecast-event .tag.planned{background:#fff5dc;color:#96670c}.forecast-event .event-amount{margin-left:auto;font-variant-numeric:tabular-nums;white-space:nowrap}.forecast-change,.forecast-close{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}.forecast-change{font-weight:600}.forecast-change.neutral{color:var(--muted)}.forecast-close{font-weight:700}
    .savings-goal-list{display:grid;gap:14px}.savings-goal{display:grid;gap:7px}.savings-goal-heading{display:flex;justify-content:space-between;align-items:baseline;gap:12px}.savings-goal-heading strong{overflow-wrap:anywhere}.savings-goal-heading span,.savings-goal small{color:var(--muted);font-size:12px}.savings-goal-track{height:9px;background:#edf0eb;border-radius:99px;overflow:hidden}.savings-goal-fill{height:100%;background:#5c9b72;border-radius:99px}.savings-goal.completed .savings-goal-fill{background:var(--gold)}
    .uncategorized-form{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;align-items:end}.uncategorized-form label,.uncategorized-target{display:grid;gap:4px;color:var(--muted);font-size:12px}.uncategorized-form input,.uncategorized-target select{min-width:0;width:100%}.uncategorized-preview{margin-top:14px}.uncategorized-summary{margin:0 0 10px;color:var(--muted);font-size:13px}.uncategorized-actions{display:flex;gap:8px;align-items:end;margin-top:12px}.uncategorized-actions button.secondary{background:#fff;border-color:var(--line);color:var(--ink)}.uncategorized-error{margin:10px 0 0;color:var(--red);font-size:13px}
    @media(max-width:850px){.cards{grid-template-columns:repeat(2,minmax(0,1fr))}.grid,.lower{grid-template-columns:1fr}.side{grid-template-columns:1fr 1fr}.transaction-form{grid-template-columns:repeat(2,minmax(0,1fr))}.bill-row{grid-template-columns:85px minmax(100px,1fr) auto}.bill-confirm{grid-column:2/4;width:100%}}@media(max-width:580px){header{padding:18px 16px}main{padding:0 14px 32px;margin-top:20px}.toolbar{align-items:start}.cards{gap:8px}.card{padding:13px 12px}.card strong{font-size:19px}.side{grid-template-columns:1fr}.transaction-form,.uncategorized-form{grid-template-columns:1fr}.transaction-split-row{grid-template-columns:1fr 1fr}.transaction-split-row label:nth-child(3){grid-column:1/3}.filters{flex:1}.filters input{min-width:80px;width:100%}.section-head{align-items:flex-start;flex-direction:column}.panel{padding:16px}.bill-row{grid-template-columns:72px 1fr auto}.bill-confirm{grid-column:1/4;grid-template-columns:1fr 1fr}.bill-confirm button{grid-column:1/3}}
  </style>
</head>
<body>
  <header><div><h1>口袋账本</h1><p>导入账单，及时看清收支与预算</p></div><div><a class="local" href="/category-budgets" style="color:white;text-decoration:none;margin-right:8px">分类预算</a><a class="local" href="/annual-tax-summary" style="color:white;text-decoration:none;margin-right:8px">年度报税清单</a><a class="local" href="/merchants" style="color:white;text-decoration:none;margin-right:8px">商家汇总</a><a id="duplicate-review-link" class="local" href="/duplicate-review" style="color:white;text-decoration:none;margin-right:8px">重复交易核对</a><a id="recurring-charges-link" class="local" href="/recurring-charges" style="color:white;text-decoration:none;margin-right:8px">月度重复扣款</a><a class="local" href="/import-transactions" style="color:white;text-decoration:none;margin-right:8px">导入银行账单</a><a class="local" href="/statement-reconciliation" style="color:white;text-decoration:none;margin-right:8px">流水核对</a><a class="local" href="/spending-calendar" style="color:white;text-decoration:none;margin-right:8px">每日收支月历</a><a class="local" href="/transfers" style="color:white;text-decoration:none;margin-right:8px">账户与转账</a><a class="local" href="/bills" style="color:white;text-decoration:none;margin-right:8px">固定账单</a><a class="local" href="/savings-goals" style="color:white;text-decoration:none;margin-right:8px">储蓄目标</a><a class="local" href="/shared-expenses" style="color:white;text-decoration:none;margin-right:8px">聚餐旅行结算</a><span class="local">● 数据保存在本机</span></div></header>
  <main>
    <div class="toolbar"><div><h2>收支概览</h2><a id="month-category-comparison-link" class="bill-link" href="/month-category-comparison">比较两个月分类</a></div><label>统计月份<input id="month" type="month"></label></div>
    <section class="cards" aria-label="月度收支"><article class="card"><span>本月收入</span><strong class="income" id="income">¥0.00</strong></article><article class="card"><span>本月支出</span><strong class="expense" id="expenses">¥0.00</strong></article><article class="card"><span>本月结余</span><strong id="net">¥0.00</strong></article><article class="card"><span>实际消费（归原消费月）</span><strong class="expense" id="actualConsumption">¥0.00</strong><small id="consumptionDetail">原消费 ¥0.00 · 已关联退款 ¥0.00</small></article></section>
    <p class="refund-status" id="refundStatus" aria-live="polite">本月到账退款 ¥0.00 · 原消费关联待退款 ¥0.00（待退款不计入已到账现金）</p>
    <section class="grid"><article class="panel"><h3>近六个月收支</h3><div class="trend" id="trend"></div><div class="legend"><span><i style="background:#74aa86"></i>收入</span><span><i style="background:#e49783"></i>支出</span></div><div class="trend-breakdown-wrap" id="trendBreakdown"></div></article><article class="panel"><h3>本月分类净消费</h3><p class="category-note">按各分类支出扣除关联退款后展示；达到预算 80% 或超额时会标记。</p><div class="category-list" id="categories"></div></article></section>
    <section class="panel"><div class="section-head"><h3>固定账单与未来安排 <span class="bill-state" id="billMonthLabel"></span></h3><a class="bill-link" href="/bills">管理账单</a></div><div class="bill-metrics" id="billSummary"></div><div class="bill-list" id="upcomingBills"></div></section>
    <section class="panel"><div class="section-head"><h3>账户余额</h3><a class="bill-link" href="/transfers">管理账户与转账</a></div><div class="account-balances" id="accountBalances"><span class="empty">尚未建立账户</span></div></section>
    <section class="panel" aria-label="储蓄目标进度"><div class="section-head"><h3>储蓄目标</h3><a class="bill-link" href="/savings-goals">管理储蓄目标</a></div><div class="savings-goal-list" id="savingsGoals" aria-live="polite"><p class="empty">正在加载储蓄目标…</p></div></section>
    <section class="panel" aria-label="月度现金流预测"><div class="section-head"><h3>本月余额预测</h3><a class="bill-link" href="/bills">管理固定账单</a></div><p class="forecast-note">结合当前账本余额、已记录交易和未支付固定账单，按日期展示预计余额；实际交易与计划账单分别标记。</p><div class="forecast-metrics" id="forecastMetrics" aria-live="polite"></div><div class="table-wrap"><table class="forecast-table"><thead><tr><th>日期</th><th>当日收支</th><th>期初余额</th><th style="text-align:right">当日变动</th><th style="text-align:right">日末余额</th></tr></thead><tbody id="forecastDays"><tr><td class="empty" colspan="5">正在计算预测…</td></tr></tbody></table></div></section>
    <section class="panel"><h3>记录一笔收支</h3><form class="transaction-form" id="transactionForm"><label>收支<select name="direction"><option value="expense">支出</option><option value="income">收入</option></select></label><label>日期<input name="date" type="date" required></label><label>说明<input name="description" maxlength="300" placeholder="例如：午餐" required></label><label>金额（元）<input name="amount" type="number" min="0.01" step="0.01" placeholder="50.00" required></label><label>默认分类<input name="category" placeholder="例如：餐饮" required></label><label>账户<select name="account_id"><option value="">不指定账户</option></select></label><label>小票图片（可多选）<input id="transactionAttachments" type="file" name="attachments" accept="image/*" multiple><small>交易保存后会逐张上传，单张不超过 10 MiB。</small></label><button id="enableTransactionSplits" class="secondary" type="button">按分类拆分</button><fieldset class="transaction-splits" id="transactionSplits" hidden><legend>按分类拆分</legend><p>拆分金额合计需与交易金额一致，月度分类统计将按拆分计算。</p><div class="transaction-split-rows" id="transactionSplitRows"></div><p class="transaction-split-total">已拆分金额：<output id="transactionSplitTotal">¥0.00</output></p><p id="transactionSplitStatus" role="status" aria-live="polite">输入交易金额和各分类金额后自动核对。</p><div class="split-actions"><button id="addTransactionSplit" class="secondary" type="button">添加分类</button><button id="cancelTransactionSplits" class="secondary" type="button">取消拆分</button></div></fieldset><button>保存收支</button></form></section>
    <section class="lower" id="transactions"><article class="panel"><div class="section-head"><h3>交易明细</h3><div class="filters"><a class="transaction-detail" id="exportTransactions" href="/export.csv">导出交易 CSV</a><a class="transaction-detail" id="exportSplits" href="/export-splits.csv">导出拆分 CSV</a><input id="search" type="search" placeholder="搜索摘要" aria-label="搜索摘要"><select id="categoryFilter" aria-label="按分类筛选"><option value="">全部分类</option></select></div></div><div class="table-wrap"><table><thead><tr><th>日期</th><th>摘要</th><th>分类</th><th>账户</th><th style="text-align:right">金额</th><th></th></tr></thead><tbody id="transactionRows"></tbody></table></div></article>
      <aside class="side"><section class="panel"><div class="section-head"><h3>预算进度</h3><a class="bill-link" href="/category-budgets">管理分类预算</a></div><div class="budget-list" id="budgets"></div><form class="form-row" id="budgetForm"><input name="category" placeholder="分类" required aria-label="预算分类"><input name="amount" type="number" min="0.01" step="0.01" placeholder="月预算" required aria-label="月预算金额"><button class="small">设置</button><button class="small danger" id="cancelBudgetEdit" type="button" hidden>取消</button></form></section>
      <section class="panel"><h3>自动分类规则</h3><form class="form-row" id="ruleForm"><input name="keyword" placeholder="摘要关键词" required aria-label="摘要关键词"><input name="category" placeholder="分类" required aria-label="规则分类"><button class="small">添加</button></form><div class="rule-list" id="rules"></div></section>
      <section class="panel"><h3>批量归类未分类交易</h3><p class="category-note">按摘要关键词和可选日期范围预览匹配项，确认后统一归入已有分类。</p><form class="uncategorized-form" id="uncategorizedPreviewForm"><label>摘要关键词<input name="keyword" maxlength="300" required></label><label>开始日期<input name="from_date" type="date"></label><label>结束日期<input name="to_date" type="date"></label><button>预览交易</button></form><div class="uncategorized-preview" id="uncategorizedPreview" hidden><p class="uncategorized-summary" id="uncategorizedSummary"></p><div class="table-wrap"><table><thead><tr><th>日期</th><th>摘要</th><th>金额</th></tr></thead><tbody id="uncategorizedRows"></tbody></table></div><div class="uncategorized-actions"><label class="uncategorized-target">目标分类<select id="uncategorizedCategory"></select></label><button id="confirmUncategorized" type="button">确认批量归类</button><button id="cancelUncategorized" class="secondary" type="button">取消预览</button></div><p class="uncategorized-error" id="uncategorizedError" role="alert" hidden></p></div></section></aside>
    </section>
  </main><div id="message" role="status"></div>
<script>
const $ = (id) => document.getElementById(id);
const month = $('month');
const initialQuery = new URLSearchParams(location.search);
let requestedCategory = initialQuery.get('category') || '';
document.getElementById('search').value = initialQuery.get('q') || '';
month.value = initialQuery.get('month') || new Date().toISOString().slice(0, 7);
const transactionForm = $('transactionForm');
transactionForm.elements.date.value = new Date().toISOString().slice(0, 10);
const transactionSplits = $('transactionSplits');
const transactionSplitRows = $('transactionSplitRows');
function amountToCents(value) {
  const match = String(value ?? '').trim().match(/^(\d+)(?:\.(\d{1,2}))?$/);
  if (!match) return null;
  return Number(match[1]) * 100 + Number((match[2] || '').padEnd(2, '0'));
}
function updateSplitTotal() {
  const amounts = Array.from(transactionSplitRows.querySelectorAll('[data-split-amount]'), input => amountToCents(input.value));
  const total = amounts.reduce((sum, amount) => sum + (amount ?? 0), 0);
  $('transactionSplitTotal').textContent = money(total / 100);
  const status = $('transactionSplitStatus'), target = amountToCents(transactionForm.elements.amount.value);
  if (amounts.some(amount => amount === null) || target === null) {
    status.textContent = '请输入有效金额，精确到分。';
    status.dataset.state = 'invalid';
  } else if (total === target) {
    status.textContent = '拆分金额与交易金额一致，可以保存。';
    status.dataset.state = 'matched';
  } else {
    const difference = Math.abs(target - total);
    status.textContent = `${total < target ? '还差' : '超出'} ${money(difference / 100)}。`;
    status.dataset.state = 'mismatch';
  }
  return amounts.every(amount => amount !== null) && target !== null && total === target;
}
function updateSplitRowButtons() {
  const removable = transactionSplitRows.children.length > 2;
  transactionSplitRows.querySelectorAll('[data-remove-split]').forEach(button => { button.disabled = !removable; });
}
function addTransactionSplitRow() {
  const row = document.createElement('div');
  row.className = 'transaction-split-row';
  row.innerHTML = '<label>分类<input data-split-category maxlength="80" required></label><label>金额（元）<input data-split-amount type="number" min="0.01" step="0.01" required></label><label>备注<input data-split-note maxlength="200" placeholder="可选"></label><button class="secondary" type="button" data-remove-split>删除</button>';
  row.querySelector('[data-split-amount]').addEventListener('input', updateSplitTotal);
  row.querySelector('[data-remove-split]').addEventListener('click', () => { row.remove(); updateSplitRowButtons(); updateSplitTotal(); });
  transactionSplitRows.append(row);
  updateSplitRowButtons();
  updateSplitTotal();
}
$('enableTransactionSplits').addEventListener('click', () => {
  transactionSplits.hidden = false;
  if (!transactionSplitRows.children.length) { addTransactionSplitRow(); addTransactionSplitRow(); }
  updateSplitTotal();
});
$('addTransactionSplit').addEventListener('click', addTransactionSplitRow);
$('cancelTransactionSplits').addEventListener('click', () => {
  transactionSplits.hidden = true;
  transactionSplitRows.replaceChildren();
  updateSplitTotal();
});
transactionForm.elements.amount.addEventListener('input', updateSplitTotal);
function updateSplitAvailability() {
  const expense = transactionForm.elements.direction.value === 'expense';
  $('enableTransactionSplits').disabled = !expense;
  transactionSplits.disabled = !expense;
  if (!expense) transactionSplits.hidden = true;
}
transactionForm.elements.direction.addEventListener('change', updateSplitAvailability);
updateSplitAvailability();
let timer;
function esc(value) { return String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
function money(value) { return '¥' + Number(value || 0).toLocaleString('zh-CN', {minimumFractionDigits:2, maximumFractionDigits:2}); }
function notice(text, link=null, duration=2800) { const box=$('message'); box.replaceChildren(document.createTextNode(text)); if(link){const anchor=document.createElement('a');anchor.href=link.href;anchor.textContent=link.text;anchor.style.color='white';anchor.style.textDecoration='underline';box.append(' ',anchor);} box.style.display='block'; clearTimeout(timer); timer=setTimeout(()=>box.style.display='none',duration); }
async function api(path, options={}) {
  const headers={...options.headers};
  if(!(options.body instanceof FormData)&&!headers['Content-Type'])headers['Content-Type']='application/json';
  const response=await fetch(path,{...options,headers});
  const body=await response.json();
  if(!response.ok) throw new Error(body.error || '请求失败');
  return body;
}
function drawSavingsGoals(goals) {
  const box = $('savingsGoals');
  if (!Array.isArray(goals) || !goals.length) {
    box.innerHTML = '<p class="empty">还没有储蓄目标。</p>';
    return;
  }
  box.innerHTML = goals.map(goal => {
    const saved = Number(goal.saved_amount_cents || 0);
    const target = Number(goal.target_amount_cents || 0);
    const remaining = Number(goal.remaining_amount_cents ?? Math.max(0, target - saved));
    const percent = Math.max(0, Math.min(100, Number(goal.progress_percent || 0)));
    const completed = Boolean(goal.completed);
    const status = completed ? '已完成' : `还差 ${money(remaining / 100)}`;
    const targetDate = goal.target_date ? `目标日期 ${esc(goal.target_date)}` : '未设置期限';
    return `<article class="savings-goal${completed ? ' completed' : ''}"><div class="savings-goal-heading"><strong>${esc(goal.name)}</strong><span>${status}</span></div><div class="savings-goal-track" role="progressbar" aria-label="${esc(goal.name)}进度" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(percent)}"><div class="savings-goal-fill" style="width:${percent}%"></div></div><small>${money(saved / 100)} / ${money(target / 100)} · ${percent.toFixed(1)}% · ${targetDate}</small></article>`;
  }).join('');
}
async function refreshSavingsGoals() {
  try {
    const data = await api('/api/savings-goals');
    drawSavingsGoals(data.goals);
  } catch (error) {
    $('savingsGoals').innerHTML = `<p class="empty">${esc(error.message)}</p>`;
  }
}
async function refresh() {
  $('month-category-comparison-link').href='/month-category-comparison?month='+encodeURIComponent(month.value);
  $('recurring-charges-link').href='/recurring-charges?month='+encodeURIComponent(month.value);
  $('exportTransactions').href='/export.csv?month='+encodeURIComponent(month.value);
  $('exportSplits').href='/export-splits.csv?month='+encodeURIComponent(month.value);
  const params=new URLSearchParams({month:month.value,category:$('categoryFilter').value||requestedCategory,q:$('search').value});
  try {
    const [data,accountData,forecastData]=await Promise.all([api('/api/dashboard?'+params),api('/api/accounts'),api('/api/cashflow-forecast?month='+encodeURIComponent(month.value))]);
    $('income').textContent=money(data.summary.income); $('expenses').textContent=money(data.summary.expenses); $('net').textContent=money(data.summary.net);
    $('net').className=data.summary.net<0?'expense':'income';
    const consumption=data.summary.consumption, cashflow=data.summary.cashflow;
    $('actualConsumption').textContent=money(consumption.net_expense_cents/100);
    $('consumptionDetail').textContent=`原消费 ${money(consumption.gross_expense_cents/100)} · 已关联退款 ${money(consumption.refund_cents/100)}`;
    $('refundStatus').textContent=`本月到账退款 ${money(cashflow.refund_cents/100)} · 原消费关联待退款 ${money(consumption.pending_refund_cents/100)}（待退款不计入已到账现金）`;
    drawAccounts(accountData.accounts);
    drawCashflowForecast(forecastData);
    drawTrend(data.trend); drawCategories(data.category_budget_overview); drawTransactions(data.transactions); drawRecurringBills(data.recurring_bills,accountData.accounts,data.summary.categories);
    drawBudgets(data.budgets); drawRules(data.rules); drawCategoryFilter(data.summary.categories,data.transactions); requestedCategory='';
  } catch(error) { notice(error.message); }
}
function drawCashflowForecast(data) {
  const days=Array.isArray(data.days)?[...data.days].sort((a,b)=>String(a.date).localeCompare(String(b.date))):[];
  if(!days.length){$('forecastMetrics').replaceChildren();$('forecastDays').innerHTML='<tr><td class="empty" colspan="5">本月暂无可用的余额预测</td></tr>';return;}
  let plannedIncome=0,plannedExpense=0;
  for(const day of days)for(const event of day.events||[]){
    if(event.source!=='planned')continue;
    const amount=Number(event.amount_cents||0);
    if(amount>0)plannedIncome+=amount;else if(amount<0)plannedExpense-=amount;
  }
  const opening=Number(days[0].opening_balance_cents||0),closing=Number(days[days.length-1].closing_balance_cents||0);
  $('forecastMetrics').innerHTML=`<span>月初余额<b>${money(opening/100)}</b></span><span>计划收入<b class="income">${money(plannedIncome/100)}</b></span><span>计划支出<b class="expense">${money(plannedExpense/100)}</b></span><span>预计月末余额<b class="${closing<0?'expense':'income'}">${money(closing/100)}</b></span>`;
  $('forecastDays').innerHTML=days.map(day=>{
    const events=(day.events||[]).map(event=>{
      const actual=event.source==='actual',amount=Number(event.amount_cents||0),inflow=amount>0,outflow=amount<0;
      const kindLabel=event.kind==='refund'?'退款':event.kind==='refund_pending'?'待退款':inflow?'收入':outflow?'支出':'收支';
      const label=event.description||event.name||event.label||'收支记录';
      const sign=inflow?'+':outflow?'−':'';
      return `<div class="forecast-event"><span class="tag ${actual?'actual':'planned'}">${actual?'实际交易':'计划账单'}</span><span>${esc(label)} · ${kindLabel}</span><b class="event-amount ${inflow?'income':outflow?'expense':''}">${sign}${money(Math.abs(amount)/100)}</b></div>`;
    }).join('')||'<span class="bill-state">无收支</span>';
    const openingCents=Number(day.opening_balance_cents||0),closingCents=Number(day.closing_balance_cents||0);
    const change=Number(day.net_change_cents??(closingCents-openingCents));
    const changeClass=change<0?'expense':change>0?'income':'neutral',changeSign=change<0?'−':change>0?'+':'';
    return `<tr><td>${esc(day.date)}</td><td><div class="forecast-events">${events}</div></td><td>${money(openingCents/100)}</td><td class="forecast-change ${changeClass}">${changeSign}${money(Math.abs(change)/100)}</td><td class="forecast-close">${money(closingCents/100)}</td></tr>`;
  }).join('');
}
function drawAccounts(accounts) {
  const select=transactionForm.elements.account_id, selected=select.value;
  select.innerHTML='<option value="">不指定账户</option>'+accounts.map(a=>`<option value="${a.id}">${esc(a.name)}</option>`).join('');
  if(accounts.some(a=>String(a.id)===selected))select.value=selected;
  $('accountBalances').innerHTML=accounts.length?accounts.map(a=>`<a class="account-balance" href="/transfers?account_id=${encodeURIComponent(a.id)}"><span>${esc(a.name)}</span><strong>${money(a.current_balance_cents/100)}</strong></a>`).join(''):'<span class="empty">尚未建立账户，<a href="/transfers">先添加账户</a></span>';
}
function drawTrend(items) {
  const max=Math.max(1,...items.flatMap(x=>[x.income,x.expenses]));
  $('trend').innerHTML=items.map(item=>`<div class="month-column"><div class="bars"><div class="bar in" title="收入 ${money(item.income)}" style="height:${Math.max(2,item.income/max*112)}px"></div><div class="bar out" title="支出 ${money(item.expenses)}" style="height:${Math.max(2,item.expenses/max*112)}px"></div></div><span>${esc(item.month.slice(5))}月</span></div>`).join('');
  $('trendBreakdown').innerHTML=items.length?`<table class="trend-breakdown"><thead><tr><th scope="col">月份</th><th scope="col">收入</th><th scope="col">到账退款</th><th scope="col">支出</th><th scope="col">净现金流</th></tr></thead><tbody>${items.map(item=>{
    const cashflow=item.cashflow||{},income=Number(cashflow.income_cents||0),refund=Number(cashflow.refund_cents||0),expense=Math.abs(Number(cashflow.expense_cents||0)),net=Number(cashflow.net_cents??(income+refund-expense));
    const hasCashflow=income!==0||refund!==0||expense!==0||net!==0,hasTransactions=Boolean(item.has_transactions),state=!hasTransactions?'暂无交易记录':hasCashflow?'':'有记录，暂无已到账现金流',classes=[item.month===month.value?'selected':'',hasCashflow?'':'no-cashflow'].filter(Boolean).join(' ');
    return `<tr class="${classes}"><th scope="row" class="trend-month">${esc(item.month)}${state?`<small>${state}</small>`:''}</th><td>${money(income/100)}</td><td>${money(refund/100)}</td><td>${money(expense/100)}</td><td class="net-value ${net<0?'expense':net>0?'income':''}">${net<0?'−':''}${money(Math.abs(net)/100)}</td></tr>`;
  }).join('')}</tbody></table>`:'<p class="empty">暂无月度收支数据</p>';
}
function drawCategories(items) {
  if(!items.length){$('categories').innerHTML='<p class="empty">本月暂无分类消费或预算</p>';return;}
  const max=Math.max(1,...items.map(item=>Number(item.spent_cents||0)));
  $('categories').innerHTML=[...items].sort((a,b)=>Number(b.spent_cents||0)-Number(a.spent_cents||0)||a.category.localeCompare(b.category)).map(item=>{
    const spent=Number(item.spent_cents||0),budgeted=item.budget_cents!==null,progress=budgeted?Number(item.progress||0):0;
    const over=budgeted&&Boolean(item.over_budget),near=budgeted&&!over&&progress>=.8;
    const fillWidth=budgeted?Math.min(100,Math.max(0,progress*100)):spent/max*100;
    const budgetSummary=budgeted?`预算 ${money(Number(item.budget_cents)/100)} · ${item.status}`:'未设置预算';
    const href=`/?month=${encodeURIComponent(month.value)}&category=${encodeURIComponent(item.category)}#transactions`;
    return `<a class="category-row ${over?'over-budget':near?'near-budget':''}" href="${href}" data-category-drilldown title="${esc(item.category)}：${budgetSummary}，实际 ${money(spent/100)}"><span class="category-name">${esc(item.category)}</span><div class="track" role="progressbar" aria-label="${esc(item.category)}预算使用进度" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(progress*100)}"><div class="fill ${over?'over':''}" style="width:${fillWidth}%"></div></div><span class="category-budget-summary"><b>实际 ${money(spent/100)}</b><small class="${over?'over':''}">${esc(budgetSummary)}</small></span></a>`;
  }).join('');
}
function drawTransactions(items) {
  $('transactionRows').innerHTML=items.length?items.map(t=>{
    const detailLink=`<a class="transaction-detail" href="/transactions/${t.id}">详情</a>`;
    const splitControls=t.amount<0?`<button class="small" data-expand-splits="${t.id}" aria-expanded="false">查看拆分</button>`:'';
    const receiptLink=t.receipt_url?`<a class="transaction-detail" href="/transactions/${t.id}#attachments">凭证${t.attachment_count>1?` (${t.attachment_count})`:''}</a>`:'';
    const detailRow=t.amount<0?`<tr id="split-detail-row-${t.id}" hidden><td colspan="6"><div id="split-detail-${t.id}"></div></td></tr>`:'';
    return `<tr><td>${esc(t.date)}</td><td>${esc(t.description)}</td><td><input aria-label="修改${esc(t.description)}的分类" value="${esc(t.category)}" data-category="${t.id}"></td><td>${t.account_id==null?'未指定':`<a href="/transfers?account_id=${encodeURIComponent(t.account_id)}">${esc(t.account_name)}</a>`}</td><td class="amount ${t.amount<0?'expense':'income'}">${t.amount<0?'−':'+'}${money(Math.abs(t.amount))}</td><td><button class="small" data-save="${t.id}">保存</button>${detailLink}${splitControls}${receiptLink}</td></tr>${detailRow}`;
  }).join(''):'<tr><td class="empty" colspan="6">没有符合条件的交易</td></tr>';
  document.querySelectorAll('[data-expand-splits]').forEach(button=>button.addEventListener('click',async()=>{
    const id=button.dataset.expandSplits, row=$(`split-detail-row-${id}`), content=$(`split-detail-${id}`);
    if(!row.hidden){row.hidden=true;button.setAttribute('aria-expanded','false');button.textContent='查看拆分';return;}
    row.hidden=false;button.setAttribute('aria-expanded','true');button.textContent='收起明细';
    if(content.dataset.loaded==='true')return;
    content.textContent='正在读取拆分明细…';
    try {
      const data=await api(`/api/transactions/${id}`);
      const refund=data.refund_detail;
      const refundNote=refund&&refund.linked_refunds.length?`<p>已关联 ${refund.linked_refunds.length} 笔退款，共 ${money(refund.linked_refund_cents/100)}。退款按原消费分类归属，已拆分交易按拆分金额比例分配。到账月份计入现金流一次。</p>`:'';
      const rows=data.splits.map(split=>`<li>${esc(split.category)}：${money(split.amount_cents/100)}${split.note?`（${esc(split.note)}）`:''}</li>`).join('');
      content.innerHTML=data.splits.length?`${refundNote}<ul>${rows}</ul><button class="small danger" data-cancel-splits="${id}">取消拆分</button>`:`<p>这笔支出尚未拆分。原始金额 ${money(Math.abs(data.transaction.signed_amount_cents)/100)} 仍只计入一次。</p>${refundNote}`;
      content.dataset.loaded='true';
      const cancel=content.querySelector('[data-cancel-splits]');
      if(cancel)cancel.addEventListener('click',async()=>{
        if(!confirm('取消拆分并恢复原始分类统计？'))return;
        try{await api(`/api/transactions/${id}/splits`,{method:'DELETE'});notice('拆分已取消');refresh();}
        catch(error){notice(error.message);}
      });
    } catch(error) { content.textContent=error.message; }
  }));
  document.querySelectorAll('[data-save]').forEach(button=>button.addEventListener('click',async()=>{
    const id=button.dataset.save, input=document.querySelector(`[data-category="${id}"]`);
    try { await api('/api/category',{method:'POST',body:JSON.stringify({id:Number(id),category:input.value})}); notice('分类已更新'); refresh(); } catch(error) { notice(error.message); }
  }));
}
function drawBudgets(items) {
  $('budgets').innerHTML=items.length?items.map(b=>{
    const progress=Number(b.progress)||0,remaining=Number(b.remaining??(Number(b.amount)-Number(b.spent))),over=progress>1,near=!over&&progress>=.8;
    const status=over?`超支提醒：超出 ${money(Math.abs(remaining))}`:near?`接近预算：剩余 ${money(remaining)}`:`剩余 ${money(remaining)}`;
    return `<div class="budget-item ${over?'over':near?'near':''}"><header><span>${esc(b.category)}</span><span class="budget-actions"><b>${money(b.spent)} / ${money(b.amount)}</b><button class="small" data-edit-budget="${esc(b.category)}" data-amount="${Number(b.amount)}" aria-label="编辑${esc(b.category)}预算">编辑</button><button class="small danger" data-delete-budget="${esc(b.category)}" aria-label="删除${esc(b.category)}预算">删除</button></span></header><div class="progress"><div class="fill" style="width:${Math.min(100,progress*100)}%"></div></div><small role="status" aria-live="polite">${Math.round(progress*100)}% 已使用 · ${status}</small></div>`;
  }).join(''):'<p class="empty">设置分类月预算，跟踪支出进度</p>';
  $('budgets').querySelectorAll('[data-edit-budget]').forEach(button=>button.addEventListener('click',()=>{
    const form=$('budgetForm');form.elements.category.value=button.dataset.editBudget;form.elements.amount.value=button.dataset.amount;
    form.elements.category.readOnly=true;form.querySelector('button[type="submit"],button:not([type])').textContent='保存修改';$('cancelBudgetEdit').hidden=false;form.elements.amount.focus();
  }));
  $('budgets').querySelectorAll('[data-delete-budget]').forEach(button=>button.addEventListener('click',async()=>{
    if(!confirm(`删除 ${button.dataset.deleteBudget} 的 ${month.value} 月预算？`))return;
    try{await api(`/api/budgets?month=${encodeURIComponent(month.value)}&category=${encodeURIComponent(button.dataset.deleteBudget)}`,{method:'DELETE'});notice('预算已删除');refresh();}catch(error){notice(error.message);}
  }));
}
function drawRules(items) { $('rules').innerHTML=items.length?items.map(r=>`<div>${esc(r.keyword)} → ${esc(r.category)}</div>`).join(''):'<span>添加关键词后，导入时自动分类</span>'; }
function drawRecurringBills(data,accounts,categories) {
  const summary=data.summary;
  const [year,monthNumber]=summary.month.split('-').map(Number);
  const monthQuery=`?month=${encodeURIComponent(summary.month)}`;
  const categoryNames=[...new Set([...(categories||[]).map(item=>item.category),...(data.month_occurrences||[]).map(item=>item.category)].filter(Boolean))];
  const categoryOptions=categoryNames.map(category=>`<option value="${esc(category)}"></option>`).join('');
  $('billMonthLabel').textContent=`${year}年${monthNumber}月`;
  $('billSummary').innerHTML=`<span>本月预计收入<b class="income">${money(summary.projected_income_cents/100)}</b></span><span>本月预计支出<b class="expense">${money(summary.projected_expense_cents/100)}</b></span><span>本月预计净额<b>${money(summary.projected_net_cents/100)}</b></span><span>已关联收入<b class="income">${money(summary.actual_income_cents/100)}</b></span><span>已关联支出<b class="expense">${money(summary.actual_expense_cents/100)}</b></span>`;
  const items=data.month_occurrences||data.upcoming;
  $('upcomingBills').innerHTML=items.length?items.map(item=>{
    const paid=item.status==='paid';
    const amountCents=paid?Math.abs(Number(item.transaction_amount_cents)):Math.abs(Number(item.amount_cents));
    const sign=item.kind==='income'?'+':'−';
    const statusLabel={paid:'已支付',overdue:'已逾期',pending:'待支付',skipped:'已跳过'}[item.status]||'待处理';
    const action=paid?'<span class="bill-state">已生成实际交易</span>':item.can_generate
      ?`<form class="bill-confirm" method="post" action="/bills/preview/${encodeURIComponent(item.bill_id)}${monthQuery}"><input type="hidden" name="occurrence_date" value="${esc(item.due_date)}"><label>核对金额（元）<input name="amount" type="number" min="0.01" step="0.01" value="${(Number(item.amount_cents)/100).toFixed(2)}" required></label><label>交易日期<input name="transaction_date" type="date" value="${esc(item.due_date)}" required></label><label>分类<input name="category" list="recurringCategoryChoices" value="${esc(item.category||'固定支出')}" required></label><label>账户<select name="account_id"><option value=""${item.account_id==null?' selected':''}>不指定账户</option>${accounts.map(account=>`<option value="${account.id}"${String(item.account_id)===String(account.id)?' selected':''}>${esc(account.name)}</option>`).join('')}</select></label><button>预览并确认</button></form>`
      :`<span class="bill-state">${item.status==='skipped'?'本期已跳过':statusLabel+' · 待上一期确认'}</span>`;
    return `<div class="bill-row"><span>${esc(item.due_date)}</span><span>${esc(item.name)}<small>${statusLabel} · ${item.kind==='income'?'预计收入':'预计支出'}</small></span><b class="${item.kind==='income'?'income':'expense'}">${sign}${money(amountCents/100)}</b>${action}</div>`;
  }).join(''):'<p class="empty">所选月份没有固定账单安排</p>';
  $('upcomingBills').insertAdjacentHTML('beforeend',`<datalist id="recurringCategoryChoices">${categoryOptions}</datalist>`);
}
function drawCategoryFilter(categories,transactions) {
  const select=$('categoryFilter'), current=select.value;
  const names=[...new Set([...categories.map(x=>x.category),...transactions.map(x=>x.category),requestedCategory].filter(Boolean))].sort();
  select.innerHTML='<option value="">全部分类</option>'+names.map(name=>`<option value="${esc(name)}">${esc(name)}</option>`).join('');
  select.value=names.includes(current)?current:(names.includes(requestedCategory)?requestedCategory:'');
}
function drawUncategorizedCategories(categories) {
  const select=$('uncategorizedCategory'), current=select.value;
  const names=[...new Set((categories||[]).filter(name=>name&&name!=='未分类'))].sort();
  select.innerHTML='<option value="">选择已有分类</option>'+names.map(name=>`<option value="${esc(name)}">${esc(name)}</option>`).join('');
  select.value=names.includes(current)?current:'';
  updateUncategorizedControls();
}
let uncategorizedPreview=null;
let uncategorizedBusy=false;
function updateUncategorizedControls() {
  for(const field of $('uncategorizedPreviewForm').elements)field.disabled=uncategorizedBusy;
  $('uncategorizedCategory').disabled=uncategorizedBusy;
  $('cancelUncategorized').disabled=uncategorizedBusy;
  $('confirmUncategorized').disabled=uncategorizedBusy||!uncategorizedPreview||!uncategorizedPreview.count||!$('uncategorizedCategory').value;
}
function clearUncategorizedPreview() {
  uncategorizedPreview=null;
  $('uncategorizedPreview').hidden=true;
  $('uncategorizedRows').replaceChildren();
  $('uncategorizedSummary').textContent='';
  $('uncategorizedError').textContent='';
  $('uncategorizedError').hidden=true;
  updateUncategorizedControls();
}
function showUncategorizedPreview(data,filters) {
  uncategorizedPreview={...filters,token:data.token,count:Number(data.count||0)};
  const totals=Object.entries(data.totals_by_currency_text||{}).map(([currency,amount])=>`${currency} ${amount}`);
  $('uncategorizedSummary').textContent=`匹配 ${uncategorizedPreview.count} 笔未分类交易${totals.length?'；合计 '+totals.join('、'):''}`;
  $('uncategorizedRows').innerHTML=uncategorizedPreview.count?(data.transactions||[]).map(item=>`<tr><td>${esc(item.date)}</td><td>${esc(item.description)}</td><td class="amount">${esc(item.amount_text)} ${esc(item.currency)}</td></tr>`).join(''):'<tr><td class="empty" colspan="3">没有匹配的未分类交易</td></tr>';
  $('uncategorizedPreview').hidden=false;
  $('uncategorizedError').textContent='';
  $('uncategorizedError').hidden=true;
  drawUncategorizedCategories(data.categories);
}
function resetBudgetEdit(){const form=$('budgetForm');form.reset();form.elements.category.readOnly=false;form.querySelector('button[type="submit"],button:not([type])').textContent='设置';$('cancelBudgetEdit').hidden=true;}
month.addEventListener('change',()=>{resetBudgetEdit();refresh();}); $('categoryFilter').addEventListener('change',refresh);
$('search').addEventListener('input',()=>{clearTimeout(timer);timer=setTimeout(refresh,250);});
transactionForm.addEventListener('submit',async event=>{
  event.preventDefault();
  const submitButton=transactionForm.querySelector('button[type="submit"],button:not([type])');
  const form=new FormData(transactionForm),direction=form.get('direction'),amount=String(form.get('amount'));
  const attachments=Array.from(form.getAll('attachments')).filter(file=>file instanceof File&&file.size>0);
  const payload={date:form.get('date'),description:form.get('description'),amount:direction==='expense'?'-'+amount:amount,category:form.get('category'),account_id:form.get('account_id')||null};
  if(!transactionSplits.hidden){
    if (!updateSplitTotal()) {
      notice('请核对拆分金额，合计须与交易金额一致。');
      $('transactionSplitStatus').focus();
      return;
    }
    payload.splits=Array.from(transactionSplitRows.children,row=>({
      category:row.querySelector('[data-split-category]').value,
      amount:row.querySelector('[data-split-amount]').value,
      note:row.querySelector('[data-split-note]').value
    }));
  }
  submitButton.disabled=true;
  try{
    const saved=await api('/api/transactions',{method:'POST',body:JSON.stringify(payload)});
    const transactionId=saved.transaction.id,failed=[];
    for(const file of attachments){
      const upload=new FormData();upload.append('attachment',file,file.name);
      try{await api(`/api/transactions/${transactionId}/attachment`,{method:'POST',body:upload});}
      catch(error){failed.push(`${file.name}（${error.message}）`);}
    }
    transactionForm.reset();transactionForm.elements.date.value=new Date().toISOString().slice(0,10);
    updateSplitAvailability();
    transactionSplits.hidden=true;transactionSplitRows.replaceChildren();
    updateSplitTotal();
    if(failed.length){
      const detail=`/transactions/${transactionId}`;
      notice(`收支已保存；${failed.length} 张图片未保存，请在详情中重试：${failed.join('、')}`,{href:detail,text:'打开交易详情'},10000);
    }else if(attachments.length){notice(`收支和 ${attachments.length} 张小票图片已保存`);}
    else{notice('收支已保存');}
    await refresh();
  }catch(error){notice(error.message);}
  finally{submitButton.disabled=false;}
});
$('budgetForm').addEventListener('submit',async event=>{event.preventDefault();const editing=event.target.elements.category.readOnly,form=new FormData(event.target);try{await api('/api/budgets',{method:'POST',body:JSON.stringify({month:month.value,category:form.get('category'),amount:Number(form.get('amount'))})});resetBudgetEdit();notice(editing?'预算已更新':'预算已保存');refresh();}catch(error){notice(error.message);}});
$('cancelBudgetEdit').addEventListener('click',resetBudgetEdit);
$('ruleForm').addEventListener('submit',async event=>{event.preventDefault();const form=new FormData(event.target);try{await api('/api/rules',{method:'POST',body:JSON.stringify({keyword:form.get('keyword'),category:form.get('category')})});event.target.reset();notice('分类规则已保存');refresh();}catch(error){notice(error.message);}});
$('uncategorizedPreviewForm').addEventListener('submit',async event=>{
  event.preventDefault();
  if(uncategorizedBusy)return;
  const form=event.currentTarget;
  const filters={keyword:form.elements.keyword.value,from_date:form.elements.from_date.value||null,to_date:form.elements.to_date.value||null};
  clearUncategorizedPreview();
  uncategorizedBusy=true;
  updateUncategorizedControls();
  try{
    const data=await api('/api/uncategorized-category/preview',{method:'POST',body:JSON.stringify(filters)});
    showUncategorizedPreview(data,filters);
  }catch(error){notice(error.message);}
  finally{uncategorizedBusy=false;updateUncategorizedControls();}
});
$('uncategorizedPreviewForm').addEventListener('input',clearUncategorizedPreview);
$('uncategorizedPreviewForm').addEventListener('change',clearUncategorizedPreview);
$('uncategorizedCategory').addEventListener('change',updateUncategorizedControls);
$('cancelUncategorized').addEventListener('click',clearUncategorizedPreview);
$('confirmUncategorized').addEventListener('click',async()=>{
  const category=$('uncategorizedCategory').value;
  if(uncategorizedBusy||!uncategorizedPreview||!uncategorizedPreview.count||!category)return;
  $('uncategorizedError').textContent='';
  $('uncategorizedError').hidden=true;
  uncategorizedBusy=true;
  updateUncategorizedControls();
  try{
    const result=await api('/api/uncategorized-category/confirm',{method:'POST',body:JSON.stringify({...uncategorizedPreview,category})});
    clearUncategorizedPreview();
    notice(`${Number(result.updated||0)} 笔交易已归类`);
    await refresh();
  }catch(error){
    uncategorizedPreview=null;
    $('uncategorizedError').textContent=error.message;
    $('uncategorizedError').hidden=false;
  }
  finally{uncategorizedBusy=false;updateUncategorizedControls();}
});
refreshSavingsGoals();
refresh();
</script>
</body>
</html>'''


def _month(value: str | None) -> str:
    month = value or date.today().strftime("%Y-%m")
    if not re.fullmatch(r"\d{4}-\d{2}", month):
        raise ValueError("月份格式应为 YYYY-MM")
    datetime.strptime(month, "%Y-%m")
    return month


def _previous_month(month: str) -> str:
    """返回指定月份的上一个自然月。"""
    year, month_number = (int(part) for part in month.split("-"))
    return (date(year, month_number, 1) - timedelta(days=1)).strftime("%Y-%m")


def _parse_split_rows(raw_splits: object) -> list[dict[str, object]]:
    if not isinstance(raw_splits, list):
        raise ValueError("拆分明细须为列表")
    rows = []
    for item in raw_splits:
        if not isinstance(item, dict):
            raise ValueError("拆分明细格式错误")
        value = item.get("amount_cents")
        if value is None:
            amount_cents = parse_money(item.get("amount", ""))
        else:
            if isinstance(value, bool):
                raise ValueError("分金额须为整数")
            amount_cents = int(value)
            if str(value).strip() not in (str(amount_cents), f"{amount_cents}.0"):
                raise ValueError("分金额须为整数")
        rows.append({
            "category": str(item.get("category") or "").strip(),
            "amount_cents": amount_cents,
            "note": str(item.get("note") or "").strip(),
        })
    return rows


def _recent_months(month: str, count: int = 6) -> list[str]:
    year, number = (int(part) for part in month.split("-"))
    months = []
    for offset in range(count - 1, -1, -1):
        index = year * 12 + number - 1 - offset
        months.append(f"{index // 12:04d}-{index % 12 + 1:02d}")
    return months


def _savings_goal_payload(goal: dict[str, object]) -> dict[str, object]:
    """把存储字段转换为储蓄目标页面使用的名称和百分比。"""
    return {
        **goal,
        "target_amount_cents": goal["target_cents"],
        "saved_amount_cents": goal["deposited_cents"],
        "remaining_amount_cents": goal["remaining_cents"],
        "progress_percent": round(float(goal["progress"]) * 100, 1),
    }


def _savings_deposit_payload(deposit: dict[str, object]) -> dict[str, object]:
    return {**deposit, "date": deposit["deposited_on"]}


def serve(db_path: str, host: str = "127.0.0.1", port: int = 8000) -> None:
    """启动本地账本网页服务，并在进程结束前持续处理请求。"""
    ledger = Ledger(db_path)
    account_ledger = AccountLedger(db_path)
    recurring_ledger = RecurringLedger(db_path)
    shared_expenses = SharedExpenseStore(db_path)
    savings_goals = SavingsGoalStore(db_path)
    BillsPageHandler = make_bill_handler(db_path, base_path="/bills")

    class Handler(BillsPageHandler):
        def _send_json(self, data: object, status: int = 200) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _split_connection(self):
            return database.connect(db_path)

        def _send_html(self, page: str, status: int = 200) -> None:
            body = page.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self, max_bytes: int = 65536) -> dict:
            length = int(self.headers.get("Content-Length", "0"))
            if length > max_bytes:
                raise ValueError("请求内容过大")
            payload = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(payload, dict):
                raise ValueError("请求内容格式错误")
            return payload

        def _read_receipt_upload(self) -> tuple[str, str, bytes]:
            content_length = int(self.headers.get("Content-Length", "0"))
            if content_length <= 0:
                raise ValueError("请选择图片或 PDF 文件")
            if content_length > _RECEIPT_MAX_BYTES + 65536:
                raise ValueError("附件不能超过 10 MiB")
            content_type = self.headers.get("Content-Type", "")
            if not content_type.lower().startswith("multipart/form-data;"):
                raise ValueError("上传内容格式错误")
            message = BytesParser(policy=email_policy).parsebytes(
                f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("ascii")
                + self.rfile.read(content_length)
            )
            for part in message.iter_parts():
                field_name = part.get_param("name", header="content-disposition")
                filename = part.get_filename()
                if field_name not in {"attachment", "file"} or not filename:
                    continue
                data = part.get_payload(decode=True) or b""
                if len(data) > _RECEIPT_MAX_BYTES:
                    raise ValueError("附件不能超过 10 MiB")
                if not data:
                    raise ValueError("附件内容不能为空")
                return filename, part.get_content_type(), data
            raise ValueError("请选择图片或 PDF 文件")

        def _transaction_exists(self, transaction_id: int) -> bool:
            conn = self._split_connection()
            try:
                split_service.get_transaction(conn, transaction_id)
                return True
            except ValueError as error:
                if "找不到交易" in str(error):
                    return False
                raise
            finally:
                conn.close()

        def _receipt_attachment(self, transaction_id: int, attachment_id: int) -> dict | None:
            attachment = receipt_attachments.get_attachment(db_path, attachment_id)
            if not attachment or int(attachment["transaction_id"]) != transaction_id:
                return None
            return attachment

        def _send_receipt_content(self, attachment: dict) -> None:
            body = attachment["data"]
            self.send_response(200)
            self.send_header("Content-Type", str(attachment["content_type"]))
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Disposition", "inline; filename*=UTF-8''" + quote(str(attachment["filename"])))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _import_preview(self, payload: dict) -> dict:
            csv_text = payload.get("csv_text")
            if not isinstance(csv_text, str) or not csv_text:
                raise ValueError("请先选择 CSV 文件")
            if len(csv_text.encode("utf-8")) > 9 * 1024 * 1024:
                raise ValueError("CSV 文件过大，请使用 9 MB 以内的文件")
            mapping = payload.get("mapping")
            if mapping is not None and not isinstance(mapping, dict):
                raise ValueError("字段映射格式错误")
            filename = str(payload.get("filename") or "上传账单.csv")
            filename = re.split(r"[\\/]", filename)[-1].strip()[:255] or "上传账单.csv"
            direction = str(payload.get("amount_direction") or "signed")
            date_format = str(payload.get("date_format") or "auto")
            decimal_separator = str(payload.get("decimal_separator") or ".")
            thousands_separator = str(payload.get("thousands_separator", ","))
            default_account_value = payload.get("default_account_id")
            default_account_id = _account_id(default_account_value) if default_account_value not in (None, "") else None
            # 浏览器已按用户选择的编码解码文件；JSON 中的文本统一用 UTF-8 重建，
            # 避免再次按 GB18030 等原始编码解码时破坏中文。
            preview = import_service.preview_csv(
                db_path,
                csv_text.encode("utf-8"),
                mapping=mapping,
                amount_direction=direction,
                encoding="utf-8",
                date_format=date_format,
                decimal_separator=decimal_separator,
                thousands_separator=thousands_separator,
                default_account_id=default_account_id,
            )
            preview["source_name"] = filename
            preview["encoding"] = str(payload.get("encoding") or "utf-8")
            return preview

        def _import_failures_csv(self, preview: dict, skip_duplicates: bool = True) -> str:
            output = io.StringIO(newline="")
            headers = list(preview.get("headers", []))
            writer = csv.writer(output)
            writer.writerow([*headers, "导入状态", "导入错误"])
            for row in preview.get("rows", []):
                status = row.get("status")
                if status != "error" and not (skip_duplicates and status == "duplicate"):
                    continue
                raw = row.get("raw") or {}
                reason = row.get("error") or ("疑似重复，已跳过" if status == "duplicate" else "数据无效")
                writer.writerow([
                    *(raw.get(header, "") for header in headers),
                    "重复，已跳过" if status == "duplicate" else "导入失败",
                    reason,
                ])
            return output.getvalue()

        def _annual_summary(self, query: dict[str, list[str]]) -> dict:
            raw_year = query.get("year", [str(date.today().year)])[0]
            if not re.fullmatch(r"[0-9]{4}", raw_year):
                raise ValueError("年份须采用 YYYY 格式")
            year = int(raw_year)
            try:
                date(year, 1, 1)
            except ValueError as error:
                raise ValueError("年份须为有效的 YYYY 日期") from error
            category = query.get("category", [""])[0].strip() or None
            kind = query.get("kind", [""])[0]
            if kind not in ("", "income", "expense"):
                raise ValueError("收支类型无效")
            return build_annual_summary(ledger, year, category=category, kind=kind or None)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
                return
            if parsed.path == "/duplicate-review":
                self._send_html(_render_duplicate_review_report(find_duplicate_candidates(ledger)))
                return
            if parsed.path in ("/recurring-charges", "/api/recurring-charges"):
                query = parse_qs(parsed.query)
                try:
                    report = recurring_charges_report(ledger, query.get("month", [None])[0])
                    if parsed.path == "/api/recurring-charges":
                        self._send_json(report)
                    else:
                        self._send_html(_render_recurring_charges_report(report))
                except (TypeError, ValueError, OverflowError) as error:
                    if parsed.path == "/api/recurring-charges":
                        self._send_json({"error": str(error)}, 400)
                    else:
                        self._send_html(
                            f"<p>{escape(str(error))}</p>"
                            "<p><a href='/recurring-charges'>返回月度重复扣款</a></p>",
                            status=400,
                        )
                return
            if parsed.path == "/merchants":
                query = parse_qs(parsed.query)
                start_date = query.get("start_date", [None])[0]
                end_date = query.get("end_date", [None])[0]
                try:
                    merchants = list_merchants(ledger, start_date, end_date)
                    self._send_html(render_merchant_list(merchants, start_date, end_date))
                except (TypeError, ValueError, OverflowError) as error:
                    self._send_html(
                        f"<p>{escape(str(error))}</p><p><a href='/merchants'>返回商家列表</a></p>",
                        status=400,
                    )
                return
            merchant_match = re.fullmatch(r"/merchants/([^/]+)", parsed.path)
            if merchant_match:
                merchant = unquote(merchant_match.group(1))
                query = parse_qs(parsed.query)
                start_date = query.get("start_date", [None])[0]
                end_date = query.get("end_date", [None])[0]
                try:
                    detail = merchant_detail(ledger, merchant, start_date, end_date)
                    self._send_html(render_merchant_detail(detail))
                except (TypeError, ValueError, OverflowError) as error:
                    self._send_html(
                        f"<p>{escape(str(error))}</p><p><a href='/merchants'>返回商家列表</a></p>",
                        status=400,
                    )
                return
            if parsed.path == "/month-category-comparison":
                query = parse_qs(parsed.query)
                try:
                    comparison_month = _month(query.get("month", [None])[0])
                    base_month = _month(
                        query.get("base_month", [_previous_month(comparison_month)])[0]
                    )
                    page = (_MONTH_CATEGORY_COMPARISON_UI / "index.html").read_text(encoding="utf-8")
                    page = page.replace("__BASE_MONTH__", base_month)
                    page = page.replace("__COMPARISON_MONTH__", comparison_month)
                    self._send_html(page)
                except (ValueError, OverflowError) as error:
                    self._send_html(
                        f"<p>{escape(str(error))}</p><p><a href='/'>返回账本</a></p>", status=400
                    )
                return
            if parsed.path.startswith("/month-category-comparison/assets/"):
                name = parsed.path.removeprefix("/month-category-comparison/assets/")
                resources = {
                    "app.js": "text/javascript; charset=utf-8",
                    "style.css": "text/css; charset=utf-8",
                }
                if name not in resources:
                    self._send_json({"error": "未找到页面资源"}, 404)
                    return
                body = (_MONTH_CATEGORY_COMPARISON_UI / name).read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", resources[name])
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path == "/api/month-category-comparison":
                query = parse_qs(parsed.query)
                try:
                    comparison_month = _month(query.get("month", [None])[0])
                    base_month = _month(
                        query.get("base_month", [None])[0]
                    ) if query.get("base_month") else None
                    self._send_json(compare_months(ledger, comparison_month, base_month))
                except (ValueError, OverflowError) as error:
                    self._send_json({"error": str(error)}, 400)
                return
            if parsed.path == "/api/month-category-comparison/transactions":
                query = parse_qs(parsed.query)
                try:
                    comparison_month = _month(query.get("month", [None])[0])
                    base_month = _month(query.get("base_month", [None])[0])
                    category = query.get("category", [""])[0]
                    currency = query.get("currency", [""])[0].strip().upper()
                    if not currency:
                        raise ValueError("币种不能为空")
                    self._send_json({
                        "month": comparison_month,
                        "base_month": base_month,
                        "category": category.strip(),
                        "currency": currency,
                        "comparison_transactions": category_transactions(
                            ledger, comparison_month, category, currency=currency
                        ),
                        "base_transactions": category_transactions(
                            ledger, base_month, category, currency=currency
                        ),
                    })
                except (ValueError, OverflowError) as error:
                    self._send_json({"error": str(error)}, 400)
                return
            if parsed.path == "/api/category-budgets/transactions":
                query = parse_qs(parsed.query)
                try:
                    month = _month(query.get("month", [None])[0])
                    category = query.get("category", [""])[0]
                    self._send_json({
                        "month": month,
                        "category": category.strip(),
                        "transactions": category_budget_service.category_transactions(
                            ledger, month, category
                        ),
                    })
                except (ValueError, OverflowError) as error:
                    self._send_json({"error": str(error)}, 400)
                return
            if parsed.path == "/category-budgets":
                self._send_html((_CATEGORY_BUDGETS_UI / "index.html").read_text(encoding="utf-8"))
                return
            if parsed.path.startswith("/category-budgets/assets/"):
                name = parsed.path.removeprefix("/category-budgets/assets/")
                resources = {"app.js": "text/javascript; charset=utf-8", "style.css": "text/css; charset=utf-8"}
                if name not in resources:
                    self._send_json({"error": "未找到页面资源"}, 404)
                    return
                body = (_CATEGORY_BUDGETS_UI / name).read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", resources[name])
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path == "/api/category-budgets":
                try:
                    month = _month(parse_qs(parsed.query).get("month", [None])[0])
                    self._send_json(_category_budget_data(ledger, month))
                except (ValueError, OverflowError) as error:
                    self._send_json({"error": str(error)}, 400)
                return
            if parsed.path == "/annual-tax-summary":
                self._send_html((_ANNUAL_TAX_SUMMARY_UI / "index.html").read_text(encoding="utf-8"))
                return
            if parsed.path.startswith("/annual-tax-summary/assets/"):
                name = parsed.path.removeprefix("/annual-tax-summary/assets/")
                resources = {"app.js": "text/javascript; charset=utf-8", "style.css": "text/css; charset=utf-8"}
                if name not in resources:
                    self._send_json({"error": "未找到页面资源"}, 404)
                    return
                body = (_ANNUAL_TAX_SUMMARY_UI / name).read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", resources[name])
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path == "/api/annual-tax-summary":
                try:
                    self._send_json(self._annual_summary(parse_qs(parsed.query)))
                except (TypeError, ValueError, OverflowError) as error:
                    self._send_json({"error": str(error)}, 400)
                return
            if parsed.path == "/annual-tax-summary.csv":
                try:
                    query = parse_qs(parsed.query)
                    summary = self._annual_summary(query)
                    output = io.StringIO(newline="")
                    export_annual_csv(summary, output)
                    body = output.getvalue().encode("utf-8-sig")
                except (TypeError, ValueError, OverflowError) as error:
                    self._send_json({"error": str(error)}, 400)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", f'attachment; filename="annual-tax-summary-{summary["year"]}.csv"')
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path == "/savings-goals":
                self._send_html((_SAVINGS_GOALS_UI / "index.html").read_text(encoding="utf-8"))
                return
            if parsed.path.startswith("/savings-goals/assets/"):
                name = parsed.path.removeprefix("/savings-goals/assets/")
                resources = {"app.js": "text/javascript; charset=utf-8", "style.css": "text/css; charset=utf-8"}
                if name not in resources:
                    self._send_json({"error": "未找到页面资源"}, 404)
                    return
                body = (_SAVINGS_GOALS_UI / name).read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", resources[name])
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path == "/api/savings-goals":
                include_archived = parse_qs(parsed.query).get("include_archived", [""])[0] in {"1", "true"}
                self._send_json({
                    "goals": [_savings_goal_payload(goal) for goal in savings_goals.list_goals(include_archived)]
                })
                return
            deposits_match = re.fullmatch(r"/api/savings-goals/([^/]+)/deposits", parsed.path)
            if deposits_match:
                goal_id = unquote(deposits_match.group(1))
                try:
                    self._send_json({
                        "deposits": [_savings_deposit_payload(item) for item in savings_goals.list_deposits(goal_id)],
                        "monthly": savings_goals.monthly_summary(goal_id),
                    })
                except (TypeError, ValueError, OverflowError) as error:
                    message = str(error)
                    self._send_json({"error": message}, 404 if "找不到" in message else 400)
                return
            if parsed.path == "/shared-expenses":
                self._send_html((_SHARED_EXPENSES_UI / "index.html").read_text(encoding="utf-8"))
                return
            if parsed.path.startswith("/shared-expenses/assets/"):
                name = parsed.path.removeprefix("/shared-expenses/assets/")
                resources = {"app.js": "text/javascript; charset=utf-8", "style.css": "text/css; charset=utf-8"}
                if name not in resources:
                    self._send_json({"error": "未找到页面资源"}, 404)
                    return
                body = (_SHARED_EXPENSES_UI / name).read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", resources[name])
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path == "/api/shared-expenses":
                self._send_json({"activities": shared_expenses.list_activities()})
                return
            activity_match = re.fullmatch(r"/api/shared-expenses/([^/]+)", parsed.path)
            if activity_match:
                activity = shared_expenses.get_activity(unquote(activity_match.group(1)))
                if activity is None:
                    self._send_json({"error": "找不到这个活动"}, 404)
                else:
                    self._send_json({"activity": activity, "share_text": shared_expenses.share_text(str(activity["id"]))})
                return
            if parsed.path == "/import-transactions":
                self._send_html((_IMPORT_TRANSACTIONS_UI / "index.html").read_text(encoding="utf-8"))
                return
            if parsed.path == "/statement-reconciliation":
                self._send_html((_STATEMENT_RECONCILIATION_UI / "index.html").read_text(encoding="utf-8"))
                return
            if parsed.path.startswith("/statement-static/"):
                name = parsed.path.removeprefix("/statement-static/")
                if name not in {"app.js", "style.css"}:
                    self._send_json({"error": "未找到页面资源"}, 404)
                    return
                body = (_STATEMENT_RECONCILIATION_UI / name).read_bytes()
                content_type = "text/javascript; charset=utf-8" if name.endswith(".js") else "text/css; charset=utf-8"
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path.startswith("/import-static/"):
                name = parsed.path.removeprefix("/import-static/")
                if name not in {"app.js", "style.css"}:
                    self._send_json({"error": "未找到页面资源"}, 404)
                    return
                body = (_IMPORT_TRANSACTIONS_UI / name).read_bytes()
                content_type = "text/javascript; charset=utf-8" if name.endswith(".js") else "text/css; charset=utf-8"
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path == "/api/import-transactions/meta":
                accounts = account_ledger.list_accounts()
                with ledger._connection() as db:
                    rows = db.execute(
                        "SELECT category FROM transactions WHERE category <> '' "
                        "UNION SELECT category FROM splits WHERE category <> '' "
                        "UNION SELECT category FROM budgets WHERE category <> '' "
                        "UNION SELECT category FROM rules WHERE category <> '' "
                        "ORDER BY category"
                    ).fetchall()
                self._send_json({
                    "saved_mappings": import_service.list_mappings(db_path),
                    "accounts": [{"id": item["id"], "name": item["name"]} for item in accounts],
                    "categories": [str(row["category"]) for row in rows],
                })
                return
            if parsed.path == "/api/statement-reconciliation/meta":
                accounts = account_ledger.list_accounts()
                with ledger._connection() as db:
                    rows = db.execute(
                        "SELECT category FROM transactions WHERE category <> '' "
                        "UNION SELECT category FROM splits WHERE category <> '' "
                        "UNION SELECT category FROM budgets WHERE category <> '' "
                        "ORDER BY category"
                    ).fetchall()
                self._send_json({
                    "accounts": [{"id": item["id"], "name": item["name"]} for item in accounts],
                    "categories": [str(row["category"]) for row in rows],
                })
                return
            reconciliation_match = re.fullmatch(r"/api/statement-reconciliation/([^/]+)", parsed.path)
            if reconciliation_match:
                try:
                    self._send_json(
                        reconciliation_service.get_reconciliation(db_path, unquote(reconciliation_match.group(1)))
                    )
                except (TypeError, ValueError, OverflowError) as error:
                    message = str(error)
                    self._send_json({"error": message}, 404 if "找不到" in message else 400)
                return
            if parsed.path == "/spending-calendar":
                self._send_html((_SPENDING_CALENDAR_UI / "index.html").read_text(encoding="utf-8"))
                return
            if parsed.path.startswith("/spending-calendar/assets/"):
                name = parsed.path.removeprefix("/spending-calendar/assets/")
                resources = {"calendar.js": "text/javascript; charset=utf-8", "calendar.css": "text/css; charset=utf-8"}
                if name not in resources:
                    self._send_json({"error": "未找到页面资源"}, 404)
                    return
                body = (_SPENDING_CALENDAR_UI / name).read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", resources[name])
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path == "/api/spending-calendar":
                try:
                    query = parse_qs(parsed.query)
                    month = _month(query.get("month", [None])[0])
                    data = month_data(ledger, month)
                    self._send_json(data)
                except (TypeError, ValueError) as error:
                    self._send_json({"error": str(error)}, 400)
                return
            calendar_day_match = re.fullmatch(r"/api/spending-calendar/(\d{4}-\d{2}-\d{2})/transactions", parsed.path)
            if calendar_day_match:
                try:
                    transaction_date = calendar_day_match.group(1)
                    data = month_data(ledger, transaction_date[:7])
                    day = next(item for item in data["days"] if item["date"] == transaction_date)
                    transactions = transactions_for_date(ledger, transaction_date)
                    for item in transactions:
                        if item["kind"] == "expense":
                            detail = ledger.refund_detail(item["id"])
                            item["refund_cents"] = detail["linked_refund_cents"]
                            item["net_expense_cents"] = detail["remaining_net_expense_cents"]
                    gross_expense_cents = int(day.get("gross_expense_cents", day["expense_cents"] + day["refund_cents"]))
                    self._send_json({
                        "date": transaction_date,
                        "expense_cents": day["expense_cents"],
                        "gross_expense_cents": gross_expense_cents,
                        "income_cents": day["income_cents"],
                        "refund_received_cents": day["refund_received_cents"],
                        "net_cents": int(day.get("net_cents", day["income_cents"] + day["refund_received_cents"] - gross_expense_cents)),
                        "transaction_count": day["transaction_count"],
                        "transactions": transactions,
                    })
                except (TypeError, ValueError, StopIteration) as error:
                    self._send_json({"error": str(error)}, 400)
                return
            if parsed.path == "/spending-calendar.csv":
                try:
                    query = parse_qs(parsed.query)
                    month = _month(query.get("month", [None])[0])
                    body = export_month_csv(ledger, month).encode("utf-8")
                except (TypeError, ValueError) as error:
                    self._send_json({"error": str(error)}, 400)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", f'attachment; filename="spending-calendar-{month}.csv"')
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path == "/transfers":
                self._send_html((_ACCOUNT_TRANSFER_UI / "index.html").read_text(encoding="utf-8"))
                return
            if parsed.path.startswith("/transfer-static/"):
                name = parsed.path.removeprefix("/transfer-static/")
                if name not in {"app.js", "style.css"}:
                    self._send_json({"error": "未找到页面资源"}, 404)
                    return
                body = (_ACCOUNT_TRANSFER_UI / name).read_bytes()
                content_type = "text/javascript; charset=utf-8" if name.endswith(".js") else "text/css; charset=utf-8"
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path == "/api/accounts":
                self._send_json({"accounts": account_ledger.list_accounts()})
                return
            if parsed.path == "/api/transfers":
                try:
                    query = parse_qs(parsed.query)
                    raw_account_id = query.get("account_id", [None])[0]
                    account_id = _account_id(raw_account_id) if raw_account_id not in (None, "") else None
                    month = query.get("month", [None])[0]
                    self._send_json({"transfers": account_ledger.list_transfers(month=month, account_id=account_id)})
                except (TypeError, ValueError, OverflowError) as error:
                    self._send_json({"error": str(error)}, 400)
                return
            if parsed.path == "/refund-links":
                body = (_REFUND_UI / "index.html").read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path.startswith("/static/"):
                name = parsed.path.removeprefix("/static/")
                if name not in {"refund-links-ui.js", "refund-links-ui.css"}:
                    self._send_json({"error": "未找到页面资源"}, 404)
                    return
                body = (_REFUND_UI / name).read_bytes()
                content_type = "text/javascript; charset=utf-8" if name.endswith(".js") else "text/css; charset=utf-8"
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path in ("/api/transactions", "/api/summary", "/api/candidates", "/api/export.csv"):
                try:
                    with _refund_connection(db_path) as conn:
                        transactions = _refund_transactions(conn)
                        links = _refund_links(conn)
                        if parsed.path == "/api/transactions":
                            link_by_refund = {item["refund_id"]: item["expense_id"] for item in links}
                            for transaction in transactions:
                                transaction["linked_expense_id"] = link_by_refund.get(transaction["id"])
                            self._send_json({"transactions": transactions})
                        elif parsed.path == "/api/summary":
                            query = parse_qs(parsed.query)
                            month = _month(query.get("month", [None])[0])
                            self._send_json(calculate_summary(transactions, links, month))
                        elif parsed.path == "/api/candidates":
                            query = parse_qs(parsed.query)
                            candidates = search_candidates(
                                transactions, links, query.get("refund_id", [""])[0], query.get("q", [""])[0]
                            )
                            self._send_json({"candidates": candidates})
                        else:
                            response = {}
                            body = b"".join(refund_csv_response(
                                lambda status, headers: response.update(status=status, headers=headers),
                                transactions, links,
                            ))
                            self.send_response(int(response["status"].split(" ", 1)[0]))
                            for key, value in response["headers"]:
                                self.send_header(key, value)
                            self.end_headers()
                            self.wfile.write(body)
                except (ValueError, KeyError, sqlite3.IntegrityError) as error:
                    self._send_json({"error": str(error)}, 400)
                return
            if parsed.path == "/":
                body = _PAGE.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            attachments_match = re.fullmatch(r"/transactions/(\d+)/attachments", parsed.path)
            attachment_match = re.fullmatch(r"/transactions/(\d+)/attachments/(\d+)", parsed.path)
            content_match = re.fullmatch(r"/transactions/(\d+)/attachments/(\d+)/content", parsed.path)
            if attachments_match:
                transaction_id = int(attachments_match.group(1))
                if not self._transaction_exists(transaction_id):
                    self._send_json({"error": "找不到交易"}, 404)
                    return
                attachments = receipt_attachments.list_for_transaction(db_path, transaction_id)
                self._send_html(_render_receipt_attachments_page(transaction_id, attachments))
                return
            if attachment_match or content_match:
                match = content_match or attachment_match
                transaction_id, attachment_id = int(match.group(1)), int(match.group(2))
                attachment = self._receipt_attachment(transaction_id, attachment_id)
                if not attachment:
                    self._send_json({"error": "找不到凭证"}, 404)
                    return
                if content_match:
                    self._send_receipt_content(attachment)
                else:
                    self._send_html(_render_receipt_attachment_page(transaction_id, attachment))
                return
            detail_match = re.fullmatch(r"/transactions/([^/]+)", parsed.path)
            api_match = re.fullmatch(r"/api/transactions/([^/]+)", parsed.path)
            if detail_match or api_match:
                transaction_id = unquote((detail_match or api_match).group(1))
                if transaction_id.isdecimal():
                    conn = self._split_connection()
                    try:
                        main_transaction_id = int(transaction_id)
                        transaction = split_service.get_transaction(conn, main_transaction_id)
                        splits = split_service.get_splits(conn, main_transaction_id)
                        refund_detail = ledger.refund_detail(main_transaction_id)
                        remaining = int(transaction["amount_cents"]) - sum(
                            int(item["amount_cents"]) for item in splits
                        )
                        if detail_match:
                            attachments = receipt_attachments.list_for_transaction(db_path, main_transaction_id)
                            self._send_html(render_transaction_detail(
                                transaction, splits, refund_detail, attachments=attachments
                            ))
                        else:
                            self._send_json({
                                "transaction": transaction,
                                "splits": splits,
                                "remaining_cents": remaining,
                                "refund_detail": refund_detail,
                            })
                        return
                    except ValueError as error:
                        if "找不到交易" not in str(error):
                            status = 400
                            if detail_match:
                                self._send_html(f"<p>{str(error)}</p><p><a href='/'>返回账本</a></p>", status)
                            else:
                                self._send_json({"error": str(error)}, status)
                            return
                    finally:
                        conn.close()
                try:
                    with _refund_connection(db_path) as conn:
                        detail = _refund_detail_data(
                            transaction_id, _refund_transactions(conn), _refund_links(conn)
                        )
                    if detail_match:
                        self._send_html(_render_refund_transaction_detail(detail))
                    else:
                        self._send_json(detail)
                except ValueError as error:
                    status = 404 if "找不到交易" in str(error) else 400
                    if detail_match:
                        self._send_html(f"<p>{escape(str(error))}</p><p><a href='/refund-links'>返回退款关联</a></p>", status)
                    else:
                        self._send_json({"error": str(error)}, status)
                return
            if parsed.path == "/api/cashflow-forecast":
                try:
                    from .cashflow_forecast import month_forecast

                    query = parse_qs(parsed.query)
                    month = _month(query.get("month", [None])[0])
                    self._send_json(month_forecast(recurring_ledger, month))
                except (TypeError, ValueError, OverflowError) as error:
                    self._send_json({"error": str(error)}, 400)
                return
            if parsed.path in ("/api/report", "/api/budget"):
                try:
                    query = parse_qs(parsed.query)
                    month = _month(query.get("month", [None])[0])
                    conn = self._split_connection()
                    try:
                        if parsed.path == "/api/report":
                            self._send_json({
                                "month": month,
                                "monthly_total_cents": split_service.monthly_total(conn, month),
                                "category_totals": split_service.category_totals(conn, month),
                            })
                        else:
                            self._send_json({"month": month, "budgets": split_service.budget_status(conn, month)})
                    finally:
                        conn.close()
                except (ValueError, OverflowError) as error:
                    self._send_json({"error": str(error)}, 400)
                return
            if parsed.path == "/export-splits.csv":
                try:
                    query = parse_qs(parsed.query)
                    month = _month(query["month"][0]) if "month" in query else None
                    conn = self._split_connection()
                    try:
                        with TemporaryDirectory(prefix=".ledger-export-", dir=Path(__file__).resolve().parents[1]) as folder:
                            export_path = Path(folder) / "transaction-splits.csv"
                            split_service.export_splits(conn, export_path, month=month)
                            body = export_path.read_bytes()
                    finally:
                        conn.close()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/csv; charset=utf-8")
                    self.send_header("Content-Disposition", 'attachment; filename="transaction-splits.csv"')
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except ValueError as error:
                    self._send_json({"error": str(error)}, 400)
                return
            if parsed.path == "/export.csv":
                try:
                    query = parse_qs(parsed.query)
                    raw_month = query.get("month", [""])[0]
                    if not raw_month:
                        raise ValueError("月份须采用有效的 YYYY-MM 日期")
                    month = _month(raw_month)
                    with TemporaryDirectory(prefix=".ledger-export-") as folder:
                        export_path = Path(folder) / f"ledger-{month}.csv"
                        ledger.export_csv(export_path, month)
                        body = export_path.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/csv; charset=utf-8")
                    self.send_header("Content-Disposition", f'attachment; filename="ledger-{month}.csv"')
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(body)
                except (TypeError, ValueError, OverflowError) as error:
                    self._send_json({"error": str(error)}, 400)
                return
            if parsed.path != "/api/dashboard":
                super().do_GET()
                return
            try:
                query = parse_qs(parsed.query)
                month = _month(query.get("month", [None])[0])
                year, month_number = (int(part) for part in month.split("-"))
                category = query.get("category", [""])[0] or None
                search = query.get("q", [""])[0] or None
                summaries = [
                    {
                        "month": item,
                        **ledger.summary(item),
                        "has_transactions": bool(ledger.transactions(month=item)),
                    }
                    for item in _recent_months(month)
                ]
                month_start = date(year, month_number, 1)
                month_end = date(year, month_number, calendar.monthrange(year, month_number)[1])
                month_occurrences = recurring_ledger.occurrences(month_start, month_end)
                upcoming = recurring_ledger.upcoming(days=30)
                bill_accounts = {
                    item["id"]: item.get("account_id")
                    for item in recurring_ledger.list_bills()
                }
                for item in [*upcoming, *month_occurrences]:
                    item["account_id"] = bill_accounts.get(item["bill_id"])
                next_due_dates = {
                    item["id"]: item["next_due_date"]
                    for item in recurring_ledger.list_bills(include_paused=False)
                }
                for item in [*upcoming, *month_occurrences]:
                    item["can_generate"] = (
                        item["status"] == "pending"
                        and item["due_date"] == next_due_dates.get(item["bill_id"])
                    )
                transactions = ledger.transactions(month=month, category=category, search=search)
                attachment_counts = receipt_attachments.attachment_counts(
                    db_path, [int(item["id"]) for item in transactions]
                )
                for transaction in transactions:
                    count = attachment_counts.get(int(transaction["id"]), 0)
                    transaction["attachment_count"] = count
                    transaction["receipt_url"] = (
                        f"/transactions/{int(transaction['id'])}/attachments" if count else ""
                    )
                self._send_json({
                    "summary": ledger.summary(month),
                    "transactions": transactions,
                    "budgets": category_budget_service.monthly_progress(ledger, month),
                    "category_budget_overview": category_budget_service.monthly_overview(ledger, month),
                    "rules": ledger.rules(),
                    "trend": summaries,
                    "recurring_bills": {
                        "summary": recurring_ledger.monthly_summary(year, month_number),
                        "upcoming": upcoming,
                        "month_occurrences": month_occurrences,
                    },
                })
            except (ValueError, OverflowError) as error:
                self._send_json({"error": str(error)}, 400)

        def do_POST(self) -> None:
            path = urlparse(self.path).path
            if path == "/api/uncategorized-category/preview":
                try:
                    payload = self._read_json()
                    preview = ledger.preview_uncategorized_category(
                        payload.get("keyword"),
                        payload.get("from_date") or None,
                        payload.get("to_date") or None,
                    )
                    with ledger._connection() as db:
                        preview["categories"] = [
                            str(row["category"])
                            for row in db.execute(
                                "SELECT DISTINCT category FROM ("
                                "SELECT category FROM transactions "
                                "UNION ALL SELECT category FROM splits "
                                "UNION ALL SELECT category FROM budgets "
                                "UNION ALL SELECT category FROM rules) "
                                "WHERE category <> ? AND category <> '' ORDER BY category",
                                (UNCATEGORIZED,),
                            )
                        ]
                    self._send_json(preview)
                except (TypeError, ValueError, OverflowError, json.JSONDecodeError) as error:
                    self._send_json({"error": str(error) or "请求内容格式错误"}, 400)
                return
            if path == "/api/uncategorized-category/confirm":
                try:
                    payload = self._read_json()
                    updated = ledger.confirm_uncategorized_category(
                        payload.get("keyword"),
                        payload.get("category"),
                        payload.get("token"),
                        payload.get("from_date") or None,
                        payload.get("to_date") or None,
                    )
                    self._send_json({"updated": updated})
                except (TypeError, ValueError, OverflowError, sqlite3.IntegrityError, json.JSONDecodeError) as error:
                    self._send_json({"error": str(error) or "请求内容格式错误"}, 400)
                return
            attachment_match = re.fullmatch(r"/api/transactions/(\d+)/attachment", path)
            if attachment_match:
                transaction_id = int(attachment_match.group(1))
                try:
                    if not self._transaction_exists(transaction_id):
                        self._send_json({"error": "找不到交易"}, 404)
                        return
                    filename, content_type, data = self._read_receipt_upload()
                    attachment = receipt_attachments.add_attachment(
                        db_path, transaction_id, filename, content_type, data
                    )
                    self._send_json({"attachment": attachment}, 201)
                except (TypeError, ValueError, OverflowError, sqlite3.IntegrityError) as error:
                    message = str(error) or "上传内容格式错误"
                    self._send_json({"error": message}, 404 if "找不到" in message else 400)
                return
            archive_match = re.fullmatch(r"/api/savings-goals/([^/]+)/archive", path)
            complete_match = re.fullmatch(r"/api/savings-goals/([^/]+)/complete", path)
            deposit_match = re.fullmatch(r"/api/savings-goals/([^/]+)/deposits", path)
            if path == "/api/savings-goals" or archive_match or complete_match or deposit_match:
                try:
                    payload = self._read_json()
                    if path == "/api/savings-goals":
                        raw_account_id = payload.get("account_id")
                        goal = savings_goals.create_goal(
                            payload.get("name"),
                            payload.get("target_amount_cents"),
                            payload.get("target_date"),
                            account_id=(
                                _account_id(raw_account_id)
                                if raw_account_id not in (None, "") else None
                            ),
                        )
                        self._send_json({"goal": _savings_goal_payload(goal)}, 201)
                    elif archive_match:
                        goal = savings_goals.archive_goal(unquote(archive_match.group(1)))
                        self._send_json({"goal": _savings_goal_payload(goal)})
                    elif complete_match:
                        goal = savings_goals.complete_goal(unquote(complete_match.group(1)))
                        self._send_json({"goal": _savings_goal_payload(goal)})
                    else:
                        assert deposit_match is not None
                        deposit = savings_goals.add_deposit(
                            unquote(deposit_match.group(1)),
                            payload.get("amount_cents"),
                            payload.get("date"),
                            payload.get("note", ""),
                        )
                        self._send_json({"deposit": _savings_deposit_payload(deposit)}, 201)
                except (KeyError, TypeError, ValueError, OverflowError, json.JSONDecodeError) as error:
                    message = str(error) or "请求内容格式错误"
                    self._send_json({"error": message}, 404 if "找不到" in message else 400)
                return
            if path.startswith("/api/shared-expenses"):
                try:
                    payload = self._read_json()
                    if path == "/api/shared-expenses":
                        member_names = payload.get("member_names")
                        if not isinstance(member_names, list):
                            raise ValueError("请填写活动成员")
                        activity = shared_expenses.create_activity(
                            payload.get("name"), member_names, payload.get("currency", "CNY")
                        )
                    elif member_match := re.fullmatch(r"/api/shared-expenses/([^/]+)/members", path):
                        activity = shared_expenses.add_member(
                            unquote(member_match.group(1)), payload.get("name")
                        )
                    elif expense_match := re.fullmatch(r"/api/shared-expenses/([^/]+)/expenses", path):
                        activity_id = unquote(expense_match.group(1))
                        expense_id = payload.get("expense_id")
                        split_mode = payload.get("split_mode")
                        if split_mode == "equal":
                            participants = payload.get("participants")
                            if not isinstance(participants, list):
                                raise ValueError("请选择参与分摊的成员")
                            shares = None
                        elif split_mode == "custom":
                            shares = payload.get("shares")
                            if not isinstance(shares, dict):
                                raise ValueError("请填写每位成员的分摊金额")
                            participants = None
                        else:
                            raise ValueError("分摊方式无效")
                        fields = (
                            activity_id, payload.get("title"), payload.get("payer_id"),
                            payload.get("amount_cents"), participants, shares,
                        )
                        if expense_id is None:
                            activity = shared_expenses.add_expense(*fields)
                        elif isinstance(expense_id, str) and expense_id:
                            activity = shared_expenses.update_expense(
                                activity_id, expense_id, *fields[1:]
                            )
                        else:
                            raise ValueError("开销编号无效")
                    elif settle_match := re.fullmatch(r"/api/shared-expenses/([^/]+)/transfers/([^/]+)/settle", path):
                        activity = shared_expenses.mark_transfer_settled(
                            unquote(settle_match.group(1)), unquote(settle_match.group(2))
                        )
                    else:
                        self._send_json({"error": "未找到该接口"}, 404)
                        return
                    self._send_json({
                        "activity": activity,
                        "share_text": shared_expenses.share_text(str(activity["id"])),
                    })
                except (KeyError, TypeError, ValueError, OverflowError, json.JSONDecodeError) as error:
                    message = str(error) or "请求内容格式错误"
                    self._send_json({"error": message}, 404 if "找不到" in message else 400)
                return
            if path == "/api/statement-reconciliation/preview":
                try:
                    payload = self._read_json(max_bytes=56 * 1024 * 1024)
                    result = reconciliation_service.preview_statement(
                        db_path,
                        payload.get("csv_text", ""),
                        mapping=payload.get("mapping"),
                        account_id=payload.get("account_id"),
                        date_from=payload.get("date_from"),
                        date_to=payload.get("date_to"),
                        date_window_days=payload.get("date_window_days", 3),
                        amount_direction=payload.get("amount_direction", "signed"),
                        encoding=payload.get("encoding"),
                        date_format=payload.get("date_format", "auto"),
                        decimal_separator=payload.get("decimal_separator", "."),
                        thousands_separator=payload.get("thousands_separator", ","),
                        source_name=payload.get("filename"),
                    )
                    self._send_json(result)
                except (KeyError, TypeError, ValueError, OverflowError, json.JSONDecodeError) as error:
                    self._send_json({"error": str(error) or "请求内容格式错误"}, 400)
                return
            reconciliation_item_match = re.fullmatch(
                r"/api/statement-reconciliation/([^/]+)/items/([^/]+)/(link|confirm)", path
            )
            if reconciliation_item_match:
                session_id, item_id, action = map(unquote, reconciliation_item_match.groups())
                try:
                    payload = self._read_json()
                    if action == "link":
                        result = reconciliation_service.link_statement_item(
                            db_path, session_id, item_id, payload.get("transaction_id")
                        )
                    else:
                        result = reconciliation_service.confirm_missing(
                            db_path, session_id, item_id, category=payload.get("category", "未分类")
                        )
                    self._send_json(result)
                except (KeyError, TypeError, ValueError, OverflowError, json.JSONDecodeError) as error:
                    message = str(error) or "请求内容格式错误"
                    self._send_json({"error": message}, 404 if "找不到" in message else 400)
                return
            if path == "/api/import-transactions/preview":
                try:
                    payload = self._read_json(max_bytes=56 * 1024 * 1024)
                    self._send_json(self._import_preview(payload))
                except (KeyError, TypeError, ValueError, OverflowError, json.JSONDecodeError) as error:
                    self._send_json({"error": str(error) or "请求内容格式错误"}, 400)
                return
            if path == "/api/import-transactions/commit":
                try:
                    payload = self._read_json(max_bytes=56 * 1024 * 1024)
                    skip_duplicates = payload.get("skip_duplicates", True)
                    if not isinstance(skip_duplicates, bool):
                        raise ValueError("重复记录选项格式错误")
                    preview = self._import_preview(payload)
                    should_save = payload.get("save_mapping", False)
                    if not isinstance(should_save, bool):
                        raise ValueError("保存映射选项格式错误")
                    saved_mapping = None
                    if should_save:
                        name = str(payload.get("mapping_name") or "").strip()
                        if not name:
                            raise ValueError("映射名称不能为空")
                        saved_mapping = import_service.save_mapping(
                            db_path, name, preview["mapping"], preview["amount_direction"]
                        )
                    result = import_service.commit_import(
                        db_path,
                        preview,
                        preview["source_name"],
                        row_overrides=payload.get("row_overrides"),
                        skip_duplicates=skip_duplicates,
                    )
                    for error in result["errors"]:
                        match = re.match(r"第 (\d+) 行：(.*)", error)
                        if match:
                            line_number = int(match.group(1))
                            row = next(
                                (item for item in preview["rows"] if item.get("line_number") == line_number),
                                None,
                            )
                            if row is not None:
                                row.update(status="error", error=match.group(2))
                    result.update(
                        failed=len(result["errors"]),
                        failed_csv=self._import_failures_csv(preview, skip_duplicates),
                        summary={
                            "imported": result["imported"],
                            "duplicates": result["duplicates"],
                            "failed": len(result["errors"]),
                        },
                    )
                    if saved_mapping is not None:
                        result["saved_mapping"] = saved_mapping
                    self._send_json(result)
                except (KeyError, TypeError, ValueError, OverflowError, json.JSONDecodeError) as error:
                    self._send_json({"error": str(error) or "请求内容格式错误"}, 400)
                return
            if path == "/api/import-transactions/undo":
                try:
                    payload = self._read_json()
                    result = import_service.undo_import(db_path, str(payload.get("batch_id") or ""))
                    result["ok"] = True
                    self._send_json(result)
                except (KeyError, TypeError, ValueError, OverflowError, json.JSONDecodeError) as error:
                    self._send_json({"error": str(error) or "请求内容格式错误"}, 400)
                return
            transfer_match = re.fullmatch(r"/api/transfers/(\d+)", path)
            if path in ("/api/accounts", "/api/transfers") or transfer_match:
                try:
                    payload = self._read_json()
                    if path == "/api/accounts":
                        account = account_ledger.create_account(
                            str(payload.get("name", "")), parse_money(payload.get("opening_balance", "0"))
                        )
                        self._send_json({"account": account}, 201)
                    else:
                        transfer = {
                            "from_account_id": _account_id(payload.get("from_account_id")),
                            "to_account_id": _account_id(payload.get("to_account_id")),
                            "amount_cents": parse_money(payload.get("amount", "")),
                            "date": payload.get("date", ""),
                            "note": payload.get("note", ""),
                        }
                        if transfer_match:
                            saved = account_ledger.update_transfer(int(transfer_match.group(1)), **transfer)
                        else:
                            saved = account_ledger.create_transfer(**transfer)
                        self._send_json({"transfer": saved}, 200 if transfer_match else 201)
                except (KeyError, TypeError, ValueError, OverflowError, sqlite3.IntegrityError, json.JSONDecodeError) as error:
                    status = 404 if "找不到" in str(error) else 400
                    self._send_json({"error": str(error) or "请求内容格式错误"}, status)
                return
            refund_match = re.fullmatch(r"/api/transactions/(\d+)/refunds", path)
            if refund_match:
                try:
                    payload = self._read_json()
                    status = payload.get("status", "received")
                    if status not in {"received", "pending"}:
                        raise ValueError("退款状态须为到账或待退款")
                    raw_account_id = payload.get("account_id")
                    saved = ledger.register_refund(
                        int(refund_match.group(1)),
                        parse_money(payload.get("amount", "")),
                        date=payload.get("date"),
                        description=str(payload.get("description") or ""),
                        pending=status == "pending",
                        account_id=(
                            _account_id(raw_account_id)
                            if raw_account_id not in (None, "") else None
                        ),
                    )
                    self._send_json({
                        "refund": saved,
                        "refund_detail": ledger.refund_detail(int(saved["id"])),
                    }, 201)
                except (KeyError, TypeError, ValueError, OverflowError, sqlite3.IntegrityError, json.JSONDecodeError) as error:
                    message = str(error) or "请求内容格式错误"
                    self._send_json({"error": message}, 404 if "找不到" in message else 400)
                return
            if path == "/api/transactions":
                try:
                    payload = self._read_json()
                    amount_cents = parse_money(payload.get("amount", ""))
                    if amount_cents == 0:
                        raise ValueError("交易金额必须大于零或小于零")
                    raw_splits = payload.get("splits")
                    splits = None if raw_splits is None else _parse_split_rows(raw_splits)
                    account_id = payload.get("account_id")
                    saved = account_ledger.add_transaction(
                        payload.get("date", ""),
                        str(payload.get("description", "")),
                        amount_cents,
                        str(payload.get("category", "")),
                        _account_id(account_id) if account_id not in (None, "") else None,
                        splits=splits,
                    )
                    self._send_json({"transaction": saved}, 201)
                except (KeyError, TypeError, ValueError, OverflowError, sqlite3.IntegrityError, json.JSONDecodeError) as error:
                    status = 404 if "找不到" in str(error) else 400
                    self._send_json({"error": str(error) or "请求内容格式错误"}, status)
                return
            if path in ("/api/import", "/api/refund-links"):
                conn = None
                try:
                    payload = self._read_json()
                    conn = _refund_connection(db_path)
                    if path == "/api/import":
                        imported = decode_refund_csv(payload.get("csv", ""))
                        conn.executemany(
                            "INSERT INTO refund_app_transactions(id,date,description,category,kind,amount_cents) "
                            "VALUES (:id,:date,:description,:category,:kind,:amount_cents)", imported,
                        )
                        conn.commit()
                        self._send_json({"imported": len(imported)}, 201)
                    else:
                        refund_id = str(payload.get("refund_id", ""))
                        expense_id = str(payload.get("expense_id", ""))
                        links = link_refund(_refund_transactions(conn), _refund_links(conn), refund_id, expense_id)
                        conn.execute("DELETE FROM refund_app_links WHERE refund_id = ?", (refund_id,))
                        link = next(item for item in links if item["refund_id"] == refund_id)
                        conn.execute(
                            "INSERT INTO refund_app_links(refund_id, expense_id) VALUES (?, ?)",
                            (refund_id, link["expense_id"]),
                        )
                        conn.commit()
                        self._send_json({"refund_id": refund_id, "expense_id": link["expense_id"]})
                except (KeyError, TypeError, ValueError, sqlite3.IntegrityError, json.JSONDecodeError) as error:
                    self._send_json({"error": str(error) or "请求内容格式错误"}, 400)
                finally:
                    if conn is not None:
                        conn.close()
                return
            split_match = re.fullmatch(r"/api/transactions/(\d+)/splits", path)
            if split_match:
                try:
                    payload = self._read_json()
                    rows = _parse_split_rows(payload.get("splits"))
                    transaction_id = int(split_match.group(1))
                    conn = self._split_connection()
                    try:
                        split_service.set_splits(conn, transaction_id, rows)
                        transaction = split_service.get_transaction(conn, transaction_id)
                        splits = split_service.get_splits(conn, transaction_id)
                    finally:
                        conn.close()
                    self._send_json({
                        "ok": True,
                        "transaction": transaction,
                        "splits": splits,
                        "remaining_cents": int(transaction["amount_cents"]) - sum(int(item["amount_cents"]) for item in splits),
                    })
                except (KeyError, TypeError, ValueError, OverflowError, json.JSONDecodeError) as error:
                    status = 404 if "找不到交易" in str(error) else 400
                    self._send_json({"error": str(error) or "请求内容格式错误"}, status)
                return
            if not path.startswith("/api/"):
                super().do_POST()
                return
            try:
                payload = self._read_json()
                if self.path == "/api/category":
                    category = str(payload.get("category", "")).strip()
                    if not category:
                        raise ValueError("分类不能为空")
                    ledger.set_category(int(payload["id"]), category)
                    self._send_json({"ok": True})
                elif self.path == "/api/rules":
                    keyword = str(payload.get("keyword", "")).strip()
                    category = str(payload.get("category", "")).strip()
                    if not keyword or not category:
                        raise ValueError("关键词和分类不能为空")
                    ledger.add_rule(keyword, category)
                    self._send_json({"ok": True})
                elif self.path == "/api/budgets":
                    month = _month(payload.get("month"))
                    category = str(payload.get("category", "")).strip()
                    amount = payload.get("amount", 0)
                    if not category:
                        raise ValueError("分类不能为空")
                    budget = category_budget_service.save_budget(ledger, month, category, amount)
                    self._send_json({"budget": budget})
                elif path == "/api/budgets/copy":
                    month = _month(payload.get("month"))
                    result = category_budget_service.copy_previous_month(ledger, month)
                    self._send_json(result)
                elif path == "/api/budgets/active":
                    month = _month(payload.get("month"))
                    category = str(payload.get("category", "")).strip()
                    active = payload.get("active")
                    if not category:
                        raise ValueError("分类不能为空")
                    if not isinstance(active, bool):
                        raise ValueError("预算状态无效")
                    updated = category_budget_service.set_budget_active(ledger, month, category, active)
                    if not updated:
                        self._send_json({"error": "找不到该月分类预算"}, 404)
                    else:
                        self._send_json({"active": active})
                else:
                    self._send_json({"error": "未找到该接口"}, 404)
            except (KeyError, TypeError, ValueError, OverflowError, json.JSONDecodeError) as error:
                self._send_json({"error": str(error) or "请求内容格式错误"}, 400)

        def do_PUT(self) -> None:
            path = urlparse(self.path).path
            attachment_match = re.fullmatch(r"/api/transactions/(\d+)/attachment/(\d+)", path)
            if not attachment_match:
                self._send_json({"error": "未找到该接口"}, 404)
                return
            transaction_id, attachment_id = map(int, attachment_match.groups())
            try:
                if not self._transaction_exists(transaction_id):
                    self._send_json({"error": "找不到交易"}, 404)
                    return
                if not self._receipt_attachment(transaction_id, attachment_id):
                    self._send_json({"error": "找不到凭证"}, 404)
                    return
                filename, content_type, data = self._read_receipt_upload()
                attachment = receipt_attachments.replace_attachment(
                    db_path, attachment_id, filename, content_type, data
                )
                if attachment is None:
                    self._send_json({"error": "找不到凭证"}, 404)
                    return
                self._send_json({"attachment": attachment})
            except (TypeError, ValueError, OverflowError, sqlite3.IntegrityError) as error:
                message = str(error) or "上传内容格式错误"
                self._send_json({"error": message}, 404 if "找不到" in message else 400)

        def do_PATCH(self) -> None:
            path = urlparse(self.path).path
            goal_match = re.fullmatch(r"/api/savings-goals/([^/]+)", path)
            match = re.fullmatch(r"/api/transactions/(\d+)", path)
            if not match and not goal_match:
                self._send_json({"error": "未找到该接口"}, 404)
                return
            try:
                payload = self._read_json()
                if goal_match:
                    clear_date = "target_date" in payload and payload["target_date"] in (None, "")
                    clear_account = "account_id" in payload and payload["account_id"] in (None, "")
                    goal = savings_goals.edit_goal(
                        unquote(goal_match.group(1)),
                        name=payload.get("name") if "name" in payload else None,
                        target_cents=payload.get("target_amount_cents") if "target_amount_cents" in payload else None,
                        target_date=payload.get("target_date") if "target_date" in payload and not clear_date else None,
                        clear_target_date=clear_date,
                        account_id=(
                            _account_id(payload["account_id"])
                            if "account_id" in payload and not clear_account else None
                        ),
                        clear_account=clear_account,
                    )
                    self._send_json({"goal": _savings_goal_payload(goal)})
                    return
                fields = {}
                if "amount" in payload:
                    fields["amount_cents"] = parse_money(payload["amount"])
                if "date" in payload:
                    fields["date"] = payload["date"]
                if "description" in payload:
                    fields["description"] = str(payload["description"] or "")
                if "status" in payload:
                    status = payload["status"]
                    if status not in {"received", "pending"}:
                        raise ValueError("退款状态须为到账或待退款")
                    fields["pending"] = status == "pending"
                refund = ledger.update_refund(int(match.group(1)), **fields)
                self._send_json({
                    "refund": refund,
                    "refund_detail": ledger.refund_detail(int(refund["id"])),
                })
            except (KeyError, TypeError, ValueError, OverflowError, sqlite3.IntegrityError, json.JSONDecodeError) as error:
                message = str(error) or "请求内容格式错误"
                self._send_json({"error": message}, 404 if "找不到" in message else 400)

        def do_DELETE(self) -> None:
            parsed = urlparse(self.path)
            attachment_match = re.fullmatch(
                r"/api/transactions/(\d+)/attachment/(\d+)", parsed.path
            )
            if attachment_match:
                transaction_id, attachment_id = map(int, attachment_match.groups())
                if not self._receipt_attachment(transaction_id, attachment_id):
                    self._send_json({"error": "找不到凭证"}, 404)
                    return
                deleted = receipt_attachments.delete_attachment(db_path, attachment_id)
                if deleted:
                    self._send_json({"ok": True})
                else:
                    self._send_json({"error": "找不到凭证"}, 404)
                return
            goal_match = re.fullmatch(r"/api/savings-goals/([^/]+)", parsed.path)
            if goal_match:
                try:
                    savings_goals.delete_goal(unquote(goal_match.group(1)))
                    self._send_json({"ok": True})
                except (TypeError, ValueError, OverflowError) as error:
                    message = str(error)
                    self._send_json({"error": message}, 404 if "找不到" in message else 400)
                return
            member_match = re.fullmatch(r"/api/shared-expenses/([^/]+)/members/([^/]+)", parsed.path)
            expense_match = re.fullmatch(r"/api/shared-expenses/([^/]+)/expenses/([^/]+)", parsed.path)
            if member_match or expense_match:
                try:
                    if member_match:
                        activity = shared_expenses.remove_member(
                            unquote(member_match.group(1)), unquote(member_match.group(2))
                        )
                    else:
                        assert expense_match is not None
                        activity = shared_expenses.delete_expense(
                            unquote(expense_match.group(1)), unquote(expense_match.group(2))
                        )
                    self._send_json({
                        "activity": activity,
                        "share_text": shared_expenses.share_text(str(activity["id"])),
                    })
                except (KeyError, TypeError, ValueError) as error:
                    message = str(error)
                    self._send_json({"error": message}, 404 if "找不到" in message else 400)
                return
            if parsed.path == "/api/budgets":
                try:
                    query = parse_qs(parsed.query)
                    month = _month(query.get("month", [None])[0])
                    category = query.get("category", [""])[0]
                    deleted = category_budget_service.delete_budget(ledger, month, category)
                    self._send_json({"deleted": deleted})
                except (TypeError, ValueError, OverflowError) as error:
                    self._send_json({"error": str(error)}, 400)
                return
            transfer_match = re.fullmatch(r"/api/transfers/(\d+)", parsed.path)
            if transfer_match:
                try:
                    account_ledger.delete_transfer(int(transfer_match.group(1)))
                    self._send_json({"ok": True})
                except ValueError as error:
                    self._send_json({"error": str(error)}, 404 if "找不到" in str(error) else 400)
                return
            refund_match = re.fullmatch(r"/api/transactions/(\d+)", parsed.path)
            if refund_match:
                try:
                    deleted = ledger.delete_refund(int(refund_match.group(1)))
                    if not deleted:
                        self._send_json({"error": f"找不到退款：{refund_match.group(1)}"}, 404)
                    else:
                        self._send_json({"ok": True})
                except ValueError as error:
                    message = str(error)
                    self._send_json({"error": message}, 404 if "找不到" in message else 400)
                return
            if urlparse(self.path).path == "/api/refund-links":
                conn = _refund_connection(db_path)
                try:
                    refund_id = parse_qs(urlparse(self.path).query).get("refund_id", [""])[0]
                    links = unlink_refund(_refund_links(conn), refund_id)
                    conn.execute("DELETE FROM refund_app_links WHERE refund_id = ?", (refund_id,))
                    conn.commit()
                    self._send_json({"refund_id": refund_id, "linked": any(item["refund_id"] == refund_id for item in links)})
                finally:
                    conn.close()
                return
            match = re.fullmatch(r"/api/transactions/(\d+)/splits", urlparse(self.path).path)
            if not match:
                super().do_DELETE()
                return
            conn = self._split_connection()
            try:
                split_service.undo_splits(conn, int(match.group(1)))
                self._send_json({"ok": True, "splits": []})
            except ValueError as error:
                status = 404 if "找不到交易" in str(error) else 400
                self._send_json({"error": str(error)}, status)
            finally:
                conn.close()

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer((host, port), Handler)
    try:
        server.serve_forever()
    finally:
        server.server_close()
