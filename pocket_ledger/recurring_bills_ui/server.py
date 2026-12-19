"""用于查看和管理固定账单的轻量本地网页。"""

from __future__ import annotations

import datetime as dt
import calendar
import html
import os
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from pocket_ledger.argparse_zh import SimplifiedChineseArgumentParser
from pocket_ledger.recurring_bills import Ledger
from pocket_ledger.account_transfers.service import Ledger as AccountLedger


CADENCES = (("weekly", "每周"), ("monthly", "每月"), ("yearly", "每年"))


def _value(row, *names, default=""):
    for name in names:
        if isinstance(row, dict) and name in row:
            return row[name]
        if hasattr(row, name):
            return getattr(row, name)
    return default


def _money(cents):
    try:
        return f"¥{int(cents) / 100:,.2f}"
    except (TypeError, ValueError):
        return "¥0.00"


def _cents(value):
    try:
        amount = Decimal(value.strip())
        cents = amount * 100
    except (InvalidOperation, AttributeError):
        raise ValueError("金额格式不正确，请输入例如 128.50 的金额。") from None
    if not amount.is_finite() or cents != cents.to_integral_value() or amount <= 0:
        raise ValueError("金额必须大于零，且最多保留两位小数。")
    return int(cents)


def _esc(value):
    return html.escape(str(value if value is not None else ""), quote=True)


def _default_due():
    return dt.date.today().isoformat()


def _cadence_label(value):
    return dict(CADENCES).get(str(value), str(value or ""))


def _options(items, selected=None, *, include_blank=False):
    bits = ['<option value="">请选择</option>'] if include_blank else []
    for item in items:
        value = _value(item, "id", "transaction_id", default="")
        label = _value(item, "description", "name", "title", default=f"交易 {value}")
        date = _value(item, "date", "transaction_date", default="")
        amount = abs(int(_value(item, "amount_cents", "amount", default=0)))
        label = f"{date} · {label} · {_money(amount)}"
        choice = " selected" if str(value) == str(selected) else ""
        bits.append(f'<option value="{_esc(value)}"{choice}>{_esc(label)}</option>')
    return "".join(bits)


def _source_options(items, selected=None):
    bits = ['<option value="">不指定</option>']
    for item in items:
        value = _value(item, "id", "transaction_id", default="")
        name = _value(item, "description", "name", "title", default=f"交易 {value}")
        date = _value(item, "date", "transaction_date", default="")
        cents = abs(int(_value(item, "amount_cents", "amount", default=0)))
        kind = _value(item, "kind", default="income" if int(_value(item, "amount_cents", "amount", default=0)) > 0 else "expense")
        category = _value(item, "category", default="")
        label = f"{date} · {name} · {_money(cents)}"
        choice = " selected" if str(value) == str(selected) else ""
        bits.append(
            f'<option value="{_esc(value)}" data-name="{_esc(name)}" data-cents="{cents}" '
            f'data-kind="{_esc(kind)}" data-category="{_esc(category)}"{choice}>'
            f"{_esc(label)}</option>"
        )
    return "".join(bits)


def _cadence_options(selected=None):
    return "".join(
        f'<option value="{code}"{" selected" if code == selected else ""}>{label}</option>'
        for code, label in CADENCES
    )


def _kind_options(selected=None):
    return "".join(
        f'<option value="{code}"{" selected" if code == selected else ""}>{label}</option>'
        for code, label in (("expense", "支出"), ("income", "收入"))
    )


def _account_options(accounts, selected=None):
    bits = [f'<option value=""{" selected" if selected in (None, "") else ""}>不指定账户</option>']
    for account in accounts:
        value = _value(account, "id", default="")
        name = _value(account, "name", default=f"账户 {value}")
        choice = " selected" if str(value) == str(selected) else ""
        bits.append(f'<option value="{_esc(value)}"{choice}>{_esc(name)}</option>')
    return "".join(bits)


def _optional_account_id(value):
    value = (value or "").strip()
    if not value:
        return None
    if not value.isdecimal() or int(value) <= 0:
        raise ValueError("账户编号须为正整数")
    return int(value)


def _categories(ledger):
    return sorted({
        str(_value(tx, "category", default="")).strip()
        for tx in ledger.list_transactions(limit=10000)
        if str(_value(tx, "category", default="")).strip()
    })


def _validated_create_preview(ledger, fields, accounts):
    name = fields.get("name", "").strip()
    if not name:
        raise ValueError("账单名称不能为空")
    amount_cents = _cents(fields.get("amount", ""))
    cadence = fields.get("cadence", "monthly")
    if cadence not in dict(CADENCES):
        raise ValueError("请选择每周、每月或每年的周期")
    try:
        due = dt.date.fromisoformat(fields.get("next_due", ""))
    except ValueError:
        raise ValueError("首次日期须采用有效的 YYYY-MM-DD 日期") from None
    kind = fields.get("kind", "expense")
    if kind not in {"expense", "income"}:
        raise ValueError("收支类型不正确")
    category = (fields.get("category") or ("固定收入" if kind == "income" else "固定支出")).strip()
    if not category:
        raise ValueError("账单分类不能为空")
    account_id = _optional_account_id(fields.get("account_id"))
    account = next((row for row in accounts if _value(row, "id") == account_id), None)
    if account_id is not None and account is None:
        raise ValueError("所选账户不存在，请返回账单列表重新选择")
    source_id = fields.get("source_transaction_id", "").strip()
    if source_id and (not source_id.isdecimal() or int(source_id) <= 0):
        raise ValueError("来源交易编号须为正整数")
    source = ledger.get_transaction(int(source_id)) if source_id else None
    if source_id:
        if source is None:
            raise ValueError("找不到来源交易")
        source_amount = int(_value(source, "amount_cents", default=0))
        if source_amount == 0 or (source_amount < 0) != (kind == "expense"):
            raise ValueError("来源交易的收支类型与固定账单不一致")
    return {
        "name": name, "amount": f"{Decimal(amount_cents) / 100:.2f}",
        "kind": kind, "category": category, "cadence": cadence,
        "next_due": due.isoformat(), "account_id": account_id or "",
        "source_transaction_id": int(source_id) if source_id else "",
    }, account, source


def _create_preview_page(base_path, month_value, fields, account, source):
    due = dt.date.fromisoformat(fields["next_due"])
    amount_cents = _cents(fields["amount"])
    month_days = calendar.monthrange(due.year, due.month)[1]
    count = (month_days - due.day) // 7 + 1 if fields["cadence"] == "weekly" else 1
    month_query = f"?month={_esc(month_value)}" if month_value else ""
    hidden_fields = "".join(
        f'<input type="hidden" name="{_esc(name)}" value="{_esc(value)}">'
        for name, value in fields.items()
    )
    kind_label = "收入" if fields["kind"] == "income" else "支出"
    source_detail = (
        f'<dt>来源交易</dt><dd>#{_esc(fields["source_transaction_id"])} · '
        f'{_esc(_value(source, "description", default=""))}</dd>'
        if source is not None else ""
    )
    return f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>预览新计划 · 固定账单</title>
<style>body{{max-width:680px;margin:36px auto;padding:0 18px;background:#f4f6f8;color:#192a3a;font:16px/1.6 system-ui,sans-serif}}section{{background:white;border:1px solid #e1e7eb;border-radius:10px;padding:20px}}dt{{color:#657684}}dd{{margin:0 0 12px;font-weight:600}}.actions{{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-top:20px}}a,button{{font:inherit;border-radius:6px;padding:9px 13px}}a{{color:#22516b}}button{{border:0;background:#17638b;color:white;cursor:pointer}}.hint{{color:#657684}}</style></head>
<body><p><a href="{_esc(base_path or '/')}{month_query}">← 返回固定账单</a></p><section><h1>预览新固定账单计划</h1>
<p>尚未创建计划，也未入账。确认仅保存计划，不会生成真实交易，也不会改变实际收支统计或账户余额。</p>
<dl><dt>账单名称</dt><dd>{_esc(fields['name'])}</dd><dt>周期</dt><dd>{_esc(_cadence_label(fields['cadence']))}</dd>
<dt>首次日期</dt><dd>{_esc(fields['next_due'])}</dd><dt>收支类型</dt><dd>{kind_label}</dd>
<dt>分类</dt><dd>{_esc(fields['category'])}</dd><dt>账户</dt><dd>{_esc(_value(account, 'name', default='不指定账户'))}</dd>{source_detail}</dl>
<h2>首笔交易预览（尚未入账）</h2><p>{_esc(fields['next_due'])} · {_esc(fields['name'])} · {kind_label} {_money(amount_cents)} · {_esc(fields['category'])}</p>
<p><strong>本计划首月预计总额（{due.year}年{due.month}月，{count} 笔）：{_money(amount_cents * count)}</strong></p>
<p class="hint">预计总额仅包含本计划首次月份内的交易，不含其他账单，也不是已入账金额。后续按所选周期持续安排；月末日期按账单规则调整。</p>
<p class="hint">创建后如需入账，请在账单列表预览并确认单笔交易，或使用月度补记预览后确认。</p>
<div class="actions"><form method="post" action="{_esc(base_path)}/create{month_query}">{hidden_fields}<button>确认创建计划（不入账）</button></form><a href="{_esc(base_path or '/')}{month_query}">取消创建</a></div></section></body></html>'''


def _validated_preview(ledger, bill_id, fields, accounts):
    bill = ledger.get_bill(bill_id)
    if bill is None:
        raise ValueError("找不到固定账单")
    if bool(_value(bill, "paused", default=False)):
        raise ValueError("固定账单已暂停，不能生成交易")
    occurrence = dt.date.fromisoformat(fields.get("occurrence_date", ""))
    due = dt.date.fromisoformat(str(_value(bill, "next_due_date", default="")))
    if occurrence != due:
        raise ValueError(f"只能预览下一期账单：{due.isoformat()}")
    transaction_date = dt.date.fromisoformat(fields.get("transaction_date", ""))
    amount_cents = _cents(fields.get("amount", ""))
    category = fields.get("category", "").strip()
    if not category:
        raise ValueError("交易分类不能为空")
    raw_account_id = fields.get("account_id", "").strip()
    if raw_account_id and (not raw_account_id.isdecimal() or int(raw_account_id) <= 0):
        raise ValueError("账户编号须为正整数")
    account_id = int(raw_account_id) if raw_account_id else None
    account = next((row for row in accounts if str(_value(row, "id", default="")) == str(account_id)), None)
    if account_id is not None and account is None:
        raise ValueError("所选账户不存在，请返回账单列表重新选择")
    return bill, occurrence, transaction_date, amount_cents, category, account_id, account


def _preview_page(base_path, month_value, bill, occurrence, transaction_date, amount_cents,
                  category, account_id, account):
    bill_id = _value(bill, "id", "bill_id", default="")
    name = _value(bill, "name", "bill_name", default="固定账单")
    kind = _value(bill, "kind", default="expense")
    account_name = _value(account, "name", default="不指定账户")
    signed = "收入" if kind == "income" else "支出"
    month_query = f"?month={_esc(month_value)}" if month_value else ""
    return f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>核对本期交易 · 固定账单</title>
<style>body{{max-width:680px;margin:36px auto;padding:0 18px;background:#f4f6f8;color:#192a3a;font:16px/1.6 system-ui,sans-serif}}section{{background:white;border:1px solid #e1e7eb;border-radius:10px;padding:20px}}dt{{color:#657684}}dd{{margin:0 0 12px;font-weight:600}}.actions{{display:flex;gap:10px;margin-top:20px}}a,button{{font:inherit;border-radius:6px;padding:9px 13px}}a{{color:#22516b}}button{{border:0;background:#17638b;color:white;cursor:pointer}}.hint{{color:#657684}}</style></head>
<body><p><a href="{_esc(base_path or '/')}{month_query}">← 返回固定账单</a></p><section><h1>生成前核对</h1>
<p class="hint">确认后才会写入账本，并更新月度统计与所选账户余额。</p>
<dl><dt>账单</dt><dd>{_esc(name)}</dd><dt>账期</dt><dd>{_esc(occurrence.isoformat())}</dd>
<dt>交易日期</dt><dd>{_esc(transaction_date.isoformat())}</dd><dt>收支类型</dt><dd>{signed}</dd>
<dt>金额</dt><dd>{_money(amount_cents)}</dd><dt>分类</dt><dd>{_esc(category)}</dd>
<dt>账户</dt><dd>{_esc(account_name)}</dd></dl>
<div class="actions"><form method="post" action="{_esc(base_path)}/generate/{_esc(bill_id)}{month_query}">
<input type="hidden" name="occurrence_date" value="{_esc(occurrence.isoformat())}">
<input type="hidden" name="amount" value="{amount_cents / 100:.2f}">
<input type="hidden" name="transaction_date" value="{_esc(transaction_date.isoformat())}">
<input type="hidden" name="category" value="{_esc(category)}">
<input type="hidden" name="account_id" value="{_esc(account_id or '')}">
<button>确认生成交易</button></form><a href="{_esc(base_path or '/')}{month_query}">返回修改</a></div></section></body></html>'''


def _backfill_preview_page(base_path, result):
    month = result["month"]
    month_label = _esc(month)
    month_query = f"?month={_esc(month)}"
    rows = []
    missing_count = 0
    for item in result["occurrences"]:
        status = item["status"]
        transaction = "—"
        if status == "missing":
            status_label = '<span class="status pending">待补记</span>'
            missing_count += 1
        elif status == "paid":
            status_label = '<span class="status paid">已支付</span>'
            paid_amount = int(item["transaction_amount_cents"])
            transaction = (
                f'交易 #{_esc(item["transaction_id"])} · {_esc(item["transaction_description"])}'
                f'<br><small>{_esc(item["transaction_date"])} · '
                f'{"+" if paid_amount >= 0 else "−"}{_money(abs(paid_amount))} · '
                f'{_esc(item["transaction_category"])}</small>'
            )
        else:
            status_label = '<span class="status skipped">已跳过</span>'
        kind = item["kind"]
        amount = f'{"+" if kind == "income" else "−"}{_money(item["amount_cents"])}'
        rows.append(
            f'<tr><td>{_esc(item["due_date"])}</td>'
            f'<td>{_esc(item["name"])}</td><td>{_esc(item["category"])}</td>'
            f'<td class="money">{amount}</td><td>{status_label}</td><td>{transaction}</td></tr>'
        )
    if not rows:
        rows.append('<tr><td colspan="6" class="empty">该月没有固定账单账期。</td></tr>')
    if missing_count:
        action = (
            f'<form method="post" action="{_esc(base_path)}/backfill/confirm{month_query}">'
            f'<input type="hidden" name="month" value="{month_label}">'
            '<button>确认补记待补账期</button></form>'
        )
    else:
        action = '<p class="empty">该月没有待补记账期。</p>'
    return f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>预览补记 · 固定账单</title>
<style>body{{max-width:1040px;margin:36px auto;padding:0 18px;background:#f4f6f8;color:#192a3a;font:16px/1.6 system-ui,sans-serif}}section{{background:white;border:1px solid #e1e7eb;border-radius:10px;padding:20px;margin:16px 0}}.table-wrap{{overflow-x:auto}}table{{border-collapse:collapse;width:100%}}th,td{{padding:.7rem .5rem;text-align:left;border-bottom:1px solid #edf0f2;vertical-align:top}}th,small,.muted{{color:#657684}}.money{{white-space:nowrap}}.status{{font-size:.84rem;font-weight:650;border-radius:20px;padding:.2rem .55rem;white-space:nowrap}}.paid{{color:#17633c;background:#e6f5ec}}.pending{{color:#865615;background:#fff2d8}}.skipped{{color:#526574;background:#edf0f2}}.empty{{text-align:center;color:#657684;padding:1.4rem}}.actions{{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-top:20px}}a,button{{font:inherit;border-radius:6px;padding:9px 13px}}a{{color:#22516b}}button{{border:0;background:#17638b;color:white;cursor:pointer}}</style></head>
<body><p><a href="{_esc(base_path or '/')}{month_query}">← 返回固定账单</a></p><section><h1>预览 {month_label} 补记</h1>
<p>此页仅供预览，不会写入账本。点击确认后才会按账期日期补记交易；确认时会重新检查待补记账期，避免重复补记。</p>
<p>待补记合计 {_money(result['total_pending_cents'])}，其中支出 {_money(result['total_expense_cents'])}，收入 {_money(result['total_income_cents'])}。</p>
<div class="table-wrap"><table><thead><tr><th>账期</th><th>固定账单</th><th>分类</th><th>账单金额</th><th>状态</th><th>已关联交易</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>
<div class="actions">{action}<a href="{_esc(base_path or '/')}{month_query}">返回账单</a></div></section></body></html>'''


def _month_start(value):
    if value is None:
        today = dt.date.today()
        return today.replace(day=1)
    if len(value) != 7 or value[4:5] != "-":
        raise ValueError("月份格式须为 YYYY-MM")
    try:
        year, month = (int(part) for part in value.split("-"))
        return dt.date(year, month, 1)
    except (TypeError, ValueError):
        raise ValueError("月份格式须为 YYYY-MM") from None


def _render(ledger, notice="", base_path="", source_transaction_id=None, accounts=(), selected_month=None):
    today = dt.date.today()
    month_start = _month_start(selected_month)
    month_label = f"{month_start.year}年{month_start.month}月"
    month_value = month_start.strftime("%Y-%m")
    month_query = f"?month={month_value}"
    summary = ledger.monthly_summary(month_start.year, month_start.month)
    upcoming = ledger.upcoming(days=183)
    bills = ledger.list_bills()
    transactions = ledger.list_transactions()
    categories = set(_categories(ledger))
    categories.update(
        str(_value(bill, "category", default="")).strip()
        for bill in bills
        if str(_value(bill, "category", default="")).strip()
    )
    category_options = "".join(
        f'<option value="{_esc(category)}">' for category in sorted(categories)
    )
    category_datalist = f'<datalist id="ledger-categories">{category_options}</datalist>'
    month_end = month_start.replace(day=calendar.monthrange(month_start.year, month_start.month)[1])
    monthly_occurrences = ledger.occurrences(month_start, month_end)
    account_options = _account_options(accounts)

    expected = _value(summary, "projected_cents", "expected_cents", "pending_cents", default=0)
    expected_income = _value(summary, "projected_income_cents", default=0)
    expected_net = _value(summary, "projected_net_cents", default=expected_income - expected)
    actual = _value(summary, "actual_expense_cents", default=0)
    actual_income = _value(summary, "actual_income_cents", default=0)
    total = _value(summary, "total_cents", default=None)
    source_transactions = [tx for tx in transactions if int(_value(tx, "amount_cents", "amount", default=0)) != 0]
    source_transaction = next(
        (tx for tx in source_transactions
         if str(_value(tx, "id", "transaction_id", default="")) == str(source_transaction_id)),
        None,
    )
    if source_transaction is None and source_transaction_id is not None:
        source_transaction = ledger.get_transaction(source_transaction_id)
        if not source_transaction or int(_value(source_transaction, "amount_cents", "amount", default=0)) == 0:
            source_transaction = None
        elif all(str(_value(tx, "id", "transaction_id", default="")) != str(source_transaction_id) for tx in source_transactions):
            source_transactions.insert(0, source_transaction)
    actual_rows = []
    for payment in _value(summary, "actual", default=[]) or []:
        bill_id = _value(payment, "bill_id", default="")
        transaction_id = _value(payment, "transaction_id", default="")
        transaction_date = _value(payment, "transaction_date", default="")
        occurrence_date = _value(payment, "occurrence_date", "transaction_date", default="")
        name = _value(payment, "bill_name", "name", default="固定账单")
        amount = _value(payment, "transaction_amount_cents", "amount_cents", default=0)
        description = _value(payment, "transaction_description", default="")
        actual_rows.append(
            f"<tr><td>{_esc(transaction_date)}</td><td>{_esc(name)}<br><small>账期 {_esc(occurrence_date)} · {_esc(description)} · 交易 #{_esc(transaction_id)}</small></td>"
            f"<td class=money>{_money(abs(int(amount)))}</td><td><span class=\"status paid\">已支付</span></td>"
            f'<td><form method="post" action="{base_path}/unlink/{_esc(bill_id)}{month_query}">'
            f'<input type="hidden" name="occurrence_date" value="{_esc(occurrence_date)}">'
            '<button class="secondary">解除关联</button></form></td></tr>'
        )
    if not actual_rows:
        actual_rows.append('<tr><td colspan="5" class="empty">本月还没有关联实际扣款。</td></tr>')

    monthly_rows = []
    for item in monthly_occurrences:
        bill_id = _value(item, "bill_id", "id", default="")
        due = _value(item, "due_date", "date", default="")
        name = _value(item, "name", "bill_name", default="固定账单")
        cents = _value(item, "amount_cents", "amount", default=0)
        category = _value(item, "category", default="固定支出")
        kind = _value(item, "kind", default="expense")
        occurrence_status = str(_value(item, "status", default="pending"))
        transaction_id = _value(item, "transaction_id", "linked_transaction_id", default="")
        bill = next((row for row in bills if str(_value(row, "id", "bill_id", default="")) == str(bill_id)), {})
        can_generate = (
            occurrence_status in {"pending", "overdue"}
            and str(_value(bill, "next_due_date", "next_due", default="")) == str(due)
        )
        if occurrence_status == "paid":
            status = '<span class="status paid">已支付</span>'
            action = (
                f'<form class="inline" method="post" action="{base_path}/unlink/{_esc(bill_id)}{month_query}">'
                f'<input type="hidden" name="occurrence_date" value="{_esc(due)}">'
                '<button class="secondary">解除交易关联</button></form>'
            )
            detail = f'交易 #{_esc(transaction_id)} {_esc(_value(item, "transaction_description", default=""))}'
        elif occurrence_status == "skipped":
            status = '<span class="status skipped">已跳过</span>'
            action = '<span class="muted">本期已跳过</span>'
            detail = _esc(category)
        else:
            is_due_soon = today <= dt.date.fromisoformat(str(due)) <= today + dt.timedelta(days=7)
            if occurrence_status == "overdue":
                status = '<span class="status overdue">已逾期</span>'
            elif is_due_soon:
                status = '<span class="status pending">即将到期</span>'
            else:
                status = '<span class="status pending">待支付</span>'
            if can_generate:
                action = (
                    f'<form class="generate-form" method="post" action="{base_path}/preview/{_esc(bill_id)}{month_query}">'
                    f'<input type="hidden" name="occurrence_date" value="{_esc(due)}">'
                    f'<label>确认金额（元）<input name="amount" type="number" min="0.01" step="0.01" value="{int(cents) / 100:.2f}" required></label>'
                    f'<label>交易日期<input name="transaction_date" type="date" value="{_esc(due)}" required></label>'
                    f'<label>分类<input name="category" list="ledger-categories" value="{_esc(category)}" required></label>'
                    f'<label>账户<select name="account_id">{_account_options(accounts, _value(bill, "account_id"))}</select></label>'
                    '<button>预览并确认</button></form>'
                )
            else:
                action = '<small>请先确认该账单的上一期。</small>'
            detail = _esc(category)
        monthly_rows.append(
            f'<tr><td>{_esc(due)}</td><td>{_esc(name)}<br><small>{detail}</small></td>'
            f'<td class="money">{"+" if kind == "income" else "−"}{_money(cents)}</td>'
            f'<td>{status}</td><td>{action}</td></tr>'
        )
    if not monthly_rows:
        monthly_rows.append('<tr><td colspan="5" class="empty">本月没有周期账单。</td></tr>')

    upcoming_rows = []
    bills_by_id = {str(_value(bill, "id", "bill_id", default="")): bill for bill in bills}
    for item in upcoming:
        bill_id = _value(item, "bill_id", "id", default="")
        due = _value(item, "due_date", "date", "next_due", default="")
        name = _value(item, "bill_name", "name", default="固定账单")
        cents = _value(item, "amount_cents", "amount", default=0)
        kind = _value(item, "kind", default="expense")
        transaction_id = _value(item, "transaction_id", "linked_transaction_id", default="")
        paid = str(_value(item, "status", default="")) == "paid" or bool(_value(item, "paid", "is_paid", default=bool(transaction_id)))
        bill = bills_by_id.get(str(bill_id), {})
        is_next_due = str(_value(bill, "next_due_date", "next_due", default="")) == str(due)
        if paid:
            action = (
                f'<form class="inline" method="post" action="{base_path}/unlink/{_esc(bill_id)}{month_query}">'
                f'<input type="hidden" name="occurrence_date" value="{_esc(due)}">'
                '<button class="secondary">解除交易关联</button></form>'
            )
            status = '<span class="status paid">已支付</span>'
            linked = f'<small>交易 #{_esc(transaction_id)} {_esc(_value(item, "transaction_description", default=""))}</small>' if transaction_id else ""
        else:
            action = (
                f'<form class="inline generate-form" method="post" action="{base_path}/preview/{_esc(bill_id)}{month_query}">'
                f'<input type="hidden" name="occurrence_date" value="{_esc(due)}">'
                f'<label>生成金额<input name="amount" type="number" min="0.01" step="0.01" value="{int(cents) / 100:.2f}" required></label>'
                f'<label>交易日期<input name="transaction_date" type="date" value="{_esc(due)}" required></label>'
                f'<label>分类<input name="category" list="ledger-categories" value="{_esc(_value(item, "category", default="固定支出"))}" required></label>'
                f'<label>账户<select name="account_id">{_account_options(accounts, _value(bill, "account_id"))}</select></label>'
                '<button>预览并确认</button></form>'
            ) if is_next_due else '<small>请先确认该账单的上一期。</small>'
            status = '<span class="status pending">待支付</span>'
            linked = ""
        upcoming_rows.append(
            "<tr>"
            f"<td>{_esc(due)}</td><td>{_esc(name)} <small>{'预计收入' if kind == 'income' else '预计支出'}</small>{('<br>' + linked) if linked else ''}</td>"
            f"<td class=money>{'+' if kind == 'income' else '−'}{_money(cents)}</td><td>{status}</td><td>{action}</td></tr>"
        )
    if not upcoming_rows:
        upcoming_rows.append('<tr><td colspan="5" class="empty">未来六个月没有固定账单安排。</td></tr>')

    bill_rows = []
    for bill in bills:
        bill_id = _value(bill, "id", "bill_id", default="")
        name = _value(bill, "name", "bill_name", default="")
        cents = _value(bill, "amount_cents", "amount", default=0)
        kind = _value(bill, "kind", default="expense")
        category = _value(bill, "category", default="固定支出" if kind == "expense" else "固定收入")
        cadence = _value(bill, "cadence", "frequency", default="")
        due = _value(bill, "next_due_date", "next_due", "due_date", default="")
        paused = bool(_value(bill, "paused", "is_paused", default=False))
        source_id = _value(bill, "source_transaction_id", default="")
        toggle = "恢复账单" if paused else "暂停账单"
        bill_rows.append(
            "<tr>"
            f"<td>{_esc(name)}<br><small>{_cadence_label(cadence)} · 下次付款 {_esc(due)}"
            f"{' · 来源交易 #' + _esc(source_id) if source_id else ''}</small></td>"
            f"<td class=money>{_money(cents)}</td>"
            f"<td>{'<span class=muted>已暂停</span>' if paused else '正常'}</td>"
            f'<td><details><summary>编辑</summary><form method="post" action="{base_path}/edit/{_esc(bill_id)}{month_query}" class="edit-form">'
            f'<label>名称<input name="name" value="{_esc(name)}" required></label>'
            f'<label>收支<select name="kind">{_kind_options(str(kind))}</select></label>'
            f'<label>分类<input name="category" list="ledger-categories" value="{_esc(category)}" required></label>'
            f'<label>账户<select name="account_id">{_account_options(accounts, _value(bill, "account_id"))}</select></label>'
            f'<label>金额（元）<input name="amount" type="number" min="0.01" step="0.01" value="{int(cents) / 100:.2f}" required></label>'
            f'<label>周期<select name="cadence">{_cadence_options(str(cadence))}</select></label>'
            f'<label>下次付款日<input name="next_due" type="date" value="{_esc(due)}" required></label>'
            '<button>保存修改</button></form>'
            f'<form method="post" action="{base_path}/pause/{_esc(bill_id)}{month_query}"><input type="hidden" name="paused" value="{0 if paused else 1}"><button class="secondary">{toggle}</button></form>'
            f'<form method="post" action="{base_path}/delete/{_esc(bill_id)}{month_query}" onsubmit="return confirm(\'确定删除这笔固定账单吗？\')"><button class="danger">删除</button></form></details></td>'
            "</tr>"
        )
    if not bill_rows:
        bill_rows.append('<tr><td colspan="4" class="empty">还没有固定账单。</td></tr>')

    tx_rows = []
    for tx in transactions:
        tid = _value(tx, "id", "transaction_id", default="")
        tx_rows.append(
            f"<tr><td>{_esc(_value(tx, 'date', 'transaction_date', default=''))}</td>"
            f"<td>{_esc(_value(tx, 'description', 'name', default=''))}</td>"
            f"<td class=money>{_money(_value(tx, 'amount_cents', 'amount', default=0))}</td><td>#{_esc(tid)}</td></tr>"
        )
    if not tx_rows:
        tx_rows.append('<tr><td colspan="4" class="empty">暂无实际交易。</td></tr>')

    total_line = f'<p class="total">{month_label}固定支出合计：{_money(total)}</p>' if total is not None else ""
    notice_html = f'<div class="notice">{_esc(notice)}</div>' if notice else ""
    source_name = _value(source_transaction, "description", "name", "title", default="")
    source_amount = abs(int(_value(source_transaction, "amount_cents", "amount", default=0)))
    create_name = f' value="{_esc(source_name)}"' if source_transaction else ""
    create_amount = f' value="{source_amount / 100:.2f}"' if source_transaction else ""
    page = f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>固定账单 · 口袋账本</title>
<style>
:root{{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;color:#192a3a;background:#f4f6f8}}body{{margin:0}}header{{background:#163b55;color:white;padding:1.5rem max(calc((100% - 1040px)/2),1.25rem)}}header h1{{margin:0 0 .25rem;font-size:1.6rem}}header p{{margin:0;color:#d5e5ee}}main{{max-width:1040px;margin:1.5rem auto;padding:0 1rem 3rem}}section,.metric{{background:#fff;border:1px solid #e1e7eb;border-radius:10px;padding:1rem 1.25rem;margin:1rem 0}}h2{{font-size:1.18rem;margin:.1rem 0 1rem}}.metrics{{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:.8rem}}.metric{{margin:0}}.metric span{{display:block;color:#526574;font-size:.9rem}}.metric strong{{font-size:1.5rem}}.money{{white-space:nowrap;font-variant-numeric:tabular-nums}}table{{border-collapse:collapse;width:100%}}th,td{{padding:.7rem .5rem;text-align:left;border-bottom:1px solid #edf0f2;vertical-align:top}}th{{font-size:.87rem;color:#526574}}small,.muted{{color:#657684}}.empty{{text-align:center;color:#657684;padding:1.4rem}}.status{{font-size:.84rem;font-weight:650;border-radius:20px;padding:.2rem .55rem;white-space:nowrap}}.paid{{color:#17633c;background:#e6f5ec}}.pending{{color:#865615;background:#fff2d8}}.overdue{{color:#9b3131;background:#fde9e5}}.skipped{{color:#526574;background:#edf0f2}}form{{margin:.35rem 0}}.month-picker{{display:flex;align-items:end;gap:.6rem;flex-wrap:wrap}}.month-picker form{{margin:0}}.inline{{display:flex;gap:.4rem;align-items:center;min-width:260px}}.generate-form{{display:grid;grid-template-columns:repeat(2,minmax(100px,1fr));gap:.35rem;min-width:250px}}.generate-form button{{grid-column:1/-1}}input,select,button{{font:inherit;border-radius:6px;border:1px solid #b8c5cd;padding:.48rem .6rem}}button{{background:#17638b;color:white;border-color:#17638b;cursor:pointer;white-space:nowrap}}button:hover{{filter:brightness(.94)}}button.secondary{{background:white;color:#22516b}}button.danger{{background:white;color:#a13232;border-color:#d9aaaa}}.create-grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:.6rem}}label{{display:flex;flex-direction:column;gap:.25rem;font-size:.9rem;color:#405462}}.create-grid button{{align-self:end;height:42px}}details summary{{cursor:pointer;color:#17638b}}.edit-form{{display:grid;gap:.5rem;margin:.75rem 0}}.edit-form button{{justify-self:start}}.notice{{padding:.75rem 1rem;margin:1rem 0;background:#e9f4fa;border-left:4px solid #2182ad;border-radius:4px}}.total{{font-weight:650}}@media(max-width:720px){{table,tbody,tr,td{{display:block}}thead{{display:none}}tr{{border-bottom:1px solid #dfe5e9;padding:.4rem 0}}td{{border:0;padding:.3rem}}td:nth-child(1)::before{{content:"日期/名称：";font-weight:600}}}}
</style></head><body>
<header><h1>固定账单</h1><p>查看周期收入与支出安排，确认后生成实际交易。</p></header>{category_datalist}
<main>{notice_html}
<section class="month-picker"><form method="get" action="{base_path or '/'}"><label>查看月份<input type="month" name="month" value="{month_value}" required></label><button>查看账单</button></form><form method="post" action="{base_path}/backfill/preview{month_query}"><button>预览并补记 {month_label} 漏记账期</button></form></section>
<div class="metrics"><div class="metric"><span>{month_label}预计支出</span><strong>{_money(expected)}</strong></div><div class="metric"><span>{month_label}预计收入</span><strong>{_money(expected_income)}</strong></div><div class="metric"><span>{month_label}预计净收支</span><strong>{_money(expected_net)}</strong></div><div class="metric"><span>{month_label}已入账支出 / 收入</span><strong>{_money(actual)} / {_money(actual_income)}</strong></div></div>{total_line}
<section><h2>{month_label}账单清单</h2><table><thead><tr><th>到期日</th><th>账单与分类</th><th>预计金额</th><th>状态</th><th>操作</th></tr></thead><tbody>{''.join(monthly_rows)}</tbody></table></section>
<section><h2>未来六个月</h2><table><thead><tr><th>账期</th><th>账单</th><th>预计金额</th><th>状态</th><th>操作</th></tr></thead><tbody>{''.join(upcoming_rows)}</tbody></table></section>
<section><h2>{month_label}已生成或关联的实际交易</h2><table><thead><tr><th>交易日</th><th>账单与交易</th><th>实际金额</th><th>状态</th><th>操作</th></tr></thead><tbody>{''.join(actual_rows)}</tbody></table></section>
<section><h2>固定账单管理</h2><table><thead><tr><th>账单与下次付款日</th><th>金额</th><th>状态</th><th>管理</th></tr></thead><tbody>{''.join(bill_rows)}</tbody></table></section>
<section><h2>新增固定账单</h2><p class="muted">先预览首笔交易与首月预计总额，再确认保存计划；创建计划不会自动入账。</p><form method="post" action="{base_path}/create/preview{month_query}" class="create-grid">
<label>账单名称<input id="create-name" name="name" placeholder="例如：每月房租"{create_name} required></label><label>收支<select id="create-kind" name="kind">{_kind_options('expense')}</select></label><label>分类<input id="create-category" name="category" list="ledger-categories" value="固定支出" required></label><label>金额（元）<input id="create-amount" name="amount" type="number" min="0.01" step="0.01" placeholder="2800.00"{create_amount} required></label>
<label>周期<select name="cadence">{_cadence_options('monthly')}</select></label><label>首次日期<input name="next_due" type="date" value="{_default_due()}" required></label>
<label>账户（可选）<select name="account_id">{account_options}</select></label><label>来源交易（可选）<select name="source_transaction_id" id="source-transaction">{_source_options(source_transactions, source_transaction_id if source_transaction else None)}</select></label><button>预览固定账单计划</button></form><script>
document.getElementById('source-transaction').addEventListener('change', function() {{
  const option = this.selectedOptions[0];
  if (!option || !option.value) return;
  document.querySelector('#create-name').value = option.dataset.name || '';
  document.querySelector('#create-amount').value = (Number(option.dataset.cents || 0) / 100).toFixed(2);
  document.querySelector('#create-kind').value = option.dataset.kind || 'expense';
  document.querySelector('#create-category').value = option.dataset.category || (option.dataset.kind === 'income' ? '固定收入' : '固定支出');
}});
document.getElementById('create-kind').addEventListener('change', function() {{
  const category = document.getElementById('create-category');
  if (category.value === '固定支出' || category.value === '固定收入') category.value = this.value === 'income' ? '固定收入' : '固定支出';
}});
</script></section>
<section><h2>添加实际交易</h2><form method="post" action="{base_path}/transaction{month_query}" class="create-grid">
<label>交易说明<input name="description" placeholder="例如：十二月房租" required></label><label>收支<select id="transaction-kind" name="kind">{_kind_options('expense')}</select></label><label>分类<input id="transaction-category" name="category" list="ledger-categories" value="固定支出" required></label><label>金额（元）<input name="amount" type="number" min="0.01" step="0.01" placeholder="2800.00" required></label><label>交易日期<input name="date" type="date" value="{today.isoformat()}" required></label><button>添加实际交易</button></form><script>
document.getElementById('transaction-kind').addEventListener('change', function() {{
  const category = document.getElementById('transaction-category');
  if (category.value === '固定支出' || category.value === '固定收入') category.value = this.value === 'income' ? '固定收入' : '固定支出';
}});
</script>
<table><thead><tr><th>日期</th><th>交易说明</th><th>金额</th><th>编号</th></tr></thead><tbody>{''.join(tx_rows)}</tbody></table></section>
<footer><small>本地数据保存在账本数据库中；此页面仅管理固定账单和你录入的实际交易。</small></footer></main></body></html>'''
    return page


def make_handler(db_path=None, base_path=""):
    class Handler(BaseHTTPRequestHandler):
        server_version = "PocketLedgerBills/1.0"
        bill_path = base_path.rstrip("/")

        def _ledger(self):
            return Ledger(db_path)

        def _redirect(self, message="已保存", month=None):
            from urllib.parse import quote

            if month is None:
                month = parse_qs(urlparse(self.path).query).get("month", [""])[0]
            month_part = f"&month={quote(month)}" if month else ""
            self.send_response(303)
            self.send_header("Location", (self.bill_path or "/") + "?notice=" + quote(message) + month_part)
            self.end_headers()

        def _form(self):
            length = min(int(self.headers.get("Content-Length", "0") or 0), 65536)
            data = self.rfile.read(length).decode("utf-8", errors="replace")
            return {key: values[-1] for key, values in parse_qs(data, keep_blank_values=True).items()}

        def do_GET(self):
            parsed = urlparse(self.path)
            preview_path = self.bill_path + "/backfill/preview"
            if parsed.path not in {(self.bill_path or "/"), preview_path}:
                self.send_error(404)
                return
            query = parse_qs(parsed.query)
            notice = query.get("notice", [""])[0]
            source_values = query.get("from_transaction", [""])
            try:
                source_transaction_id = int(source_values[0]) if source_values[0] else None
            except ValueError:
                source_transaction_id = None
            selected_month = query.get("month", [None])[0]
            try:
                if parsed.path == preview_path and not selected_month:
                    raise ValueError("请选择需要补记的月份")
                _month_start(selected_month)
            except ValueError as exc:
                body = ("<!doctype html><meta charset=utf-8><p>" + _esc(exc) + "</p>").encode("utf-8")
                self.send_response(400)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            try:
                ledger = self._ledger()
                if parsed.path == preview_path:
                    body = _backfill_preview_page(
                        self.bill_path, ledger.preview_backfill(selected_month),
                    ).encode("utf-8")
                else:
                    accounts = AccountLedger(db_path).list_accounts()
                    body = _render(
                        ledger, notice, self.bill_path, source_transaction_id, accounts,
                        selected_month=selected_month,
                    ).encode("utf-8")
            except Exception as exc:
                body = ("<!doctype html><meta charset=utf-8><p>读取账本失败：" + _esc(exc) + "</p>").encode("utf-8")
                self.send_response(500)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            path = urlparse(self.path).path.rstrip("/")
            if self.bill_path:
                if not path.startswith(self.bill_path + "/"):
                    self.send_error(404)
                    return
                path = path[len(self.bill_path):]
            fields = self._form()
            ledger = self._ledger()
            try:
                if path in {"/backfill/preview", "/backfill/confirm"}:
                    query = parse_qs(urlparse(self.path).query, keep_blank_values=True)
                    month = query.get("month", [fields.get("month")])[0]
                    if not month:
                        raise ValueError("请选择需要补记的月份")
                    _month_start(month)
                    if path == "/backfill/preview":
                        body = _backfill_preview_page(
                            self.bill_path, ledger.preview_backfill(month),
                        ).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "text/html; charset=utf-8")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        return
                    result = ledger.backfill_month(month)
                    self._redirect(f"已补记 {len(result['created'])} 笔交易", month=month)
                    return
                elif path == "/create/preview":
                    month = parse_qs(urlparse(self.path).query).get("month", [""])[0]
                    _month_start(month or None)
                    accounts = AccountLedger(db_path).list_accounts()
                    preview_fields, account, source = _validated_create_preview(ledger, fields, accounts)
                    body = _create_preview_page(
                        self.bill_path, month, preview_fields, account, source,
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                elif path == "/create":
                    source = fields.get("source_transaction_id") or None
                    ledger.create_bill(
                        name=fields["name"].strip(), amount_cents=_cents(fields["amount"]),
                        cadence=fields["cadence"], next_due=fields["next_due"],
                        source_transaction_id=int(source) if source else None,
                        kind=fields.get("kind", "expense"), category=fields.get("category") or None,
                        account_id=_optional_account_id(fields.get("account_id")),
                    )
                    message = "固定账单已创建"
                elif path == "/transaction":
                    add = getattr(ledger, "add_transaction", None) or getattr(ledger, "create_transaction", None)
                    if add is None:
                        raise RuntimeError("账本暂不支持录入交易")
                    amount = _cents(fields["amount"])
                    kind = fields.get("kind", "expense")
                    if kind not in {"expense", "income"}:
                        raise ValueError("收支类型不正确")
                    signed_amount = amount if kind == "income" else -amount
                    add(
                        tx_date=fields["date"], description=fields["description"].strip(),
                        amount_cents=signed_amount,
                        category=fields.get("category") or ("固定收入" if kind == "income" else "固定支出"),
                    )
                    message = "实际交易已添加"
                elif path.startswith("/edit/"):
                    bill_id = int(path.split("/")[-1])
                    edit_fields = dict(
                        name=fields["name"].strip(), amount_cents=_cents(fields["amount"]),
                        cadence=fields["cadence"], next_due=fields["next_due"],
                        kind=fields.get("kind") or None, category=fields.get("category") or None,
                    )
                    if "account_id" in fields:
                        edit_fields["account_id"] = _optional_account_id(fields["account_id"])
                    ledger.edit_bill(bill_id, **edit_fields)
                    message = "固定账单已更新"
                elif path.startswith("/pause/"):
                    ledger.set_paused(int(path.split("/")[-1]), fields.get("paused") == "1")
                    message = "账单状态已更新"
                elif path.startswith("/delete/"):
                    ledger.delete_bill(int(path.split("/")[-1]))
                    message = "固定账单已删除"
                elif path.startswith("/preview/"):
                    bill_id = int(path.split("/")[-1])
                    accounts = AccountLedger(db_path).list_accounts()
                    bill, occurrence, transaction_date, amount_cents, category, account_id, account = (
                        _validated_preview(ledger, bill_id, fields, accounts)
                    )
                    month = parse_qs(urlparse(self.path).query).get("month", [""])[0]
                    body = _preview_page(
                        self.bill_path, month, bill, occurrence, transaction_date, amount_cents,
                        category, account_id, account,
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                elif path.startswith("/generate/"):
                    bill_id = int(path.split("/")[-1])
                    accounts = AccountLedger(db_path).list_accounts()
                    bill, occurrence, transaction_date, amount_cents, category, account_id, _ = (
                        _validated_preview(ledger, bill_id, fields, accounts)
                    )
                    ledger.generate_payment(
                        bill_id, occurrence.isoformat(), amount_cents=amount_cents,
                        transaction_date=transaction_date.isoformat(), account_id=account_id,
                        category=category,
                    )
                    message = "实际交易已生成"
                elif path.startswith("/link/"):
                    ledger.link_payment(int(path.split("/")[-1]), int(fields["transaction_id"]), fields.get("occurrence_date") or None)
                    message = "实际交易已关联"
                elif path.startswith("/unlink/"):
                    ledger.unlink_payment(int(path.split("/")[-1]), fields.get("occurrence_date") or fields.get("transaction_id"))
                    message = "实际交易关联已解除"
                else:
                    self.send_error(404)
                    return
                self._redirect(message)
            except (KeyError, TypeError, ValueError) as exc:
                self._redirect(f"操作失败：{exc}")
            except Exception as exc:
                self._redirect(f"操作失败：{exc}")

        def log_message(self, fmt, *args):
            # 保留简洁访问日志，方便本地排查；不输出表单内容。
            super().log_message(fmt, *args)

    return Handler


def serve(db_path=None, host="127.0.0.1", port=8765):
    """启动固定账单网页；默认仅监听本机。"""
    server = ThreadingHTTPServer((host, port), make_handler(db_path))
    try:
        print(f"固定账单网页已启动：http://{host}:{server.server_port}")
        server.serve_forever()
    finally:
        server.server_close()


def main(argv=None):
    parser = SimplifiedChineseArgumentParser(description="启动口袋账本固定账单网页")
    parser.add_argument("--db", default=os.environ.get("POCKET_LEDGER_DB"), help="账本 SQLite 文件路径")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（默认仅本机）")
    parser.add_argument("--port", type=int, default=8765, help="监听端口")
    args = parser.parse_args(argv)
    serve(args.db, args.host, args.port)


if __name__ == "__main__":
    main()
