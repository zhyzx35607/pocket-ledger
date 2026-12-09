"""交易拆分页面的 HTML 渲染。"""

from html import escape


def render_home(transactions, month, monthly_total, category_totals, budgets):
    """渲染交易列表、分类汇总和预算概览。"""
    categories = "".join(
        f"<tr><td>{escape(category)}</td><td>¥{amount / 100:.2f}</td></tr>"
        for category, amount in sorted(category_totals.items())
    ) or '<tr><td colspan="2">本月暂无支出</td></tr>'
    budget_rows = "".join(
        "<tr><td>{}</td><td>¥{:.2f}</td><td>¥{:.2f}</td><td>¥{:.2f}</td></tr>".format(
            escape(item["category"]), item["budget_cents"] / 100,
            item["spent_cents"] / 100, item["remaining_cents"] / 100,
        ) for item in budgets
    ) or '<tr><td colspan="4">还没有预算，填写下方表单即可设置</td></tr>'
    transaction_rows = "".join(
        "<tr><td>{}</td><td><a href=\"/transactions/{}\">{}</a></td><td>{}</td><td>¥{:.2f}</td><td>{}</td></tr>".format(
            escape(tx["date"]), tx["id"], escape(tx["merchant"]),
            escape(tx["category"]), tx["amount_cents"] / 100,
            "已拆分" if tx.get("has_splits") else "未拆分",
        ) for tx in transactions
    ) or '<tr><td colspan="5">还没有交易，请导入 CSV 账单</td></tr>'
    return _page("月度账本", f"""
      <header><h1>口袋账本</h1><p>本地保存的交易、分类和预算</p></header>
      <section class="card"><form method="get" action="/" class="inline"><label>月份 <input name="month" type="month" value="{escape(month)}"></label><button>查看</button></form>
      <p class="total">本月支出 <strong>¥{monthly_total / 100:.2f}</strong></p>
      <a class="button secondary" href="/export-splits.csv?month={escape(month)}">导出本月拆分 CSV</a></section>
      <div class="columns"><section class="card"><h2>分类支出</h2><table><thead><tr><th>分类</th><th>金额</th></tr></thead><tbody>{categories}</tbody></table></section>
      <section class="card"><h2>预算进度</h2><table><thead><tr><th>分类</th><th>预算</th><th>已支出</th><th>剩余</th></tr></thead><tbody>{budget_rows}</tbody></table>
      <form id="budget-form" class="inline"><input name="month" type="hidden" value="{escape(month)}"><label>分类 <input name="category" required placeholder="例如 食品"></label><label>预算（元） <input name="amount" required inputmode="decimal" placeholder="500.00"></label><button>设置预算</button></form></section></div>
      <section class="card"><h2>导入账单</h2><p>支持包含日期、商户、金额、分类列的 CSV 文件。</p><form id="import-form"><input type="file" name="file" accept=".csv,text/csv" required><button>导入 CSV</button><span id="import-message" class="message"></span></form></section>
      <section class="card"><h2>交易明细</h2><table><thead><tr><th>日期</th><th>商户</th><th>原分类</th><th>金额</th><th>拆分</th></tr></thead><tbody>{transaction_rows}</tbody></table></section>
      <script>
      document.getElementById('budget-form').addEventListener('submit', async e => {{ e.preventDefault(); const f=new FormData(e.target); try {{ const r=await fetch('/api/budget',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{month:f.get('month'),category:f.get('category'),amount:f.get('amount')}})}}); const d=await r.json(); if(!r.ok) throw new Error(d.error); location.reload(); }} catch(err) {{ alert(err.message); }} }});
      document.getElementById('import-form').addEventListener('submit', async e => {{ e.preventDefault(); const file=e.target.file.files[0], msg=document.getElementById('import-message'); try {{ const r=await fetch('/api/import',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{filename:file.name,csv:await file.text()}})}}); const d=await r.json(); if(!r.ok) throw new Error(d.error); msg.textContent=`已导入 ${{d.count}} 笔交易`; setTimeout(()=>location.reload(),500); }} catch(err) {{ msg.textContent=err.message; }} }});
      </script>
    """)


def render_detail(transaction, splits):
    """渲染一笔交易及其可编辑的拆分明细。"""
    rows = "".join(
        '<div class="split-row"><label>分类 <input class="split-category" value="{}" required></label>'
        '<label>金额（元） <input class="split-amount" type="number" min="0.01" step="0.01" value="{:.2f}" required></label>'
        '<label>备注 <input class="split-note" value="{}"></label><button type="button" class="remove secondary">移除</button></div>'.format(
            escape(item["category"], quote=True), item["amount_cents"] / 100,
            escape(item.get("note", ""), quote=True),
        ) for item in splits
    )
    if not rows:
        rows = '<div class="split-row"><label>分类 <input class="split-category" required></label><label>金额（元） <input class="split-amount" type="number" min="0.01" step="0.01" required></label><label>备注 <input class="split-note"></label><button type="button" class="remove secondary">移除</button></div>'
    source = transaction.get("source") or "未记录"
    amount = transaction["amount_cents"]
    return _page("交易拆分", f"""
      <p><a href="/">← 返回交易列表</a></p><header><h1>拆分交易</h1><p>把一笔购物支出分配到多个分类，原始交易金额仍只计入月度总支出一次。</p></header>
      <section class="card"><h2>原始交易</h2><dl class="details"><dt>商户</dt><dd>{escape(transaction['merchant'])}</dd><dt>日期</dt><dd>{escape(transaction['date'])}</dd><dt>原始分类</dt><dd>{escape(transaction['category'])}</dd><dt>原始金额</dt><dd id="original-amount" data-cents="{amount}">¥{amount / 100:.2f}</dd><dt>导入来源</dt><dd>{escape(source)}</dd></dl></section>
      <section class="card"><h2>分类明细</h2><p>剩余待分配：<strong id="remaining" data-cents="{amount}">¥{amount / 100:.2f}</strong></p>
      <form id="split-form"><div id="split-rows">{rows}</div><button type="button" id="add-row" class="secondary">添加分类</button> <button type="submit">保存拆分</button> <button type="button" id="undo" class="danger">撤销拆分</button> <span id="message" class="message" aria-live="polite"></span></form></section>
      <script>
      const txId={transaction['id']}; const original=Number(document.getElementById('original-amount').dataset.cents); const rows=document.getElementById('split-rows');
      const cents=input=>{{const s=input.value.trim(),m=s.match(/^([0-9]+)(?:[.]([0-9]{{1,2}}))?$/);if(!m)throw new Error('金额请填写最多两位小数');return Number(m[1])*100+Number((m[2]||'').padEnd(2,'0'));}};
      function refresh(){{let total=0,valid=true;document.querySelectorAll('.split-amount').forEach(x=>{{try{{total+=cents(x)}}catch{{valid=false}}}});const left=original-total,el=document.getElementById('remaining');el.textContent='¥'+(left/100).toFixed(2);el.style.color=left<0?'#b42318':(valid?'#14532d':'#667085');}}
      rows.addEventListener('input',refresh); rows.addEventListener('click',e=>{{if(e.target.classList.contains('remove')){{e.target.closest('.split-row').remove();refresh();}}}});
      document.getElementById('add-row').addEventListener('click',()=>{{const d=document.createElement('div');d.className='split-row';d.innerHTML='<label>分类 <input class="split-category" required></label><label>金额（元） <input class="split-amount" type="number" min="0.01" step="0.01" required></label><label>备注 <input class="split-note"></label><button type="button" class="remove secondary">移除</button>';rows.appendChild(d);}});
      document.getElementById('split-form').addEventListener('submit',async e=>{{e.preventDefault();const msg=document.getElementById('message');try{{const splits=Array.from(document.querySelectorAll('.split-row')).map(r=>({{category:r.querySelector('.split-category').value.trim(),amount_cents:cents(r.querySelector('.split-amount')),note:r.querySelector('.split-note').value}}));if(splits.length<2)throw new Error('至少填写两个分类');if(splits.some(x=>!x.category))throw new Error('请填写每项分类');const total=splits.reduce((s,x)=>s+x.amount_cents,0);if(total!==original)throw new Error('明细合计必须等于原始金额');const resp=await fetch(`/api/transactions/${{txId}}/splits`,{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{splits}})}});const data=await resp.json();if(!resp.ok)throw new Error(data.error);msg.textContent='拆分已保存，分类汇总和预算已更新';msg.className='message success';}}catch(err){{msg.textContent=err.message;msg.className='message error';}}}});
      document.getElementById('undo').addEventListener('click',async()=>{{if(!confirm('撤销拆分并恢复原始分类统计？'))return;const resp=await fetch(`/api/transactions/${{txId}}/splits`,{{method:'DELETE'}});const data=await resp.json();if(!resp.ok){{alert(data.error);return}}location.reload();}});
      refresh();
      </script>
    """)


def _page(title, body):
    return """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{}</title><style>
      :root{{font-family:system-ui,-apple-system,"Noto Sans CJK SC",sans-serif;color:#172033;background:#f3f5f8}}body{{max-width:1080px;margin:0 auto;padding:24px}}header{{margin:10px 0 22px}}h1{{margin-bottom:4px}}p{{color:#475467}}.card{{background:#fff;border:1px solid #e3e8ef;border-radius:12px;padding:20px;margin:16px 0;box-shadow:0 2px 6px #1018280a}}.columns{{display:grid;grid-template-columns:1fr 1.5fr;gap:16px}}table{{width:100%;border-collapse:collapse}}th,td{{text-align:left;padding:9px;border-bottom:1px solid #eaecf0}}th{{color:#667085}}.total strong{{font-size:1.8rem;color:#175cd3;margin-left:12px}}button,.button{{display:inline-block;border:0;border-radius:7px;background:#175cd3;color:white;padding:9px 14px;text-decoration:none;cursor:pointer;font:inherit}}button.secondary,.button.secondary{{background:#eaecf0;color:#344054}}button.danger{{background:#b42318}}input{{padding:8px;border:1px solid #cfd5df;border-radius:6px;font:inherit;max-width:100%}}label{{display:inline-flex;flex-direction:column;gap:5px;color:#475467}}.inline{{display:flex;align-items:end;gap:10px;flex-wrap:wrap}}.details{{display:grid;grid-template-columns:140px 1fr;gap:9px}}.details dt{{color:#667085}}.details dd{{margin:0;font-weight:600}}.split-row{{display:grid;grid-template-columns:1fr 1fr 2fr auto;gap:10px;align-items:end;margin:12px 0;padding:12px;background:#f8fafc;border-radius:8px}}.message{{margin-left:8px}}.success{{color:#067647}}.error{{color:#b42318}}a{{color:#175cd3}}@media(max-width:720px){{body{{padding:12px}}.columns{{grid-template-columns:1fr}}.split-row{{grid-template-columns:1fr 1fr}}}}
      </style></head><body>{}</body></html>""".format(title, body)


def render_transaction_detail(transaction, splits, refund_detail=None):
    """渲染现有账本中的交易详情；仅支出提供可编辑拆分。"""
    merchant = transaction.get("description") or transaction.get("merchant") or "未命名交易"
    tx_date = transaction.get("date", "")
    source = transaction.get("source_name") or transaction.get("source") or "未记录"
    category = transaction.get("category", "未分类")
    raw_amount = int(transaction.get("signed_amount_cents", transaction.get("amount_cents", 0)))
    amount = abs(int(transaction.get("amount_cents", raw_amount)))
    tx_id = int(transaction["id"])
    if raw_amount >= 0:
        detail = (refund_detail or {}).get("transaction", {})
        kind = detail.get("kind", "income")
        kind_label = {"income": "收入", "refund": "退款"}.get(kind, "交易")
        linked_expense = (refund_detail or {}).get("linked_expense")
        if kind == "refund" and linked_expense:
            relationship = (
                '<p>关联原支出：<a href="/transactions/{}">{} · {} · ¥{:.2f}</a></p>'
            ).format(
                int(linked_expense["id"]), escape(str(linked_expense["date"])),
                escape(str(linked_expense["description"])),
                abs(int(linked_expense["amount_cents"])) / 100,
            )
        elif kind == "refund":
            relationship = "<p>尚未关联原支出。</p>"
        else:
            relationship = ""
        return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{kind_label}详情 · 口袋账本</title>
<style>body{{margin:0;background:#f5f6f1;color:#192923;font:15px/1.5 system-ui,-apple-system,"Noto Sans CJK SC",sans-serif}}main{{max-width:760px;margin:30px auto;padding:0 18px}}section{{background:#fff;border:1px solid #e5e9e2;border-radius:12px;padding:20px;margin:16px 0}}dl{{display:grid;grid-template-columns:90px 1fr;gap:8px}}dt{{color:#718078}}dd{{margin:0}}a{{color:#226c4b}}@media(max-width:680px){{main{{margin-top:18px}}section{{padding:16px}}}}</style></head>
<body><main><p><a href="/spending-calendar">← 返回收支日历</a> · <a href="/">返回账本</a></p>
<section><h1>{kind_label}详情</h1><dl><dt>摘要</dt><dd>{escape(str(merchant))}</dd><dt>日期</dt><dd>{escape(str(tx_date))}</dd><dt>分类</dt><dd>{escape(str(category))}</dd><dt>金额</dt><dd>¥{amount / 100:.2f}</dd><dt>导入来源</dt><dd>{escape(str(source))}</dd></dl></section>
{f'<section><h2>退款关联</h2>{relationship}</section>' if kind == "refund" else ''}
</main></body></html>'''
    bill_link = (
        f'<p><a class="button secondary" href="/bills?from_transaction={tx_id}">从此交易创建固定账单</a></p>'
        if raw_amount < 0 else ""
    )
    refund_detail = refund_detail or {}
    linked_refunds = refund_detail.get("linked_refunds", [])
    refund_notice = ""
    if linked_refunds:
        refund_amount = int(refund_detail.get("linked_refund_cents", 0))
        refund_notice = (
            f'<p class="refund-notice">已关联 {len(linked_refunds)} 笔退款，共 '
            f'¥{refund_amount / 100:.2f}。退款按拆分金额比例抵扣原消费月份的分类支出，'
            '并仅在退款到账月份计入现金流一次；无需再次拆分或重复计入退款。</p>'
        )
    rows = "".join(
        '<div class="split-row"><label>分类<input class="split-category" value="{}" required></label>'
        '<label>金额（元）<input class="split-amount" type="number" min="0.01" step="0.01" value="{:.2f}" required></label>'
        '<label>备注<input class="split-note" value="{}"></label><button type="button" class="remove">移除</button></div>'.format(
            escape(item["category"], quote=True), int(item["amount_cents"]) / 100,
            escape(item.get("note", ""), quote=True),
        ) for item in splits
    )
    if not rows:
        rows = '<div class="split-row"><label>分类<input class="split-category" required></label><label>金额（元）<input class="split-amount" type="number" min="0.01" step="0.01" required></label><label>备注<input class="split-note"></label><button type="button" class="remove">移除</button></div>'
    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>交易拆分 · 口袋账本</title>
<style>
:root{{color-scheme:light;--ink:#192923;--muted:#718078;--paper:#f5f6f1;--card:#fff;--line:#e5e9e2;--green:#226c4b;--red:#c45c4d}}*{{box-sizing:border-box}}body{{margin:0;background:var(--paper);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Noto Sans CJK SC",sans-serif}}header{{background:#173a2c;color:white;padding:22px max(22px,calc((100% - 900px)/2))}}header h1{{font-size:22px;margin:0}}header p{{margin:5px 0 0;color:#c5d6cc}}main{{max-width:900px;margin:28px auto;padding:0 22px 50px}}a{{color:var(--green);font-weight:600}}.panel{{background:var(--card);border:1px solid var(--line);border-radius:13px;padding:20px;margin:16px 0}}.panel h2{{font-size:17px;margin:0 0 15px}}.details{{display:grid;grid-template-columns:130px 1fr;gap:9px;margin:0}}dt{{color:var(--muted)}}dd{{margin:0;font-weight:600}}.summary{{display:flex;justify-content:space-between;gap:16px;flex-wrap:wrap;color:var(--muted)}}.summary strong{{color:var(--ink);font-size:20px}}.split-row{{display:grid;grid-template-columns:1fr 1fr 1.5fr auto;align-items:end;gap:10px;padding:12px 0;border-bottom:1px solid var(--line)}}label{{display:grid;gap:5px;color:var(--muted);font-size:13px}}input,button{{font:inherit;border:1px solid #cfd8d1;border-radius:8px;padding:9px 10px;background:white;color:var(--ink);min-width:0}}button{{background:var(--green);border-color:var(--green);color:white;cursor:pointer;font-weight:600}}button.secondary,.remove{{background:#fff;color:#47584d;border-color:var(--line)}}button.danger{{background:#fff;color:var(--red);border-color:#e7c4be}}.actions{{display:flex;align-items:center;gap:9px;flex-wrap:wrap;margin-top:16px}}#message{{color:var(--green)}}#message.error{{color:var(--red)}}#remaining.negative{{color:var(--red)}}@media(max-width:680px){{main{{padding:0 14px 30px;margin-top:18px}}header{{padding:18px 16px}}.panel{{padding:16px}}.split-row{{grid-template-columns:1fr 1fr}}.details{{grid-template-columns:100px 1fr}}}}
</style></head><body>
<header><h1>交易拆分</h1><p>按实际购物内容分配分类，原始交易仍只计入月度总支出一次。</p></header>
<main><p><a href="/">← 返回收支概览</a></p>{bill_link}
<section class="panel"><h2>原始交易</h2><dl class="details"><dt>商户/摘要</dt><dd>{escape(str(merchant))}</dd><dt>日期</dt><dd>{escape(str(tx_date))}</dd><dt>原始分类</dt><dd>{escape(str(category))}</dd><dt>原始金额</dt><dd id="original" data-cents="{amount}">¥{amount / 100:.2f}</dd><dt>导入来源</dt><dd>{escape(str(source))}</dd></dl></section>
<section class="panel"><h2>分类明细</h2>{refund_notice}<p class="summary"><span>拆分金额之和需与原交易相等</span><span>剩余待分配 <strong id="remaining" data-cents="{amount}">¥{amount / 100:.2f}</strong></span></p>
<form id="split-form"><div id="rows">{rows}</div><div class="actions"><button type="button" class="secondary" id="add">添加分类</button><button type="submit">保存拆分</button><button type="button" class="danger" id="undo">撤销拆分</button><span id="message" role="status" aria-live="polite"></span></div></form></section></main>
<script>
const txId={tx_id}, original=Number(document.getElementById('original').dataset.cents), list=document.getElementById('rows');
const cents=input=>{{const m=input.value.trim().match(/^([0-9]+)(?:[.]([0-9]{{1,2}}))?$/);if(!m)throw new Error('金额请填写最多两位小数');return Number(m[1])*100+Number((m[2]||'').padEnd(2,'0'));}};
function update(){{let total=0,valid=true;document.querySelectorAll('.split-amount').forEach(input=>{{try{{total+=cents(input)}}catch{{valid=false}}}});const left=original-total,remaining=document.getElementById('remaining');remaining.textContent='¥'+(left/100).toFixed(2);remaining.classList.toggle('negative',left<0||!valid);}}
list.addEventListener('input',update);list.addEventListener('click',event=>{{if(event.target.classList.contains('remove')){{event.target.closest('.split-row').remove();update();}}}});
document.getElementById('add').addEventListener('click',()=>{{const row=document.createElement('div');row.className='split-row';row.innerHTML='<label>分类<input class="split-category" required></label><label>金额（元）<input class="split-amount" type="number" min="0.01" step="0.01" required></label><label>备注<input class="split-note"></label><button type="button" class="remove">移除</button>';list.appendChild(row);}});
document.getElementById('split-form').addEventListener('submit',async event=>{{event.preventDefault();const message=document.getElementById('message');try{{const splits=Array.from(document.querySelectorAll('.split-row')).map(row=>({{category:row.querySelector('.split-category').value.trim(),amount_cents:cents(row.querySelector('.split-amount')),note:row.querySelector('.split-note').value.trim()}}));if(splits.length<2)throw new Error('至少填写两个分类');if(splits.some(row=>!row.category))throw new Error('请填写每项分类');if(splits.reduce((sum,row)=>sum+row.amount_cents,0)!==original)throw new Error('拆分金额之和必须与原始金额相等');const response=await fetch(`/api/transactions/${{txId}}/splits`,{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{splits}})}});const data=await response.json();if(!response.ok)throw new Error(data.error||'保存失败');message.textContent='拆分已保存，分类统计和预算已更新';message.className='';}}catch(error){{message.textContent=error.message;message.className='error';}}}});
document.getElementById('undo').addEventListener('click',async()=>{{if(!confirm('撤销拆分并恢复原始分类统计？'))return;const response=await fetch(`/api/transactions/${{txId}}/splits`,{{method:'DELETE'}});const data=await response.json();if(!response.ok){{alert(data.error||'撤销失败');return}}location.reload();}});update();
</script></body></html>'''
