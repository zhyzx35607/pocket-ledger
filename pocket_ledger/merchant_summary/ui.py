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


def _cents(item: dict[str, object], *keys: str) -> int:
    for key in keys:
        if key in item and item[key] is not None:
            return int(item[key])
    return 0


def _gross_cents(item: dict[str, object]) -> int:
    return _cents(item, "gross_spend_cents", "gross_total_cents", "gross_cents", "total_cents")


def _refund_cents(item: dict[str, object]) -> int:
    return _cents(item, "refund_cents")


def _net_cents(item: dict[str, object]) -> int:
    return _cents(item, "net_spend_cents", "net_cents", "total_cents")


def _page(title: str, content: str) -> str:
    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)} · 商家汇总 · 口袋账本</title>
<style>
:root{{--ink:#192923;--muted:#718078;--paper:#f5f6f1;--line:#e5e9e2;--green:#226c4b;--card:#fff}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--paper);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Noto Sans CJK SC",sans-serif}}
header{{background:#173a2c;color:#fff;padding:18px max(18px,calc((100% - 1040px)/2));display:flex;align-items:center;justify-content:space-between;gap:16px}}header a{{color:#fff}}header h1{{font-size:20px;margin:0}}header p{{margin:3px 0 0;color:#c5d6cc;font-size:13px}}
main{{max-width:1040px;margin:26px auto;padding:0 18px 48px}}a{{color:var(--green)}}.back{{display:inline-block;margin:0 0 14px;text-decoration:none}}section{{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:20px;margin:14px 0}}h2{{font-size:20px;margin:0 0 5px}}h3{{font-size:16px;margin:0 0 14px}}.muted{{color:var(--muted)}}.filters{{display:flex;align-items:end;gap:10px;flex-wrap:wrap;margin-top:16px}}label{{display:grid;gap:4px;color:var(--muted);font-size:12px}}input,button{{font:inherit;border:1px solid var(--line);border-radius:8px;padding:8px 10px;background:#fff;color:var(--ink)}}button{{cursor:pointer;background:var(--green);border-color:var(--green);color:#fff;font-weight:600}}.summary{{display:flex;gap:28px;flex-wrap:wrap;color:var(--muted);margin:14px 0 2px}}.summary b{{display:block;color:var(--ink);font-size:20px;font-variant-numeric:tabular-nums}}.table-wrap{{overflow-x:auto}}table{{width:100%;border-collapse:collapse;font-size:14px}}th{{text-align:left;color:var(--muted);font-weight:500;padding:10px 8px;border-bottom:1px solid var(--line)}}td{{padding:12px 8px;border-bottom:1px solid #edf0eb}}td.amount{{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums;font-weight:600}}.count{{white-space:nowrap}}.empty{{text-align:center;color:var(--muted);padding:24px}}.merchant-name{{font-weight:600;text-decoration:none}}.latest{{white-space:nowrap}}.trend{{display:grid;gap:11px}}.trend-row{{display:grid;grid-template-columns:90px minmax(80px,1fr) 110px;align-items:center;gap:12px;font-size:13px}}.track{{height:10px;background:#edf0eb;border-radius:99px;overflow:hidden}}.fill{{height:100%;min-width:2px;background:#74aa86;border-radius:99px}}.actions{{display:flex;gap:16px;flex-wrap:wrap;margin:0 0 12px}}@media(max-width:580px){{header{{align-items:flex-start}}main{{margin-top:18px;padding:0 12px 32px}}section{{padding:15px}}.trend-row{{grid-template-columns:64px minmax(54px,1fr) 88px;gap:8px;font-size:12px}}}}
</style></head><body><header><div><h1>商家汇总</h1><p>查看原始支出、已到账关联退款、净支出和最近消费</p></div><a href="/">返回账本</a></header><main>{content}</main></body></html>'''


def render_merchant_list(merchants: list[dict[str, object]], start_date: str | None, end_date: str | None) -> str:
    """渲染商家列表和时间范围筛选。"""
    query = _query(start_date, end_date)
    rows = []
    for merchant in merchants:
        name = str(merchant["merchant"])
        detail_path = "/merchants/" + quote(name, safe="")
        if query:
            detail_path += "?" + query
        gross_cents = _gross_cents(merchant)
        refund_cents = _refund_cents(merchant)
        net_cents = _net_cents(merchant)
        rows.append(
            "<tr><td><a class=\"merchant-name\" href=\"{}\">{}</a></td>"
            "<td class=\"count\">{} 笔</td><td class=\"amount\">{}</td>"
            "<td class=\"amount\">{}</td><td class=\"amount\">{}</td>"
            "<td class=\"latest\">{}</td></tr>".format(
                escape(detail_path, quote=True), escape(name), int(merchant["transaction_count"]),
                _money(gross_cents), _money(refund_cents), _money(net_cents), escape(str(merchant["latest_date"])),
            )
        )
    gross_total_cents = sum(_gross_cents(item) for item in merchants)
    refund_total_cents = sum(_refund_cents(item) for item in merchants)
    net_total_cents = sum(_net_cents(item) for item in merchants)
    total_transactions = sum(int(item["transaction_count"]) for item in merchants)
    table_rows = "".join(rows) or '<tr><td class="empty" colspan="6">此时间范围内没有商家支出。</td></tr>'
    reset = '<a href="/merchants">查看全部时间</a>' if start_date or end_date else ""
    content = f'''<a class="back" href="/">← 返回账本</a><section>
<h2>按商家查看消费</h2><div class="muted">当前范围：{_range_label(start_date, end_date)}</div>
<form class="filters" action="/merchants" method="get"><label>开始日期<input name="start_date" type="date" value="{escape(start_date or '', quote=True)}"></label><label>结束日期<input name="end_date" type="date" value="{escape(end_date or '', quote=True)}"></label><button>筛选</button>{reset}</form>
<div class="summary"><div>商家数<b>{len(merchants)}</b></div><div>消费笔数<b>{total_transactions}</b></div><div>原始支出<b>{_money(gross_total_cents)}</b></div><div>已到账关联退款<b>{_money(refund_total_cents)}</b></div><div>净支出<b>{_money(net_total_cents)}</b></div></div></section>
<section><h3>商家明细</h3><div class="table-wrap"><table><thead><tr><th>商家</th><th>消费次数</th><th style="text-align:right">原始支出</th><th style="text-align:right">已到账关联退款</th><th style="text-align:right">净支出</th><th>最近消费</th></tr></thead><tbody>{table_rows}</tbody></table></div></section>'''
    return _page("商家列表", content)


def render_merchant_detail(detail: dict[str, object]) -> str:
    """渲染商家时间范围汇总、月度趋势和可编辑交易入口。"""
    merchant = str(detail["merchant"])
    start_date = detail.get("start_date")
    end_date = detail.get("end_date")
    merchant_path = "/merchants/" + quote(merchant, safe="")
    query = _query(start_date, end_date)
    latest_date = str(detail.get("latest_date") or "")
    bill_params = {"q": merchant}
    if latest_date:
        bill_params["month"] = latest_date[:7]
    bill_url = "/?" + urlencode(bill_params) + "#transactions"
    transactions = detail["transactions"]
    refunds = detail.get("refunds", [])
    entries = [("expense", item) for item in transactions]
    entries.extend(("refund", item) for item in refunds)
    entries.sort(key=lambda entry: (str(entry[1]["date"]), int(entry[1]["id"])), reverse=True)
    rows = []
    for entry_type, item in entries:
        transaction_id = int(item["id"])
        if entry_type == "expense":
            gross_cents = abs(int(item["amount_cents"]))
            refund_cents = _refund_cents(item)
            net_cents = _net_cents(item) if "net_spend_cents" in item or "net_cents" in item else gross_cents - refund_cents
            related = escape(str(item["description"]))
            rows.append(
                "<tr><td>{}</td><td>消费</td><td>{}</td><td>{}</td>"
                "<td class=\"amount\">{}</td><td class=\"amount\">{}</td><td class=\"amount\">{}</td>"
                "<td><a href=\"/transactions/{}\">详情与修改</a></td></tr>".format(
                    escape(str(item["date"])), related, escape(str(item["category"])),
                    _money(gross_cents), _money(refund_cents), _money(net_cents), transaction_id,
                )
            )
        else:
            refund_cents = abs(int(item["amount_cents"]))
            expense_label = "关联消费 #{} · {} · {}".format(
                int(item["expense_id"]), escape(str(item["expense_date"])), escape(str(item.get("merchant") or merchant)),
            )
            description = '{}<div class="muted">{}</div>'.format(escape(str(item["description"])), expense_label)
            rows.append(
                "<tr><td>{}</td><td>已到账退款</td><td>{}</td><td>{}</td>"
                "<td class=\"amount\">—</td><td class=\"amount\">{}</td><td class=\"amount\">减少 {}</td>"
                "<td><a href=\"/transactions/{}\">详情与修改</a></td></tr>".format(
                    escape(str(item["date"])), description, escape(str(item["category"])),
                    _money(refund_cents), _money(refund_cents), transaction_id,
                )
            )
    transaction_rows = "".join(rows) or '<tr><td class="empty" colspan="8">此时间范围内没有交易。</td></tr>'

    trend = detail["trend"]
    max_spend = max((_net_cents(item) for item in trend), default=0)
    trend_rows = "".join(
        '<div class="trend-row"><span>{}月</span><div class="track"><div class="fill" style="width:{}%"></div></div>'
        '<div><b>净支出 {}</b><div class="muted">原始 {} · 已到账退款 {}</div></div></div>'.format(
            escape(str(item["month"])),
            round(_net_cents(item) / max_spend * 100, 1) if max_spend else 0,
            _money(_net_cents(item)), _money(_gross_cents(item)), _money(_refund_cents(item)),
        )
        for item in trend
    ) or '<p class="muted">此时间范围内暂无消费趋势。</p>'
    latest_label = escape(latest_date) if latest_date else "—"
    gross_cents = _gross_cents(detail)
    refund_cents = _refund_cents(detail)
    net_cents = _net_cents(detail)
    content = f'''<a class="back" href="/merchants{('?' + query) if query else ''}">← 返回商家列表</a><section>
<h2>{escape(merchant)}</h2><div class="muted">统计范围：{_range_label(start_date, end_date)}</div>
<div class="summary"><div>消费次数<b>{int(detail['transaction_count'])} 笔</b></div><div>原始支出<b>{_money(gross_cents)}</b></div><div>已到账关联退款<b>{_money(refund_cents)}</b></div><div>净支出<b>{_money(net_cents)}</b></div><div>最近消费<b>{latest_label}</b></div></div>
<form class="filters" action="{escape(merchant_path, quote=True)}" method="get"><label>开始日期<input name="start_date" type="date" value="{escape(str(start_date or ''), quote=True)}"></label><label>结束日期<input name="end_date" type="date" value="{escape(str(end_date or ''), quote=True)}"></label><button>筛选</button><a href="{escape('/merchants/' + quote(merchant, safe=''), quote=True)}">全部时间</a></form>
<p class="actions"><a href="{escape(bill_url, quote=True)}">在账单中筛选此商家</a></p></section>
<section><h3>月度净支出趋势</h3><p class="muted">按原消费月份统计；已到账关联退款抵扣原消费所属月份。退款行仍显示实际到账日期。</p><div class="trend">{trend_rows}</div></section>
<section><h3>消费与到账退款明细</h3><p class="muted">日期筛选按原消费日期；关联退款按实际到账日期展示。每笔消费显示原始支出、已到账关联退款与净支出。</p><div class="table-wrap"><table><thead><tr><th>日期</th><th>类型</th><th>摘要 / 关联消费</th><th>分类</th><th style="text-align:right">原始支出</th><th style="text-align:right">已到账退款</th><th style="text-align:right">净支出 / 减少额</th><th></th></tr></thead><tbody>{transaction_rows}</tbody></table></div></section>'''
    return _page(merchant, content)
