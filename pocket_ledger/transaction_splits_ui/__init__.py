"""交易拆分页面的 HTML 渲染。"""

from html import escape


def _render_attachments(transaction_id, attachments):
    """Render attachment links and the controls that manage transaction files."""
    attachment_rows = []
    for attachment in attachments or []:
        attachment_id = int(attachment["id"])
        filename = escape(str(attachment.get("filename", "凭证")), quote=True)
        content_url = f"/transactions/{transaction_id}/attachments/{attachment_id}/content"
        content_type = str(attachment.get("content_type", ""))
        preview = (
            f'<img src="{content_url}" alt="{filename}" loading="lazy">'
            if content_type.startswith("image/")
            else '<span class="attachment-file">PDF</span>'
        )
        size_bytes = int(attachment.get("size_bytes", 0))
        attachment_rows.append(
            f'''<article class="attachment-row"><a class="attachment-preview" href="{content_url}" target="_blank" rel="noopener">{preview}</a><div><a href="{content_url}" target="_blank" rel="noopener">{filename}</a>
<small>{size_bytes:,} 字节</small></div>
<form class="attachment-upload" action="/api/transactions/{transaction_id}/attachment/{attachment_id}" data-method="PUT">
<label>替换文件<input type="file" name="attachment" accept="image/*,application/pdf" required></label><button type="submit" class="secondary">替换</button><span class="attachment-message" role="status"></span></form>
<button type="button" class="danger attachment-delete" data-id="{attachment_id}">删除</button></article>'''
        )
    listing = (
        '<div class="attachment-list">' + "".join(attachment_rows) + "</div>"
        if attachment_rows else "<p>还没有上传凭证。</p>"
    )
    return f'''<section class="panel" id="attachments"><h2>交易凭证</h2>
<p>可上传小票、发票或付款截图（图片或 PDF）。文件保存在当前账本中。</p>{listing}
<form class="attachment-upload" action="/api/transactions/{transaction_id}/attachment">
<label>上传凭证<input type="file" name="attachment" accept="image/*,application/pdf" required></label><button type="submit">上传</button><span class="attachment-message" role="status"></span>
</form></section>
<script>
document.querySelectorAll('.attachment-upload').forEach(form=>form.addEventListener('submit',async event=>{{
  event.preventDefault();const message=form.querySelector('.attachment-message');
  try{{const response=await fetch(form.action,{{method:form.dataset.method||'POST',body:new FormData(form)}});let data={{}};try{{data=await response.json()}}catch{{}}
    if(!response.ok)throw new Error(data.error||'附件保存失败');location.reload();
  }}catch(error){{message.textContent=error.message;message.className='attachment-message error';}}
}}));
document.querySelectorAll('.attachment-delete').forEach(button=>button.addEventListener('click',async()=>{{
  if(!confirm('删除这份凭证？'))return;
  try{{const response=await fetch(`/api/transactions/{transaction_id}/attachment/${{button.dataset.id}}`,{{method:'DELETE'}});let data={{}};try{{data=await response.json()}}catch{{}}
    if(!response.ok)throw new Error(data.error||'删除失败');location.reload();
  }}catch(error){{alert(error.message);}}
}}));
</script>'''


def render_transaction_detail(transaction, splits, refund_detail=None, attachments=None):
    """渲染现有账本中的交易详情；仅支出提供可编辑拆分。"""
    merchant = transaction.get("description") or transaction.get("merchant") or "未命名交易"
    tx_date = transaction.get("date", "")
    source = transaction.get("source_name") or transaction.get("source") or "未记录"
    category = transaction.get("category", "未分类")
    raw_amount = int(transaction.get("signed_amount_cents", transaction.get("amount_cents", 0)))
    amount = abs(int(transaction.get("amount_cents", raw_amount)))
    tx_id = int(transaction["id"])
    attachment_section = _render_attachments(tx_id, attachments)
    if raw_amount >= 0:
        detail = (refund_detail or {}).get("transaction", {})
        kind = detail.get("kind", "income")
        kind_label = {"income": "收入", "refund": "已到账退款", "refund_pending": "待退款"}.get(kind, "交易")
        linked_expense = (refund_detail or {}).get("linked_expense")
        if kind in {"refund", "refund_pending"} and linked_expense:
            status_label = "待到账" if kind == "refund_pending" else "已到账"
            relationship = (
                '<p>状态：{}；关联原消费：<a href="/transactions/{}">{} · {} · ¥{:.2f}</a></p>'
            ).format(
                status_label,
                int(linked_expense["id"]), escape(str(linked_expense["date"])),
                escape(str(linked_expense["description"])),
                abs(int(linked_expense["amount_cents"])) / 100,
            )
        elif kind in {"refund", "refund_pending"}:
            relationship = "<p>这笔退款尚未关联原消费。</p>"
        else:
            relationship = ""
        return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{kind_label}详情 · 口袋账本</title>
<style>body{{margin:0;background:#f5f6f1;color:#192923;font:15px/1.5 system-ui,-apple-system,"Noto Sans CJK SC",sans-serif}}main{{max-width:760px;margin:30px auto;padding:0 18px}}section{{background:#fff;border:1px solid #e5e9e2;border-radius:12px;padding:20px;margin:16px 0}}dl{{display:grid;grid-template-columns:90px 1fr;gap:8px}}dt{{color:#718078}}dd{{margin:0}}a{{color:#226c4b}}.attachment-row{{display:grid;grid-template-columns:88px minmax(150px,1fr) auto auto;align-items:center;gap:10px;padding:12px 0;border-bottom:1px solid #e5e9e2}}.attachment-preview{{display:block;width:88px;height:72px;border:1px solid #e5e9e2;border-radius:8px;overflow:hidden;background:#f5f6f1}}.attachment-preview img{{display:block;width:100%;height:100%;object-fit:cover}}.attachment-file{{display:grid;place-items:center;width:100%;height:100%;color:#718078;font-size:12px;font-weight:700}}.attachment-row small{{display:block;color:#718078}}.attachment-upload{{display:flex;align-items:end;gap:9px;flex-wrap:wrap;margin:12px 0}}.attachment-upload label{{display:grid;gap:5px;color:#718078;font-size:13px}}.attachment-upload button,.attachment-delete{{font:inherit;border:1px solid #cfd8d1;border-radius:8px;padding:9px 10px;background:#226c4b;color:white;cursor:pointer}}.attachment-upload button.secondary,.attachment-delete{{background:#fff;color:#47584d}}.attachment-message.error{{color:#c45c4d}}@media(max-width:680px){{main{{margin-top:18px}}section{{padding:16px}}.attachment-row{{grid-template-columns:72px minmax(0,1fr) auto}}.attachment-preview{{width:72px;height:64px}}.attachment-row .attachment-upload{{grid-column:1/-1}}}}</style></head>
<body><main><p><a href="/spending-calendar">← 返回收支日历</a> · <a href="/">返回账本</a></p>
<section><h1>{kind_label}详情</h1><dl><dt>摘要</dt><dd>{escape(str(merchant))}</dd><dt>日期</dt><dd>{escape(str(tx_date))}</dd><dt>分类</dt><dd>{escape(str(category))}</dd><dt>金额</dt><dd>¥{amount / 100:.2f}</dd><dt>导入来源</dt><dd>{escape(str(source))}</dd></dl></section>
{f'<section><h2>退款关联</h2>{relationship}</section>' if kind in {"refund", "refund_pending"} else ''}
{attachment_section}
</main></body></html>'''
    bill_link = (
        f'<p><a class="button secondary" href="/bills?from_transaction={tx_id}">从此交易创建固定账单</a></p>'
        if raw_amount < 0 else ""
    )
    refund_detail = refund_detail or {}
    linked_refunds = refund_detail.get("linked_refunds", [])
    refund_transaction = refund_detail.get("transaction", {})
    refund_section = ""
    if raw_amount < 0 and refund_transaction.get("kind") == "expense":
        pending_refunds = refund_detail.get("pending_refunds", [])
        original_cents = int(refund_detail.get("original_expense_cents", amount))
        refunded_cents = int(refund_detail.get("linked_refund_cents", 0))
        pending_cents = int(refund_detail.get("pending_refund_cents", 0))
        net_expense_cents = int(
            refund_detail.get("remaining_net_expense_cents", max(0, original_cents - refunded_cents))
        )

        def render_refund_rows(refunds, date_label, status_label):
            if not refunds:
                return '<li class="refund-empty">暂无记录</li>'
            return "".join(
                '<li class="refund-row"><a href="/transactions/{}">{}：{} · {} · ¥{:.2f}</a><span>{}</span></li>'.format(
                    int(refund["id"]), date_label, escape(str(refund.get("date", ""))),
                    escape(str(refund.get("description", "退款"))),
                    int(refund.get("amount_cents", 0)) / 100, status_label,
                )
                for refund in refunds
            )

        refund_section = f'''<section class="panel" id="refunds"><h2>退款与实际支出</h2>
<dl class="details"><dt>原消费</dt><dd>¥{original_cents / 100:.2f}</dd><dt>已到账退款</dt><dd>¥{refunded_cents / 100:.2f}</dd><dt>实际支出</dt><dd>¥{net_expense_cents / 100:.2f}</dd><dt>待退款</dt><dd>¥{pending_cents / 100:.2f}</dd></dl>
{f'<p>已关联 {len(linked_refunds)} 笔退款，共 ¥{refunded_cents / 100:.2f}。</p>' if linked_refunds else ''}
<h3>已到账记录</h3><ul class="refund-list">{render_refund_rows(linked_refunds, "到账日期", "已到账")}</ul>
<h3>待退款记录</h3><ul class="refund-list">{render_refund_rows(pending_refunds, "登记日期", "待到账")}</ul>
<p>退款按原消费分类归属，已拆分交易按拆分金额比例分配。到账月份计入现金流一次。</p>
<form id="refund-form" class="refund-form"><label>退款金额（元）<input name="amount" type="number" min="0.01" max="{max(0, original_cents - refunded_cents - pending_cents) / 100:.2f}" step="0.01" required></label>
<label>退款状态<select name="status"><option value="received">已到账</option><option value="pending">待退款</option></select></label>
<label><span id="refund-date-label">到账日期</span><input name="date" type="date"></label><label>说明<input name="description" maxlength="200"></label>
<div class="refund-actions"><button type="submit">登记退款</button><span id="refund-message" role="status" aria-live="polite"></span></div></form></section>'''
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
:root{{color-scheme:light;--ink:#192923;--muted:#718078;--paper:#f5f6f1;--card:#fff;--line:#e5e9e2;--green:#226c4b;--red:#c45c4d}}*{{box-sizing:border-box}}body{{margin:0;background:var(--paper);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Noto Sans CJK SC",sans-serif}}header{{background:#173a2c;color:white;padding:22px max(22px,calc((100% - 900px)/2))}}header h1{{font-size:22px;margin:0}}header p{{margin:5px 0 0;color:#c5d6cc}}main{{max-width:900px;margin:28px auto;padding:0 22px 50px}}a{{color:var(--green);font-weight:600}}.panel{{background:var(--card);border:1px solid var(--line);border-radius:13px;padding:20px;margin:16px 0}}.panel h2{{font-size:17px;margin:0 0 15px}}.details{{display:grid;grid-template-columns:130px 1fr;gap:9px;margin:0}}dt{{color:var(--muted)}}dd{{margin:0;font-weight:600}}.summary{{display:flex;justify-content:space-between;gap:16px;flex-wrap:wrap;color:var(--muted)}}.summary strong{{color:var(--ink);font-size:20px}}.split-row{{display:grid;grid-template-columns:1fr 1fr 1.5fr auto;align-items:end;gap:10px;padding:12px 0;border-bottom:1px solid var(--line)}}.attachment-row{{display:grid;grid-template-columns:minmax(150px,1fr) auto auto;align-items:center;gap:10px;padding:12px 0;border-bottom:1px solid var(--line)}}.attachment-row small{{display:block;color:var(--muted)}}.attachment-upload{{display:flex;align-items:end;gap:9px;flex-wrap:wrap;margin:12px 0}}.attachment-upload label{{display:grid;gap:5px;color:var(--muted);font-size:13px}}.attachment-upload button,.attachment-delete{{font:inherit;border:1px solid #cfd8d1;border-radius:8px;padding:9px 10px;background:var(--green);color:white;cursor:pointer}}.attachment-upload button.secondary,.attachment-delete{{background:#fff;color:#47584d}}.attachment-message.error{{color:var(--red)}}label{{display:grid;gap:5px;color:var(--muted);font-size:13px}}input,button{{font:inherit;border:1px solid #cfd8d1;border-radius:8px;padding:9px 10px;background:white;color:var(--ink);min-width:0}}button{{background:var(--green);border-color:var(--green);color:white;cursor:pointer;font-weight:600}}button.secondary,.remove{{background:#fff;color:#47584d;border-color:var(--line)}}button.danger{{background:#fff;color:var(--red);border-color:#e7c4be}}.actions{{display:flex;align-items:center;gap:9px;flex-wrap:wrap;margin-top:16px}}#message{{color:var(--green)}}#message.error{{color:var(--red)}}#remaining.negative{{color:var(--red)}}@media(max-width:680px){{main{{padding:0 14px 30px;margin-top:18px}}header{{padding:18px 16px}}.panel{{padding:16px}}.split-row{{grid-template-columns:1fr 1fr}}.attachment-row{{grid-template-columns:1fr auto}}.attachment-row .attachment-upload{{grid-column:1/-1}}.details{{grid-template-columns:100px 1fr}}}}
</style></head><body>
<header><h1>交易拆分</h1><p>按实际购物内容分配分类，原始交易仍只计入月度总支出一次。</p></header>
<main><p><a href="/">← 返回收支概览</a></p>{bill_link}
<section class="panel"><h2>原始交易</h2><dl class="details"><dt>商户/摘要</dt><dd>{escape(str(merchant))}</dd><dt>日期</dt><dd>{escape(str(tx_date))}</dd><dt>原始分类</dt><dd>{escape(str(category))}</dd><dt>原始金额</dt><dd id="original" data-cents="{amount}">¥{amount / 100:.2f}</dd><dt>导入来源</dt><dd>{escape(str(source))}</dd></dl></section>
{attachment_section}
{refund_section}
<section class="panel"><h2>分类明细</h2><p class="summary"><span>拆分合计 <strong id="split-total">¥0.00</strong></span><span><strong id="split-status" role="status" aria-live="polite">尚需分配</strong> <strong id="remaining" data-cents="{amount}">¥{amount / 100:.2f}</strong></span></p>
<form id="split-form"><div id="rows">{rows}</div><div class="actions"><button type="button" class="secondary" id="add">添加分类</button><button type="submit">保存拆分</button><button type="button" class="danger" id="undo">撤销拆分</button><span id="message" role="status" aria-live="polite"></span></div></form></section></main>
<script>
const txId={tx_id}, original=Number(document.getElementById('original').dataset.cents), list=document.getElementById('rows');
const cents=input=>{{const m=input.value.trim().match(/^([0-9]+)(?:[.]([0-9]{{1,2}}))?$/);if(!m)throw new Error('金额请填写最多两位小数');return Number(m[1])*100+Number((m[2]||'').padEnd(2,'0'));}};
function update(){{let total=0,valid=true;document.querySelectorAll('.split-amount').forEach(input=>{{try{{total+=cents(input)}}catch{{valid=false}}}});const left=original-total,remaining=document.getElementById('remaining');document.getElementById('split-total').textContent='¥'+(total/100).toFixed(2);document.getElementById('split-status').textContent=!valid?'金额格式有误':left===0?'金额匹配，可保存':left>0?'尚需分配':'超过原金额';remaining.textContent='¥'+(Math.abs(left)/100).toFixed(2);remaining.classList.toggle('negative',left<0||!valid);}}
list.addEventListener('input',update);list.addEventListener('click',event=>{{if(event.target.classList.contains('remove')){{event.target.closest('.split-row').remove();update();}}}});
document.getElementById('add').addEventListener('click',()=>{{const row=document.createElement('div');row.className='split-row';row.innerHTML='<label>分类<input class="split-category" required></label><label>金额（元）<input class="split-amount" type="number" min="0.01" step="0.01" required></label><label>备注<input class="split-note"></label><button type="button" class="remove">移除</button>';list.appendChild(row);update();}});
document.getElementById('split-form').addEventListener('submit',async event=>{{event.preventDefault();const message=document.getElementById('message');try{{const splits=Array.from(document.querySelectorAll('.split-row')).map(row=>({{category:row.querySelector('.split-category').value.trim(),amount_cents:cents(row.querySelector('.split-amount')),note:row.querySelector('.split-note').value.trim()}}));if(splits.length<2)throw new Error('至少填写两个分类');if(splits.some(row=>!row.category))throw new Error('请填写每项分类');if(splits.reduce((sum,row)=>sum+row.amount_cents,0)!==original)throw new Error('拆分金额之和必须与原始金额相等');const response=await fetch(`/api/transactions/${{txId}}/splits`,{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{splits}})}});const data=await response.json();if(!response.ok)throw new Error(data.error||'保存失败');message.textContent='拆分已保存，分类统计和预算已更新';message.className='';}}catch(error){{message.textContent=error.message;message.className='error';}}}});
document.getElementById('undo').addEventListener('click',async()=>{{if(!confirm('撤销拆分并恢复原始分类统计？'))return;const response=await fetch(`/api/transactions/${{txId}}/splits`,{{method:'DELETE'}});const data=await response.json();if(!response.ok){{alert(data.error||'撤销失败');return}}location.reload();}});update();
const refundForm=document.getElementById('refund-form');if(refundForm){{const status=refundForm.elements.status,dateLabel=document.getElementById('refund-date-label');status.addEventListener('change',()=>{{dateLabel.textContent=status.value==='pending'?'登记日期':'到账日期';}});refundForm.addEventListener('submit',async event=>{{event.preventDefault();const message=document.getElementById('refund-message'),form=event.currentTarget;try{{const response=await fetch(`/api/transactions/${{txId}}/refunds`,{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{amount:form.elements.amount.value,status:form.elements.status.value,date:form.elements.date.value||undefined,description:form.elements.description.value.trim()}})}});const data=await response.json();if(!response.ok)throw new Error(data.error||'退款登记失败');location.reload();}}catch(error){{message.textContent=error.message;message.className='error';}}}});}}
</script></body></html>'''
