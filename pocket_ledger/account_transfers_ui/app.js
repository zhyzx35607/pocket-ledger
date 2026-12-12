const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);
const accountFilter = params.get('account_id') || '';
function localDate(value = new Date()) {
  const year = value.getFullYear();
  const month = String(value.getMonth() + 1).padStart(2, '0');
  const day = String(value.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}
const month = $('month');
month.value = localDate().slice(0, 7);
let accounts = [];
let transfers = [];
let editingId = null;
let noticeTimer;

function esc(value) { return String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
function money(cents) { return '¥' + (Number(cents || 0) / 100).toLocaleString('zh-CN', {minimumFractionDigits:2,maximumFractionDigits:2}); }
function say(message) { const box=$('message'); box.textContent=message; box.style.display='block'; clearTimeout(noticeTimer); noticeTimer=setTimeout(()=>box.style.display='none',2800); }
async function api(path, options={}) {
  const response=await fetch(path,{headers:{'Content-Type':'application/json'},...options});
  const body=await response.json();
  if(!response.ok) throw new Error(body.error || '请求失败');
  return body;
}
function accountUrl(id) { return '/transfers?account_id=' + encodeURIComponent(id); }
function renderAccounts() {
  $('accounts').innerHTML=accounts.length?accounts.map(account=>`<article class="account"><span>${esc(account.name)}</span><strong>${money(account.current_balance_cents ?? account.balance_cents)}</strong><small>期初余额 ${money(account.opening_balance_cents)}</small><br><a href="${accountUrl(account.id)}">查看相关转账</a></article>`).join(''):'<p class="empty">还没有账户，请先创建现金或银行卡账户。</p>';
  const options='<option value="">请选择账户</option>'+accounts.map(a=>`<option value="${a.id}">${esc(a.name)}（${money(a.current_balance_cents ?? a.balance_cents)}）</option>`).join('');
  const from=$('transferForm').elements.from_account_id, to=$('transferForm').elements.to_account_id;
  const fromValue=from.value, toValue=to.value;
  from.innerHTML=options;to.innerHTML=options;
  if(accounts.some(a=>String(a.id)===fromValue))from.value=fromValue;
  if(accounts.some(a=>String(a.id)===toValue))to.value=toValue;
  $('transferForm').querySelectorAll('input,select,button').forEach(item=>{ if(item.id!=='cancelEdit') item.disabled=accounts.length<2; });
  if(accounts.length<2) $('transferHeading').textContent='账户转账（请先建立两个账户）';
  else $('transferHeading').textContent=accountFilter?`与「${accounts.find(a=>String(a.id)===accountFilter)?.name || '所选账户'}」相关的转账`:'账户转账';
}
function renderTransfers() {
  $('transfers').innerHTML=transfers.length?transfers.map(t=>`<tr><td>${esc(t.date)}</td><td class="row-account"><a href="${accountUrl(t.from_account_id)}">${esc(t.from_account_name)}</a></td><td class="row-account"><a href="${accountUrl(t.to_account_id)}">${esc(t.to_account_name)}</a></td><td class="amount">${money(t.amount_cents)}</td><td class="row-note">${esc(t.note || '—')}</td><td><div class="actions"><button type="button" data-edit="${t.id}">修改</button><button type="button" class="danger" data-delete="${t.id}">删除</button></div></td></tr>`).join(''):'<tr><td class="empty" colspan="6">本月暂无转账。</td></tr>';
  document.querySelectorAll('[data-edit]').forEach(button=>button.addEventListener('click',()=>startEdit(Number(button.dataset.edit))));
  document.querySelectorAll('[data-delete]').forEach(button=>button.addEventListener('click',async()=>{
    const item=transfers.find(t=>t.id===Number(button.dataset.delete));
    if(!item || !confirm(`确定删除 ${item.from_account_name} 转入 ${item.to_account_name} 的这笔转账吗？`))return;
    try{await api(`/api/transfers/${item.id}`,{method:'DELETE'});say('转账已删除，账户余额已更新');await refresh();}catch(error){say(error.message);}
  }));
}
function startEdit(id) {
  const item=transfers.find(t=>t.id===id); if(!item)return;
  editingId=id;
  const form=$('transferForm'); form.elements.from_account_id.value=item.from_account_id; form.elements.to_account_id.value=item.to_account_id;
  form.elements.amount.value=(item.amount_cents/100).toFixed(2); form.elements.date.value=item.date; form.elements.note.value=item.note || '';
  $('saveTransfer').textContent='保存修改'; $('cancelEdit').hidden=false; form.scrollIntoView({behavior:'smooth',block:'center'});
}
function resetForm() {
  editingId=null; $('transferForm').reset(); $('transferForm').elements.date.value=localDate();
  $('saveTransfer').textContent='记录转账'; $('cancelEdit').hidden=true;
}
async function refresh() {
  try {
    const [accountData,transferData]=await Promise.all([
      api('/api/accounts'),
      api('/api/transfers?'+new URLSearchParams({month:month.value,...(accountFilter?{account_id:accountFilter}:{})}))
    ]);
    accounts=accountData.accounts;transfers=transferData.transfers;renderAccounts();renderTransfers();
  }catch(error){say(error.message);}
}
$('transferForm').elements.date.value=localDate();
if(accountFilter)$('clearFilter').textContent='清除账户筛选';
$('accountForm').addEventListener('submit',async event=>{
  event.preventDefault();const accountForm=event.currentTarget,form=new FormData(accountForm);
  try{await api('/api/accounts',{method:'POST',body:JSON.stringify({name:form.get('name'),opening_balance:form.get('opening_balance')})});accountForm.reset();accountForm.elements.opening_balance.value='0.00';say('账户已创建');await refresh();}
  catch(error){say(error.message);}
});
$('transferForm').addEventListener('submit',async event=>{
  event.preventDefault();const form=new FormData(event.currentTarget);
  const payload={from_account_id:Number(form.get('from_account_id')),to_account_id:Number(form.get('to_account_id')),amount:form.get('amount'),date:form.get('date'),note:form.get('note')};
  try{await api(editingId?`/api/transfers/${editingId}`:'/api/transfers',{method:'POST',body:JSON.stringify(payload)});say(editingId?'转账已修改，账户余额已更新':'转账已记录');resetForm();await refresh();}
  catch(error){say(error.message);}
});
$('cancelEdit').addEventListener('click',resetForm);
month.addEventListener('change',refresh);
refresh();
