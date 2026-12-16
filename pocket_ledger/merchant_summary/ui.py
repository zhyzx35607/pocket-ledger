"""商家汇总网页。"""

from __future__ import annotations

from html import escape
from urllib.parse import quote, urlencode


def _query(start_date: str | None, end_date: str | None) -> str:
    values = {}
    if start_date:
        values["start_date"] = start_date
    if end_date:
        values["end_date"] = end_date
    return urlencode(values)


def _range_label(start_date: str | None, end_date: str | None) -> str:
    if start_date and end_date:
        return f"{escape(start_date)} 至 {escape(end_date)}"
    if start_date:
        return f"{escape(start_date)} 起"
    if end_date:
        return f"截至 {escape(end_date)}"
    return "全部时间"


def _money(cents: int) -> str:
    return f"¥{cents / 100:,.2f}"


def _page(
    title: str,
    content: str,
    heading: str = "商家汇总",
    description: str = "查看商家累计支出、消费次数和最近交易",
) -> str:
    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)} · {escape(heading)} · 口袋账本</title>
<style>
:root{{--ink:#192923;--muted:#718078;--paper:#f5f6f1;--line:#e5e9e2;--green:#226c4b;--card:#fff}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--paper);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Noto Sans CJK SC",sans-serif}}
header{{background:#173a2c;color:#fff;padding:18px max(18px,calc((100% - 1040px)/2));display:flex;align-items:center;justify-content:space-between;gap:16px}}header a{{color:#fff}}header h1{{font-size:20px;margin:0}}header p{{margin:3px 0 0;color:#c5d6cc;font-size:13px}}
main{{max-width:1040px;margin:26px auto;padding:0 18px 48px}}a{{color:var(--green)}}.back{{display:inline-block;margin:0 0 14px;text-decoration:none}}section{{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:20px;margin:14px 0}}h2{{font-size:20px;margin:0 0 5px}}h3{{font-size:16px;margin:0 0 14px}}.muted{{color:var(--muted)}}.filters{{display:flex;align-items:end;gap:10px;flex-wrap:wrap;margin-top:16px}}label{{display:grid;gap:4px;color:var(--muted);font-size:12px}}input,button{{font:inherit;border:1px solid var(--line);border-radius:8px;padding:8px 10px;background:#fff;color:var(--ink)}}button{{cursor:pointer;background:var(--green);border-color:var(--green);color:#fff;font-weight:600}}.summary{{display:flex;gap:28px;flex-wrap:wrap;color:var(--muted);margin:14px 0 2px}}.summary b{{display:block;color:var(--ink);font-size:20px;font-variant-numeric:tabular-nums}}.table-wrap{{overflow-x:auto}}table{{width:100%;border-collapse:collapse;font-size:14px}}th{{text-align:left;color:var(--muted);font-weight:500;padding:10px 8px;border-bottom:1px solid var(--line)}}td{{padding:12px 8px;border-bottom:1px solid #edf0eb}}td.amount{{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums;font-weight:600}}.count{{white-space:nowrap}}.empty{{text-align:center;color:var(--muted);padding:24px}}.merchant-name{{font-weight:600;text-decoration:none}}.latest{{white-space:nowrap}}.trend{{display:grid;gap:11px}}.trend-row{{display:grid;grid-template-columns:90px minmax(80px,1fr) 110px;align-items:center;gap:12px;font-size:13px}}.track{{height:10px;background:#edf0eb;border-radius:99px;overflow:hidden}}.fill{{height:100%;min-width:2px;background:#74aa86;border-radius:99px}}.actions{{display:flex;gap:16px;flex-wrap:wrap;margin:0 0 12px}}@media(max-width:580px){{header{{align-items:flex-start}}main{{margin-top:18px;padding:0 12px 32px}}section{{padding:15px}}.trend-row{{grid-template-columns:64px minmax(54px,1fr) 88px;gap:8px;font-size:12px}}}}
</style></head><body><header><div><h1>{escape(heading)}</h1><p>{escape(description)}</p></div><a href="/">返回账本</a></header><main>{content}</main></body></html>'''


def render_merchant_list(merchants: list[dict[str, object]], start_date: str | None, end_date: str | None) -> str:
    """渲染商家列表和时间范围筛选。"""
    query = _query(start_date, end_date)
    rows = []
    for merchant in merchants:
        name = str(merchant["merchant"])
        detail_path = "/merchants/" + quote(name, safe="")
        if query:
            detail_path += "?" + query
        rows.append(
            "<tr><td><a class=\"merchant-name\" href=\"{}\">{}</a></td>"
            "<td class=\"count\">{} 笔</td><td class=\"amount\">{}</td>"
            "<td class=\"latest\">{}</td></tr>".format(
                escape(detail_path, quote=True), escape(name), int(merchant["transaction_count"]),
                _money(int(merchant["total_cents"])), escape(str(merchant["latest_date"])),
            )
        )
    total_cents = sum(int(item["total_cents"]) for item in merchants)
    total_transactions = sum(int(item["transaction_count"]) for item in merchants)
    table_rows = "".join(rows) or '<tr><td class="empty" colspan="4">此时间范围内没有商家支出。</td></tr>'
    reset = '<a href="/merchants">查看全部时间</a>' if start_date or end_date else ""
    content = f'''<a class="back" href="/">← 返回账本</a><section>
<h2>按商家查看消费</h2><div class="muted">当前范围：{_range_label(start_date, end_date)}</div>
<form class="filters" action="/merchants" method="get"><label>开始日期<input name="start_date" type="date" value="{escape(start_date or '', quote=True)}"></label><label>结束日期<input name="end_date" type="date" value="{escape(end_date or '', quote=True)}"></label><button>筛选</button>{reset}</form>
<div class="summary"><div>商家数<b>{len(merchants)}</b></div><div>消费笔数<b>{total_transactions}</b></div><div>累计支出<b>{_money(total_cents)}</b></div></div></section>
<section><h3>商家明细</h3><div class="table-wrap"><table><thead><tr><th>商家</th><th>交易次数</th><th style="text-align:right">累计支出</th><th>最近消费</th></tr></thead><tbody>{table_rows}</tbody></table></div></section>'''
    return _page("商家列表", content)


def render_merchant_detail(detail: dict[str, object]) -> str:
    """渲染商家时间范围汇总、月度趋势和可编辑交易入口。"""
    merchant = str(detail["merchant"])
    start_date = detail.get("start_date")
    end_date = detail.get("end_date")
    merchant_path = "/merchants/" + quote(merchant, safe="")
    query = _query(start_date, end_date)
    if query:
        merchant_path += "?" + query
    latest_date = str(detail.get("latest_date") or "")
    bill_params = {"q": merchant}
    if latest_date:
        bill_params["month"] = latest_date[:7]
    bill_url = "/?" + urlencode(bill_params) + "#transactions"
    transactions = detail["transactions"]
    rows = []
    for transaction in transactions:
        transaction_id = int(transaction["id"])
        amount = -int(transaction["amount_cents"])
        rows.append(
            "<tr><td>{}</td><td>{}</td><td>{}</td><td class=\"amount\">{}</td>"
            "<td><a href=\"/transactions/{}\">详情与修改</a></td></tr>".format(
                escape(str(transaction["date"])), escape(str(transaction["description"])),
                escape(str(transaction["category"])), _money(amount), transaction_id,
            )
        )
    transaction_rows = "".join(rows) or '<tr><td class="empty" colspan="5">此时间范围内没有交易。</td></tr>'

    trend = detail["trend"]
    max_spend = max((int(item["total_spend_cents"]) for item in trend), default=0)
    trend_rows = "".join(
        '<div class="trend-row"><span>{}月</span><div class="track"><div class="fill" style="width:{}%"></div></div><b>{}</b></div>'.format(
            escape(str(item["month"])),
            round(int(item["total_spend_cents"]) / max_spend * 100, 1) if max_spend else 0,
            _money(int(item["total_spend_cents"])),
        )
        for item in trend
    ) or '<p class="muted">此时间范围内暂无消费趋势。</p>'
    latest_label = escape(latest_date) if latest_date else "—"
    content = f'''<a class="back" href="/merchants{('?' + query) if query else ''}">← 返回商家列表</a><section>
<h2>{escape(merchant)}</h2><div class="muted">统计范围：{_range_label(start_date, end_date)}</div>
<div class="summary"><div>消费次数<b>{int(detail['transaction_count'])} 笔</b></div><div>累计支出<b>{_money(int(detail['total_cents']))}</b></div><div>最近消费<b>{latest_label}</b></div></div>
<form class="filters" action="{escape(merchant_path, quote=True)}" method="get"><label>开始日期<input name="start_date" type="date" value="{escape(str(start_date or ''), quote=True)}"></label><label>结束日期<input name="end_date" type="date" value="{escape(str(end_date or ''), quote=True)}"></label><button>筛选</button><a href="{escape('/merchants/' + quote(merchant, safe=''), quote=True)}">全部时间</a></form>
<p class="actions"><a href="{escape(bill_url, quote=True)}">在账单中筛选此商家</a></p></section>
<section><h3>月度支出趋势</h3><div class="trend">{trend_rows}</div></section>
<section><h3>交易明细</h3><div class="table-wrap"><table><thead><tr><th>日期</th><th>商家</th><th>分类</th><th style="text-align:right">金额</th><th></th></tr></thead><tbody>{transaction_rows}</tbody></table></div></section>'''
    return _page(merchant, content)


def render_payee_list(summary: dict[str, object]) -> str:
    """渲染指定月份的收款方支出、到账退款与净支出。"""
    month = str(summary["month"])
    payees = summary["payees"]
    rows = []
    for payee in payees:
        name = str(payee["payee"])
        detail_path = "/payee-net-spending/detail?" + urlencode({"month": month, "payee": name})
        rows.append(
            '<tr><td><a class="merchant-name payee-name" href="{}">{}</a></td>'
            '<td class="amount">{}</td><td class="amount">{}</td>'
            '<td class="amount">{}</td><td class="count">{} 笔</td>'
            '<td class="count">{} 笔</td></tr>'.format(
                escape(detail_path, quote=True), escape(name),
                _money(int(payee["expense_cents"])), _money(int(payee["refund_cents"])),
                _money(int(payee["net_cents"])), int(payee["expense_count"]),
                int(payee["refund_count"]),
            )
        )
    expense_cents = sum(int(item["expense_cents"]) for item in payees)
    refund_cents = sum(int(item["refund_cents"]) for item in payees)
    table_rows = "".join(rows) or '<tr><td class="empty" colspan="6">本月没有支出或已关联的到账退款。</td></tr>'
    content = f'''<a class="back" href="/">← 返回账本</a><section>
<h2>{escape(month)} 收款方净支出</h2>
<form class="filters" action="/payee-net-spending" method="get"><label>月份<input name="month" type="month" value="{escape(month, quote=True)}" required></label><button>查看</button></form>
<div class="summary" id="payee-summary"><div>收款方数<b>{len(payees)}</b></div><div>当月支出<b data-field="expense_cents">{_money(expense_cents)}</b></div><div>当月退款<b data-field="refund_cents">{_money(refund_cents)}</b></div><div>净支出<b data-field="net_cents">{_money(expense_cents - refund_cents)}</b></div></div></section>
<section><h3>收款方明细</h3><div class="table-wrap"><table id="payee-table"><thead><tr><th>收款方</th><th style="text-align:right">当月支出</th><th style="text-align:right">当月退款</th><th style="text-align:right">净支出</th><th>支出笔数</th><th>退款笔数</th></tr></thead><tbody>{table_rows}</tbody></table></div></section>'''
    return _page(
        "收款方列表", content, "月度收款方净支出",
        "支出按支出日期统计，退款按到账日期统计，并归入原支出的收款方。",
    )


def render_payee_detail(detail: dict[str, object]) -> str:
    """渲染收款方月度支出、关联退款和原始交易入口。"""
    payee = str(detail["payee"])
    month = str(detail["month"])
    query = urlencode({"month": month})
    expense_rows = []
    for transaction in detail["expenses"]:
        transaction_id = int(transaction["id"])
        expense_rows.append(
            '<tr><td>{}</td><td>{}</td><td>{}</td><td class="amount">{}</td>'
            '<td><a href="/transactions/{}">查看支出</a></td></tr>'.format(
                escape(str(transaction["date"])), escape(str(transaction["description"])),
                escape(str(transaction["category"])), _money(-int(transaction["amount_cents"])),
                transaction_id,
            )
        )
    refund_rows = []
    for transaction in detail["refunds"]:
        transaction_id = int(transaction["id"])
        expense_id = int(transaction["linked_expense_id"])
        refund_rows.append(
            '<tr><td>{}</td><td>{}</td><td>{}</td><td class="amount">{}</td>'
            '<td><a href="/transactions/{}">查看退款</a> · '
            '<a href="/transactions/{}">原支出 #{}</a></td></tr>'.format(
                escape(str(transaction["date"])), escape(str(transaction["description"])),
                escape(str(transaction["category"])), _money(int(transaction["amount_cents"])),
                transaction_id, expense_id, expense_id,
            )
        )
    expenses = "".join(expense_rows) or '<tr><td class="empty" colspan="5">本月没有此收款方的支出。</td></tr>'
    refunds = "".join(refund_rows) or '<tr><td class="empty" colspan="5">本月没有此收款方已关联的到账退款。</td></tr>'
    content = f'''<a class="back" href="/payee-net-spending?{escape(query, quote=True)}">← 返回收款方列表</a><section>
<h2>{escape(payee)}</h2><p class="muted">统计月份 {escape(month)}</p>
<form class="filters" action="/payee-net-spending/detail" method="get"><input type="hidden" name="payee" value="{escape(payee, quote=True)}"><label>月份<input name="month" type="month" value="{escape(month, quote=True)}" required></label><button>查看</button></form>
<div class="summary" id="payee-summary"><div>当月支出<b data-field="expense_cents">{_money(int(detail['expense_cents']))}</b></div><div>当月退款<b data-field="refund_cents">{_money(int(detail['refund_cents']))}</b></div><div>净支出<b data-field="net_cents">{_money(int(detail['net_cents']))}</b></div><div>支出笔数<b>{int(detail['expense_count'])} 笔</b></div><div>退款笔数<b>{int(detail['refund_count'])} 笔</b></div></div></section>
<section><h3>当月支出明细</h3><div class="table-wrap"><table id="payee-expenses"><thead><tr><th>日期</th><th>摘要</th><th>分类</th><th style="text-align:right">支出金额</th><th></th></tr></thead><tbody>{expenses}</tbody></table></div></section>
<section><h3>当月到账退款</h3><div class="table-wrap"><table id="payee-refunds"><thead><tr><th>到账日期</th><th>退款摘要</th><th>分类</th><th style="text-align:right">退款金额</th><th>关联交易</th></tr></thead><tbody>{refunds}</tbody></table></div></section>'''
    return _page(
        payee, content, "月度收款方净支出",
        "支出按支出日期统计，退款按到账日期统计，并归入原支出的收款方。",
    )
