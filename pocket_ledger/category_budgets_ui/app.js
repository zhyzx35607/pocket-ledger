const $ = (id) => document.getElementById(id);
const month = $('month');
const form = $('budget-form');
const query = new URLSearchParams(location.search);
let noticeTimer;
let refreshVersion = 0;
let detailRequestVersion = 0;
let categories = [];
let expandedCategory = '';

function localMonth() {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`;
}
function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, (char) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
}
function money(value) {
  return `¥${Number(value || 0).toLocaleString('zh-CN', {minimumFractionDigits:2, maximumFractionDigits:2})}`;
}
function signedMoney(value) {
  const amount = Number(value || 0);
  return `${amount < 0 ? '−' : ''}${money(Math.abs(amount))}`;
}
function notify(message) {
  const box = $('message');
  box.textContent = message;
  box.hidden = false;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => { box.hidden = true; }, 2800);
}
async function api(path, options = {}) {
  const response = await fetch(path, {headers:{'Content-Type':'application/json'}, ...options});
  const body = await response.json();
  if (!response.ok) throw new Error(body.error || '请求失败');
  return body;
}
function updateMonthUrl() {
  const params = new URLSearchParams(location.search);
  params.set('month', month.value);
  history.replaceState(null, '', `${location.pathname}?${params}`);
}
function resetEdit() {
  form.reset();
  $('category').readOnly = false;
  $('form-eyebrow').textContent = '新建预算';
  $('form-title').textContent = '给分类设定月度额度';
  $('save-budget').textContent = '保存预算';
  $('cancel-edit').hidden = true;
}
function editBudget(category, amount) {
  $('category').value = category;
  $('category').readOnly = true;
  form.elements.amount.value = amount;
  $('form-eyebrow').textContent = '修改预算';
  $('form-title').textContent = `调整「${category}」月预算`;
  $('save-budget').textContent = '保存修改';
  $('cancel-edit').hidden = false;
  form.elements.amount.focus();
}
function chooseCategory(category) {
  resetEdit();
  $('category').value = category;
  form.elements.amount.focus();
  window.scrollTo({top:0, behavior:'smooth'});
}
function focusCategoryInput() {
  resetEdit();
  $('category').focus();
  window.scrollTo({top:0, behavior:'smooth'});
}
function transactionDetailMarkup(items, category, budgetSpentCents) {
  const detailCents = items.reduce((sum, item) => (
    sum + Number(item.gross_expense_cents || 0) - Number(item.refund_cents || 0)
  ), 0);
  const reconciled = detailCents === budgetSpentCents;
  const summary = `<p class="transaction-detail-summary">明细合计 ${money(detailCents / 100)} · 预算汇总 ${money(budgetSpentCents / 100)} · ${reconciled ? '一致' : '待核对'}</p>`;
  if (!items.length) {
    return `<p class="transaction-detail-empty">${esc(month.value)} · ${esc(category)}暂无交易。</p>${summary}`;
  }
  const rows = items.map((item) => {
    const expenseUrl = `/transactions/${encodeURIComponent(item.id)}`;
    const refundRows = (item.refunds || []).map((refund) => {
      const refundUrl = `/transactions/${encodeURIComponent(refund.id)}?ledger=refund`;
      const refundAmount = money(Number(refund.amount_cents || 0) / 100);
      return `<tr class="refund-row" data-refund-id="${esc(refund.id)}">
        <td>${esc(refund.date)}</td>
        <td><span class="refund-relation">关联消费 #${esc(item.id)}</span><a data-refund-detail href="${refundUrl}">#${esc(refund.id)} · ${esc(refund.description)}</a></td>
        <td class="muted">—</td>
        <td class="income">−${refundAmount}</td>
        <td class="income">−${refundAmount}</td>
      </tr>`;
    }).join('');
    return `<tr data-expense-id="${esc(item.id)}">
      <td>${esc(item.date)}</td>
      <td><a data-expense-detail href="${expenseUrl}">#${esc(item.id)} · ${esc(item.description)}</a></td>
      <td>${money(Number(item.gross_expense_cents || 0) / 100)}</td>
      <td>—</td>
      <td><strong>${money(Number(item.gross_expense_cents || 0) / 100)}</strong></td>
    </tr>${refundRows}`;
  }).join('');
  return `<div class="transaction-detail-table-wrap"><table class="transaction-detail-table">
  <thead><tr><th>日期</th><th>交易详情</th><th>分类支出</th><th>退款分配</th><th>预算贡献</th></tr></thead>
    <tbody>${rows}</tbody>
  </table></div><p class="transaction-detail-note">退款按原消费月份抵扣预算，日期显示实际到账日。</p>${summary}`;
}
function categoryDetailPanel(category) {
  return Array.from($('budgetList').querySelectorAll('[data-category-detail]'))
    .find((panel) => panel.dataset.categoryDetail === category);
}
async function loadCategoryTransactions(category) {
  const request = ++detailRequestVersion;
  const selectedMonth = month.value;
  const panel = categoryDetailPanel(category);
  if (!panel) return;
  panel.querySelector('[data-transaction-list]').innerHTML = '<p class="transaction-detail-empty">正在读取分类交易…</p>';
  try {
    const params = new URLSearchParams({month:selectedMonth, category});
    const data = await api(`/api/category-budgets/transactions?${params}`);
    if (request !== detailRequestVersion || expandedCategory !== category || month.value !== selectedMonth) return;
    const currentPanel = categoryDetailPanel(category);
    if (currentPanel) {
      const budgetCategory = categories.find((item) => item.category === category);
      const budgetSpentCents = Number(budgetCategory?.spent_cents || 0);
      currentPanel.querySelector('[data-transaction-list]').innerHTML = transactionDetailMarkup(
        data.transactions,
        category,
        budgetSpentCents,
      );
    }
  } catch (error) {
    if (request !== detailRequestVersion || expandedCategory !== category || month.value !== selectedMonth) return;
    const currentPanel = categoryDetailPanel(category);
    if (currentPanel) currentPanel.querySelector('[data-transaction-list]').innerHTML = `<p class="transaction-detail-empty error">${esc(error.message)}</p>`;
  }
}
function render(data) {
  categories = data.categories.filter((item) => item.budgeted || item.has_expense || Number(item.expenses || 0) > 0);
  if (expandedCategory && !categories.some((item) => item.category === expandedCategory)) {
    expandedCategory = '';
    detailRequestVersion++;
  }
  $('category-options').innerHTML = categories.map((item) => `<option value="${esc(item.category)}"></option>`).join('');
  const budgeted = categories.filter((item) => item.budgeted && item.active !== false);
  const totalBudget = budgeted.reduce((sum, item) => sum + Number(item.amount || 0), 0);
  const totalSpent = budgeted.reduce((sum, item) => sum + Number(item.spent || 0), 0);
  const remaining = budgeted.reduce((sum, item) => sum + Number(item.remaining || 0), 0);
  const overCount = budgeted.filter((item) => item.over_budget).length;
  $('totalBudget').textContent = money(totalBudget);
  $('totalSpent').textContent = money(totalSpent);
  $('totalRemaining').textContent = `${remaining < 0 ? '−' : ''}${money(Math.abs(remaining))}`;
  $('remainingMetric').classList.toggle('over', remaining < 0);
  $('budgetCount').textContent = `${budgeted.length} 个分类`;
  $('overCount').textContent = overCount ? `${overCount} 个分类已超支` : '尚无超支分类';
  const inactiveCount = categories.filter((item) => item.budgeted && item.active === false).length;
  $('category-count').textContent = `${categories.length} 个分类${inactiveCount ? ` · ${inactiveCount} 个预算已停用` : ''}`;

  if (!categories.length) {
    $('budgetList').innerHTML = '<div class="empty-state"><p class="empty">还没有支出分类。输入分类名称并设置本月预算，马上开始追踪。</p><button class="primary-button empty-cta" type="button" data-focus-category>输入分类并设置预算</button></div>';
    $('budgetList').querySelector('[data-focus-category]').addEventListener('click', focusCategoryInput);
    return;
  }
  $('budgetList').innerHTML = categories.map((item, index) => {
    const hasBudget = item.budgeted;
    const active = hasBudget && item.active !== false;
    const expanded = item.category === expandedCategory;
    const progress = active ? Number(item.progress || 0) : 0;
    const over = active && Boolean(item.over_budget);
    const near = active && Boolean(item.near_budget);
    const left = Number(item.remaining || 0);
    const status = !active && hasBudget ? '预算已停用 · 恢复后继续追踪' : over ? `超支 ${money(Math.abs(left))}` : near ? `接近预算 · 剩余 ${money(left)}` : `剩余 ${money(left)}`;
    const progressText = over ? `${Math.round(progress * 100)}% 已用，${status}` : `${Math.round(progress * 100)}% 已用`;
    const meter = active
      ? `<div class="progress-track" role="progressbar" aria-label="${esc(item.category)}预算使用进度" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.min(100, Math.max(0, Math.round(progress * 100)))}" aria-valuetext="${esc(progressText)}"><i class="${over?'over':near?'near':''}" style="width:${Math.min(100, Math.max(0, progress * 100))}%"></i></div>`
      : hasBudget ? '<div class="progress-track inactive-track" aria-label="预算已停用"><i></i></div>' : '<div class="progress-track empty-track"><i></i></div>';
    const actions = active
      ? `<button class="text-button" type="button" data-edit="${esc(item.category)}" data-amount="${Number(item.amount)}" aria-label="修改${esc(item.category)}预算">修改</button><button class="text-button" type="button" data-active="false" data-category="${esc(item.category)}" aria-label="停用${esc(item.category)}预算">停用</button><button class="text-button" type="button" data-delete-budget="${esc(item.category)}" aria-label="删除${esc(item.category)}预算">删除</button>`
      : hasBudget
        ? `<button class="text-button" type="button" data-edit="${esc(item.category)}" data-amount="${Number(item.amount)}" aria-label="修改${esc(item.category)}预算">修改</button><button class="text-button" type="button" data-active="true" data-category="${esc(item.category)}" aria-label="恢复${esc(item.category)}预算">恢复</button><button class="text-button" type="button" data-delete-budget="${esc(item.category)}" aria-label="删除${esc(item.category)}预算">删除</button>`
      : `<button class="text-button" type="button" data-set="${esc(item.category)}">设置预算</button>`;
    return `<article class="category-card ${over?'over':near?'near':''} ${hasBudget && !active?'inactive':''}">
      <div class="category-top"><div><h3>${esc(item.category)}</h3><span class="status ${over?'over':near?'near':''} ${hasBudget && !active?'inactive':''}">${hasBudget ? esc(status) : '尚未设置预算'}</span></div><div class="actions">${actions}</div></div>
      ${meter}
      <div class="category-values"><span>实际消费 <strong>${money(item.spent)}</strong></span>${active ? `<span>月预算 <strong>${money(item.amount)}</strong></span><span>${over ? '超支金额' : '剩余预算'} <strong class="${over?'over':''}">${signedMoney(left)}</strong></span>` : hasBudget ? `<span>停用前预算 <strong>${money(item.amount)}</strong></span>` : ''}<button class="text-button detail-toggle" type="button" data-toggle-category-transactions="${esc(item.category)}" aria-controls="category-transactions-${index}" aria-expanded="${expanded}">${expanded ? '收起分类交易 ↑' : '查看分类交易 →'}</button></div>
      <section class="category-transactions" id="category-transactions-${index}" data-category-detail="${esc(item.category)}" aria-label="${esc(month.value)} · ${esc(item.category)}交易明细" ${expanded ? '' : 'hidden'}>
        <div class="transaction-detail-heading"><h4>${esc(month.value)} · ${esc(item.category)}交易明细</h4></div>
        <div data-transaction-list aria-live="polite">${expanded ? '<p class="transaction-detail-empty">正在读取分类交易…</p>' : ''}</div>
      </section>
    </article>`;
  }).join('');
  $('budgetList').querySelectorAll('[data-toggle-category-transactions]').forEach((button) => button.addEventListener('click', () => {
    const category = button.dataset.toggleCategoryTransactions;
    expandedCategory = expandedCategory === category ? '' : category;
    detailRequestVersion++;
    render(data);
  }));
  $('budgetList').querySelectorAll('[data-edit]').forEach((button) => button.addEventListener('click', () => editBudget(button.dataset.edit, button.dataset.amount)));
  $('budgetList').querySelectorAll('[data-set]').forEach((button) => button.addEventListener('click', () => chooseCategory(button.dataset.set)));
  $('budgetList').querySelectorAll('[data-active]').forEach((button) => button.addEventListener('click', async () => {
    const active = button.dataset.active === 'true';
    const category = button.dataset.category;
    if (!active && !confirm(`停用「${category}」在 ${month.value} 的月预算？预算金额会保留，可随时恢复。`)) return;
    try {
      await api('/api/budgets/active', {method:'POST', body:JSON.stringify({month:month.value, category, active})});
      notify(active ? '预算已恢复' : '预算已停用');
      await refresh();
    } catch (error) { notify(error.message); }
  }));
  $('budgetList').querySelectorAll('[data-delete-budget]').forEach((button) => button.addEventListener('click', async () => {
    const category = button.dataset.deleteBudget;
    if (!confirm(`删除「${category}」在 ${month.value} 的月预算？此操作不可撤销。`)) return;
    try {
      await api(`/api/budgets?month=${encodeURIComponent(month.value)}&category=${encodeURIComponent(category)}`, {method:'DELETE'});
      if ($('category').readOnly && $('category').value === category) resetEdit();
      notify('预算已删除');
      await refresh();
    } catch (error) { notify(error.message); }
  }));
  if (expandedCategory) loadCategoryTransactions(expandedCategory);
}
async function refresh() {
  const version = ++refreshVersion;
  const selectedMonth = month.value;
  updateMonthUrl();
  try {
    const data = await api(`/api/category-budgets?month=${encodeURIComponent(selectedMonth)}`);
    if (version !== refreshVersion || selectedMonth !== month.value) return;
    render(data);
  } catch (error) {
    if (version !== refreshVersion || selectedMonth !== month.value) return;
    $('budgetList').innerHTML = `<p class="empty error">${esc(error.message)}</p>`;
  }
}

month.value = query.get('month') || localMonth();
month.addEventListener('change', () => { resetEdit(); refresh(); });
form.addEventListener('submit', async (event) => {
  event.preventDefault();
  const editing = $('category').readOnly;
  const values = new FormData(form);
  try {
    await api('/api/budgets', {method:'POST', body:JSON.stringify({month:month.value, category:values.get('category'), amount:Number(values.get('amount'))})});
    resetEdit();
    notify(editing ? '预算已更新' : '预算已保存');
    await refresh();
  } catch (error) { notify(error.message); }
});
$('cancel-edit').addEventListener('click', resetEdit);
$('copy-previous').addEventListener('click', async () => {
  const button = $('copy-previous');
  button.disabled = true;
  try {
    const result = await api('/api/budgets/copy', {method:'POST', body:JSON.stringify({month:month.value})});
    const copied = Number(result.copied || 0);
    const skipped = Number(result.skipped || 0);
    const followUp = copied > 0
      ? ''
      : skipped > 0
        ? '；目标月份已有预算，无需重复复制'
        : '；上月没有可复制的预算，请先在上月设置预算';
    notify(`复制完成：新增 ${copied} 项，跳过 ${skipped} 项${followUp}`);
    await refresh();
  } catch (error) {
    notify(error.message);
  } finally {
    button.disabled = false;
  }
});
refresh();
