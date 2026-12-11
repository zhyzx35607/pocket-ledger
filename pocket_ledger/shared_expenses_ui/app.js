const $ = (id) => document.getElementById(id);
let activities = [];
let current = null;
let editingExpense = null;
let noticeTimer;

function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, (char) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
}
function money(cents, currency = 'CNY') {
  const amount = (Number(cents || 0) / 100).toLocaleString('zh-CN', {minimumFractionDigits:2, maximumFractionDigits:2});
  return currency === 'CNY' ? `¥${amount}` : `${currency} ${amount}`;
}
function amountCents(value, label, allowZero = false) {
  const text = String(value ?? '').trim();
  if (!/^\d+(?:\.\d{1,2})?$/.test(text)) throw new Error(`${label}请填写最多两位小数的金额`);
  const [units, fraction = ''] = text.split('.');
  const cents = Number(units) * 100 + Number((fraction + '00').slice(0, 2));
  if (!Number.isSafeInteger(cents)) throw new Error(`${label}金额超出范围`);
  if (!allowZero && cents <= 0) throw new Error(`${label}必须大于零`);
  return cents;
}
function notify(message) {
  const box = $('message');
  box.textContent = message;
  box.hidden = false;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => { box.hidden = true; }, 4200);
}
async function api(path, options = {}) {
  const response = await fetch(path, {headers:{'Content-Type':'application/json'}, ...options});
  const body = await response.json();
  if (!response.ok) throw new Error(body.error || '请求失败，请重试');
  return body;
}
const json = (method, body) => ({method, body:JSON.stringify(body)});

async function refreshActivities(selectId = current?.id) {
  const data = await api('/api/shared-expenses');
  activities = data.activities || [];
  $('activity-count').textContent = String(activities.length);
  drawActivityList();
  if (!activities.length) {
    current = null;
    $('activity-content').hidden = true;
    $('empty-state').hidden = false;
    return;
  }
  const id = activities.some((item) => item.id === selectId) ? selectId : activities[0].id;
  await openActivity(id);
}
function drawActivityList() {
  const box = $('activity-list');
  if (!activities.length) {
    box.innerHTML = '<p class="empty">还没有活动，创建后会显示在这里。</p>';
    return;
  }
  box.innerHTML = activities.map((activity) => {
    const active = current?.id === activity.id ? ' active' : '';
    const gross = activity.expenses.reduce((sum, expense) => sum + Number(expense.amount_cents), 0);
    return `<button type="button" class="activity-choice${active}" data-activity="${esc(activity.id)}"><strong>${esc(activity.name)}</strong><span>${activity.members.length} 位成员 · 垫付 ${money(gross, activity.currency)}</span></button>`;
  }).join('');
  box.querySelectorAll('[data-activity]').forEach((button) => button.addEventListener('click', () => openActivity(button.dataset.activity)));
}
async function openActivity(id) {
  try {
    const data = await api(`/api/shared-expenses/${encodeURIComponent(id)}`);
    current = data.activity;
    current.share_text = data.share_text;
    editingExpense = null;
    $('empty-state').hidden = true;
    $('activity-content').hidden = false;
    drawActivity();
    drawActivityList();
  } catch (error) { notify(error.message); }
}
function memberById(id) { return current.members.find((member) => member.id === id); }
function drawActivity() {
  const currency = current.currency || 'CNY';
  $('activity-name').textContent = current.name;
  $('activity-meta').textContent = `${current.members.length} 位成员 · ${currency} · 活动数据与个人账本分开保存`;
  $('expense-amount-label').textContent = `垫付金额（${currency}）`;
  // 结算后的净额合计为零；这里显示真实开销金额合计。
  $('expense-total').textContent = money(current.expenses.reduce((sum, expense) => sum + Number(expense.amount_cents), 0), currency);
  drawMembers();
  drawExpenseFormMembers();
  drawExpenses();
  drawBalances();
  drawTransfers();
  $('share-text').value = current.share_text || '';
}
function drawMembers() {
  $('members').innerHTML = current.members.map((member) => `<span class="member-chip"><span>${esc(member.name)}</span><button type="button" title="移除${esc(member.name)}" aria-label="移除${esc(member.name)}" data-remove-member="${esc(member.id)}">×</button></span>`).join('');
  $('members').querySelectorAll('[data-remove-member]').forEach((button) => button.addEventListener('click', async () => {
    if (!confirm(`确定从活动中移除“${memberById(button.dataset.removeMember)?.name || '这位成员'}”吗？`)) return;
    await mutate(`/api/shared-expenses/${encodeURIComponent(current.id)}/members/${encodeURIComponent(button.dataset.removeMember)}`, {method:'DELETE'});
  }));
}
function drawExpenseFormMembers(expense = editingExpense) {
  const payer = $('expense-form').elements.payer_id;
  const selected = expense?.payer_id || payer.value || current.members[0]?.id;
  payer.innerHTML = current.members.map((member) => `<option value="${esc(member.id)}">${esc(member.name)}</option>`).join('');
  if (current.members.some((member) => member.id === selected)) payer.value = selected;
  drawSplitOptions(expense);
}
function drawSplitOptions(expense = editingExpense) {
  const mode = $('split-mode').value;
  const savedShares = expense?.shares || {};
  if (mode === 'equal') {
    const included = expense ? new Set(Object.keys(savedShares)) : new Set(current.members.map((member) => member.id));
    $('split-options').innerHTML = `<div class="choice-list">${current.members.map((member) => `<label class="choice-option"><input type="checkbox" name="participant" value="${esc(member.id)}" ${included.has(member.id) ? 'checked' : ''}><span>${esc(member.name)}</span></label>`).join('')}</div>`;
  } else {
    $('split-options').innerHTML = `<div class="share-inputs">${current.members.map((member) => {
      const cents = Number(savedShares[member.id] || 0);
      const value = cents ? (cents / 100).toFixed(2) : '0.00';
      return `<label><span>${esc(member.name)}分摊</span><input type="number" min="0" step="0.01" inputmode="decimal" data-share-member="${esc(member.id)}" value="${value}" aria-label="${esc(member.name)}分摊金额（${esc(current.currency || 'CNY')}）"></label>`;
    }).join('')}</div>`;
  }
}
function drawExpenses() {
  const box = $('expense-list');
  if (!current.expenses.length) {
    box.innerHTML = '<p class="empty">还没有垫付记录，使用上方表单添加第一笔。</p>';
    return;
  }
  box.innerHTML = current.expenses.map((expense) => {
    const payer = memberById(expense.payer_id)?.name || '未知成员';
    const shares = Object.entries(expense.shares).filter(([, cents]) => Number(cents) > 0).map(([id, cents]) => `${esc(memberById(id)?.name || '未知成员')} ${money(cents, current.currency)}`).join('、');
    const split = expense.split_mode === 'equal' ? '等额' : '指定金额';
    return `<article class="expense-row"><div><strong>${esc(expense.title)}</strong><p>${esc(payer)} 垫付 · ${split}分摊：${shares}</p></div><div><div class="expense-amount">${money(expense.amount_cents, current.currency)}</div><div class="expense-actions"><button type="button" data-edit-expense="${esc(expense.id)}">编辑</button><button type="button" data-delete-expense="${esc(expense.id)}">删除</button></div></div></article>`;
  }).join('');
  box.querySelectorAll('[data-edit-expense]').forEach((button) => button.addEventListener('click', () => editExpense(button.dataset.editExpense)));
  box.querySelectorAll('[data-delete-expense]').forEach((button) => button.addEventListener('click', async () => {
    const expense = current.expenses.find((item) => item.id === button.dataset.deleteExpense);
    if (!expense || !confirm(`确定删除“${expense.title}”这笔垫付吗？删除后需要重新结算。`)) return;
    if (await mutate(`/api/shared-expenses/${encodeURIComponent(current.id)}/expenses/${encodeURIComponent(expense.id)}`, {method:'DELETE'})) {
      // 删除当前正在编辑的记录后，避免表单继续携带已失效的开销编号。
      if (editingExpense?.id === expense.id) resetExpenseForm();
    }
  }));
}
function drawBalances() {
  $('balance-rows').innerHTML = current.balances.map((balance) => {
    const net = Number(balance.net_cents);
    const label = net > 0 ? '应收' : net < 0 ? '应付' : '已平';
    const sign = net > 0 ? '+' : net < 0 ? '−' : '';
    const style = net > 0 ? 'positive' : net < 0 ? 'negative' : 'zero';
    return `<tr><td>${esc(balance.member_name)}</td><td>${money(balance.paid_cents, current.currency)}</td><td>${money(balance.owed_cents, current.currency)}</td><td class="${style}">${label} ${sign}${money(Math.abs(net), current.currency)}</td></tr>`;
  }).join('');
  $('balance-check').textContent = Number(current.net_total_cents) === 0 ? '净额合计为零' : '净额不平，请检查开销';
}
function drawTransfers() {
  const box = $('transfer-list');
  if (current.transfers.length) {
    box.innerHTML = current.transfers.map((transfer) => `<div class="transfer-row"><span class="transfer-copy"><strong>${esc(transfer.from_name)}</strong> 转给 <strong>${esc(transfer.to_name)}</strong> <b>${money(transfer.amount_cents, current.currency)}</b></span><button type="button" class="secondary-button" data-settle="${esc(transfer.id)}">标记已结清</button></div>`).join('');
    box.querySelectorAll('[data-settle]').forEach((button) => button.addEventListener('click', async () => {
      await mutate(`/api/shared-expenses/${encodeURIComponent(current.id)}/transfers/${encodeURIComponent(button.dataset.settle)}/settle`, json('POST', {}));
    }));
  } else {
    box.innerHTML = '<div class="all-settled">这次活动已全部结清 ✓</div>';
  }
  const names = Object.fromEntries(current.members.map((member) => [member.id, member.name]));
  const settled = current.settled_transfers || [];
  $('settled-list').innerHTML = settled.length ? settled.map((transfer) => `<div class="settled-row"><span>${esc(names[transfer.from_member_id] || '成员')} 转给 ${esc(names[transfer.to_member_id] || '成员')}</span><strong>${money(transfer.amount_cents, current.currency)} · 已结清</strong></div>`).join('') : '';
}
function editExpense(id) {
  const expense = current.expenses.find((item) => item.id === id);
  if (!expense) return;
  editingExpense = expense;
  const form = $('expense-form');
  form.elements.title.value = expense.title;
  form.elements.amount.value = (Number(expense.amount_cents) / 100).toFixed(2);
  $('split-mode').value = expense.split_mode;
  $('expense-form-title').textContent = '编辑垫付记录';
  $('save-expense').textContent = '保存修改并重新计算';
  $('cancel-edit').hidden = false;
  drawExpenseFormMembers(expense);
  form.scrollIntoView({behavior:'smooth', block:'center'});
}
function resetExpenseForm() {
  editingExpense = null;
  $('expense-form').reset();
  $('expense-form-title').textContent = '记录一笔开销';
  $('save-expense').textContent = '保存开销';
  $('cancel-edit').hidden = true;
  drawExpenseFormMembers(null);
}
async function mutate(path, options) {
  try {
    const result = await api(path, options);
    if (result.activity) {
      current = result.activity;
      current.share_text = result.share_text;
      activities = activities.map((item) => item.id === current.id ? current : item);
      drawActivity();
      drawActivityList();
      notify('活动已保存，结算建议已更新。');
      return true;
    }
    return false;
  } catch (error) {
    notify(error.message);
    return false;
  }
}

$('activity-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const names = form.elements.member_names.value.split(/[、,，;；\s]+/).map((name) => name.trim()).filter(Boolean);
  try {
    const result = await api('/api/shared-expenses', json('POST', {name:form.elements.name.value.trim(), member_names:names, currency:form.elements.currency.value}));
    form.reset();
    form.elements.currency.value = 'CNY';
    activities = [result.activity, ...activities.filter((item) => item.id !== result.activity.id)];
    await openActivity(result.activity.id);
    drawActivityList();
    notify('活动已创建。');
  } catch (error) { notify(error.message); }
});
$('member-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  if (!current) return;
  const form = event.currentTarget;
  if (await mutate(`/api/shared-expenses/${encodeURIComponent(current.id)}/members`, json('POST', {name:form.elements.name.value.trim()}))) form.reset();
});
$('split-mode').addEventListener('change', () => drawSplitOptions(editingExpense));
$('cancel-edit').addEventListener('click', resetExpenseForm);
$('expense-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  if (!current) return;
  const form = event.currentTarget;
  try {
    const cents = amountCents(form.elements.amount.value, '垫付金额');
    const payload = {title:form.elements.title.value.trim(), payer_id:form.elements.payer_id.value, amount_cents:cents, split_mode:$('split-mode').value};
    if (payload.split_mode === 'equal') {
      payload.participants = [...form.querySelectorAll('input[name="participant"]:checked')].map((input) => input.value);
      if (!payload.participants.length) throw new Error('请选择至少一位分摊成员');
    } else {
      payload.shares = {};
      form.querySelectorAll('[data-share-member]').forEach((input) => { payload.shares[input.dataset.shareMember] = input.value.trim() ? amountCents(input.value, '分摊金额', true) : 0; });
      const total = Object.values(payload.shares).reduce((sum, value) => sum + value, 0);
      if (total !== cents) throw new Error(`指定金额合计为 ${money(total, current.currency)}，须与垫付金额一致`);
    }
    // `editingExpense` is the current expense object; the API expects its ID separately.
    if (editingExpense) payload.expense_id = editingExpense.id;
    if (await mutate(`/api/shared-expenses/${encodeURIComponent(current.id)}/expenses`, json('POST', payload))) resetExpenseForm();
  } catch (error) { notify(error.message); }
});
$('copy-share').addEventListener('click', async () => {
  const text = $('share-text').value;
  try {
    if (navigator.clipboard && window.isSecureContext) await navigator.clipboard.writeText(text);
    else {
      $('share-text').focus(); $('share-text').select();
      if (!document.execCommand('copy')) throw new Error('复制失败，请手动选中结算文本复制');
    }
    notify('结算文本已复制，可以分享给活动成员。');
  } catch (error) { notify(error.message || '复制失败，请手动选中结算文本复制'); }
});

refreshActivities().catch((error) => {
  $('activity-list').innerHTML = '<p class="empty">活动读取失败，请刷新页面重试。</p>';
  notify(error.message);
});
