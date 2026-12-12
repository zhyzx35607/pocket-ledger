const $ = (id) => document.getElementById(id);
let goals = [];
let current = null;
let deposits = [];
let monthly = [];
let accounts = [];
let noticeTimer;

function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, (char) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
}
function money(cents) {
  return `¥${(Number(cents || 0) / 100).toLocaleString('zh-CN', {minimumFractionDigits:2, maximumFractionDigits:2})}`;
}
function amountCents(value, label) {
  const text = String(value ?? '').trim();
  if (!/^\d+(?:\.\d{1,2})?$/.test(text)) throw new Error(`${label}请填写最多两位小数的金额`);
  const [units, fraction = ''] = text.split('.');
  const cents = Number(units) * 100 + Number((fraction + '00').slice(0, 2));
  if (!Number.isSafeInteger(cents) || cents <= 0) throw new Error(`${label}必须大于零且金额不能超出范围`);
  return cents;
}
function localDate(date = new Date()) {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}
function formatDate(value) {
  if (!value) return '未设置期限';
  const date = new Date(`${value}T00:00:00`);
  return Number.isNaN(date.getTime()) ? String(value) : new Intl.DateTimeFormat('zh-CN', {year:'numeric', month:'long', day:'numeric'}).format(date);
}
function notify(message) {
  const box = $('message');
  box.textContent = message;
  box.hidden = false;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => { box.hidden = true; }, 4400);
}
async function api(path, options = {}) {
  const response = await fetch(path, {headers:{'Content-Type':'application/json'}, ...options});
  let body;
  try { body = await response.json(); } catch { body = {}; }
  if (!response.ok) throw new Error(body.error || '请求失败，请重试');
  return body;
}
const json = (method, body) => ({method, body:JSON.stringify(body)});
async function loadAccounts() {
  const form = $('goal-form');
  const select = form.elements.account_id;
  try {
    const data = await api('/api/accounts');
    accounts = data.accounts || [];
    const selected = select.value || form.dataset.accountId || '';
    select.replaceChildren(select.options[0]);
    for (const account of accounts) {
      const option = document.createElement('option');
      option.value = String(account.id);
      option.textContent = `${account.name}（余额 ${money(account.current_balance_cents)}）`;
      select.append(option);
    }
    select.value = accounts.some((account) => String(account.id) === selected) ? selected : '';
    form.dataset.accountId = select.value;
  } finally {
    select.disabled = false;
    $('save-goal').disabled = false;
  }
}
function progress(goal) {
  const target = Number(goal.target_amount_cents || 0);
  const saved = Number(goal.saved_amount_cents || 0);
  return target > 0 ? Math.max(0, Math.min(100, Number(goal.progress_percent ?? saved / target * 100))) : 0;
}
function visibleGoals() {
  return $('show-archived').checked ? goals : goals.filter((goal) => !goal.archived);
}
async function refreshGoals(selectId = current?.id) {
  const archivedQuery = $('show-archived').checked ? '?include_archived=1' : '';
  const data = await api(`/api/savings-goals${archivedQuery}`);
  goals = data.goals || [];
  const list = visibleGoals();
  $('goal-count').textContent = String(list.length);
  if (selectId && !list.some((goal) => String(goal.id) === String(selectId))) selectId = null;
  if (!selectId && list.length) selectId = list[0].id;
  drawGoalList();
  if (!list.length) {
    current = null;
    $('goal-content').hidden = true;
    $('empty-state').hidden = false;
    return;
  }
  await openGoal(selectId);
}
function drawGoalList() {
  const box = $('goal-list');
  const list = visibleGoals();
  $('goal-count').textContent = String(list.length);
  if (!list.length) {
    box.innerHTML = `<p class="empty">${goals.length ? '没有符合筛选条件的目标。' : '还没有目标，创建后会显示在这里。'}</p>`;
    return;
  }
  box.innerHTML = list.map((goal) => {
    const pct = progress(goal);
    const status = goal.archived ? '已归档' : goal.completed ? '已完成' : '';
    return `<button type="button" class="goal-choice${String(current?.id) === String(goal.id) ? ' active' : ''}" data-goal="${esc(goal.id)}"><span class="goal-choice-top"><strong>${esc(goal.name)}</strong>${status ? `<span class="badge">${status}</span>` : ''}</span><small>${money(goal.saved_amount_cents)} / ${money(goal.target_amount_cents)}</small><span class="mini-track"><i style="width:${pct}%"></i></span></button>`;
  }).join('');
  box.querySelectorAll('[data-goal]').forEach((button) => button.addEventListener('click', () => openGoal(button.dataset.goal)));
}
async function openGoal(id) {
  const goal = goals.find((item) => String(item.id) === String(id));
  if (!goal) return;
  current = goal;
  $('empty-state').hidden = true;
  $('goal-content').hidden = false;
  drawGoalList();
  drawGoal();
  try {
    const data = await api(`/api/savings-goals/${encodeURIComponent(current.id)}/deposits`);
    if (String(current.id) !== String(id)) return;
    deposits = data.deposits || [];
    monthly = data.monthly || [];
    drawDeposits();
    drawMonthly();
  } catch (error) { notify(error.message); }
}
function drawGoal() {
  const goal = current;
  if (!goal) return;
  const saved = Number(goal.saved_amount_cents || 0);
  const remaining = Number(goal.remaining_amount_cents ?? Math.max(0, Number(goal.target_amount_cents || 0) - saved));
  const pct = progress(goal);
  $('goal-name').textContent = goal.name;
  const accountText = goal.account_id != null ? ` · 关联账户：${goal.account_name || `账户 ${goal.account_id}`}（按实时余额计算）` : '';
  const statusText = goal.archived ? ' · 已归档' : goal.completed ? ' · 已完成' : '';
  $('goal-meta').textContent = `计划于 ${formatDate(goal.target_date)} 完成${accountText}${statusText}`;
  $('saved-total').textContent = money(saved);
  $('target-total').textContent = `目标金额 ${money(goal.target_amount_cents)}`;
  $('remaining-total').textContent = money(remaining);
  $('progress-fill').style.width = `${pct}%`;
  $('progress-track')?.setAttribute('aria-valuenow', String(Math.round(pct)));
  $('progress-percent').textContent = `${Math.round(pct)}%`;
  $('progress-detail').textContent = `已完成目标金额的 ${pct.toFixed(1)}%`;
  $('edit-goal').hidden = Boolean(goal.archived);
  $('complete-goal').hidden = Boolean(goal.archived || goal.completed);
  $('archive-goal').hidden = Boolean(goal.archived);
  const accountBased = goal.account_id != null;
  $('deposit-form').closest('.deposit-panel').hidden = Boolean(goal.archived || accountBased);
  $('monthly-title').textContent = accountBased ? '每月账户净变动' : '按月存入';
  $('history-panel')?.toggleAttribute('hidden', accountBased);
}
function drawDeposits() {
  const list = [...deposits].sort((a, b) => String(b.date).localeCompare(String(a.date)) || Number(b.id || 0) - Number(a.id || 0));
  $('deposit-count').textContent = String(list.length);
  const box = $('deposit-list');
  if (!list.length) {
    box.innerHTML = '<p class="empty">还没有存入记录，添加第一笔存入吧。</p>';
    return;
  }
  box.innerHTML = list.map((deposit) => `<article class="deposit-row"><div class="deposit-copy"><strong>${esc(deposit.note || '储蓄存入')}</strong><span>${esc(formatDate(deposit.date))}</span></div><strong class="deposit-amount">+${money(deposit.amount_cents)}</strong></article>`).join('');
}
function drawMonthly() {
  const box = $('monthly-list');
  const accountBased = current?.account_id != null;
  if (!monthly.length) {
    box.innerHTML = accountBased
      ? '<p class="empty">该账户还没有月度交易或转账记录；当前余额已计入目标进度。</p>'
      : '<p class="empty">还没有存入记录。</p>';
    return;
  }
  const items = [...monthly].sort((a, b) => String(b.month).localeCompare(String(a.month)));
  const max = Math.max(...items.map((item) => Math.abs(Number(item.amount_cents || 0))), 1);
  box.innerHTML = items.map((item) => {
    const amount = Number(item.amount_cents || 0);
    const pct = Math.max(2, Math.abs(amount) / max * 100);
    const amountText = accountBased && amount !== 0
      ? `${amount < 0 ? '−' : '+'}${money(Math.abs(amount))}` : money(amount);
    const target = Number(current?.target_amount_cents || 0);
    const saved = Number(item.deposited_cents ?? item.balance_cents ?? 0);
    const progress = target > 0
      ? Math.max(0, Math.min(100, Number(item.progress ?? saved / target) * 100)) : 0;
    const remaining = Number(item.remaining_cents ?? Math.max(0, target - saved));
    const monthProgress = `<small class="month-balance">月末已存 ${money(saved)} · ${progress.toFixed(0)}% · 还差 ${money(remaining)}</small>`;
    return `<div class="month-row"><strong class="month-name">${esc(item.month)}</strong><span class="month-track"><i style="width:${pct}%"></i></span><strong class="month-amount${amount < 0 ? ' negative' : ''}">${amountText}</strong>${monthProgress}</div>`;
  }).join('');
}
function resetGoalForm() {
  const form = $('goal-form');
  form.reset();
  form.dataset.accountId = '';
  const nextYear = new Date();
  nextYear.setFullYear(nextYear.getFullYear() + 1);
  form.elements.target_date.value = localDate(nextYear);
  form.dataset.editId = '';
  $('form-eyebrow').textContent = '新建目标';
  $('form-title').textContent = '为下一步设个目标';
  $('save-goal').textContent = '创建目标';
  $('cancel-edit').hidden = true;
}
function editCurrentGoal() {
  if (!current || current.archived) return;
  const form = $('goal-form');
  form.dataset.editId = String(current.id);
  form.elements.name.value = current.name;
  form.elements.target_amount.value = (Number(current.target_amount_cents) / 100).toFixed(2);
  form.elements.target_date.value = current.target_date || '';
  form.elements.account_id.value = current.account_id == null ? '' : String(current.account_id);
  form.dataset.accountId = current.account_id == null ? '' : String(current.account_id);
  $('form-eyebrow').textContent = '编辑目标';
  $('form-title').textContent = '调整储蓄计划';
  $('save-goal').textContent = '保存修改';
  $('cancel-edit').hidden = false;
  form.scrollIntoView({behavior:'smooth', block:'center'});
}

$('goal-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  try {
    const payload = {name:form.elements.name.value.trim(), target_amount_cents:amountCents(form.elements.target_amount.value, '目标金额'), target_date:form.elements.target_date.value, account_id:form.elements.account_id.value || form.dataset.accountId || null};
    if (!payload.name) throw new Error('请填写目标名称');
    const id = form.dataset.editId;
    const result = await api(id ? `/api/savings-goals/${encodeURIComponent(id)}` : '/api/savings-goals', json(id ? 'PATCH' : 'POST', payload));
    resetGoalForm();
    await refreshGoals(result.goal?.id ?? id ?? current?.id);
    notify(id ? '储蓄目标已更新。' : '储蓄目标已创建。');
  } catch (error) { notify(error.message); }
});
$('cancel-edit').addEventListener('click', resetGoalForm);
$('edit-goal').addEventListener('click', editCurrentGoal);
$('complete-goal').addEventListener('click', async () => {
  if (!current || current.archived || current.completed) return;
  if (!confirm(`确定将“${current.name}”标记为已完成吗？`)) return;
  try {
    const id = current.id;
    await api(`/api/savings-goals/${encodeURIComponent(id)}/complete`, json('POST', {}));
    await refreshGoals(id);
    notify('储蓄目标已标记为完成。');
  } catch (error) { notify(error.message); }
});
$('archive-goal').addEventListener('click', async () => {
  if (!current || current.archived) return;
  if (!confirm(`确定归档“${current.name}”吗？归档后仍可查看历史记录。`)) return;
  try {
    const id = current.id;
    await api(`/api/savings-goals/${encodeURIComponent(id)}/archive`, json('POST', {}));
    await refreshGoals();
    notify('目标已归档，历史记录仍保留。');
  } catch (error) { notify(error.message); }
});
$('delete-goal').addEventListener('click', async () => {
  if (!current) return;
  if (!confirm(`确定删除“${current.name}”吗？目标和相关存入记录会一并删除，且无法恢复。`)) return;
  try {
    await api(`/api/savings-goals/${encodeURIComponent(current.id)}`, {method:'DELETE'});
    await refreshGoals();
    notify('储蓄目标已删除。');
  } catch (error) { notify(error.message); }
});
$('show-archived').addEventListener('change', () => refreshGoals().catch((error) => notify(error.message)));
$('deposit-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  if (!current || current.archived) return;
  const form = event.currentTarget;
  try {
    const payload = {amount_cents:amountCents(form.elements.amount.value, '存入金额'), date:form.elements.date.value, note:form.elements.note.value.trim()};
    if (!payload.date) throw new Error('请选择存入日期');
    const id = current.id;
    await api(`/api/savings-goals/${encodeURIComponent(id)}/deposits`, json('POST', payload));
    form.reset();
    form.elements.date.value = localDate();
    await refreshGoals(id);
    notify('存入记录已保存，目标进度已更新。');
  } catch (error) { notify(error.message); }
});

$('deposit-form').elements.date.value = localDate();
const accountSelect = $('goal-form').elements.account_id;
accountSelect.disabled = true;
accountSelect.addEventListener('change', () => {
  $('goal-form').dataset.accountId = accountSelect.value;
});
$('save-goal').disabled = true;
const nextYear = new Date();
nextYear.setFullYear(nextYear.getFullYear() + 1);
$('goal-form').elements.target_date.value = localDate(nextYear);
loadAccounts().catch((error) => notify(`账户读取失败：${error.message}`));
refreshGoals().catch((error) => {
  $('goal-list').innerHTML = '<p class="empty">目标读取失败，请刷新页面重试。</p>';
  $('empty-state').hidden = false;
  notify(error.message);
});
window.addEventListener('focus', () => {
  if (!document.hidden) refreshGoals().catch((error) => notify(error.message));
});
