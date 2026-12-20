const $ = id => document.getElementById(id);
let comparisonRequest = 0;
let transactionRequest = 0;
let activeCategory = '';
let activeCurrency = '';

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, char => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  })[char]);
}

function currencyAmount(cents, currency) {
  const amount = Number(cents || 0) / 100;
  const sign = amount < 0 ? '−' : '';
  const formatted = Math.abs(amount).toLocaleString('zh-CN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  return `${sign}${escapeHtml(currency)} ${formatted}`;
}

function signedCurrencyAmount(cents, currency) {
  const amount = Number(cents || 0);
  const sign = amount > 0 ? '+' : amount < 0 ? '−' : '';
  return `${sign}${currencyAmount(Math.abs(amount), currency)}`;
}

function moneyClass(cents) {
  return Number(cents || 0) > 0 ? 'expense' : Number(cents || 0) < 0 ? 'income' : '';
}

async function getJson(path, params) {
  const response = await fetch(`${path}?${params}`);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || '无法读取月度分类对比');
  return data;
}

function comparisonParams(baseMonth, comparisonMonth, category = '', currency = '') {
  const params = new URLSearchParams(location.search);
  params.set('base_month', baseMonth);
  params.set('month', comparisonMonth);
  if (category && currency) {
    params.set('category', category);
    params.set('currency', currency);
  } else {
    params.delete('category');
    params.delete('currency');
  }
  return params;
}

function updateUrl(baseMonth, comparisonMonth, category = '', currency = '', mode = 'replace') {
  const params = comparisonParams(baseMonth, comparisonMonth, category, currency);
  const url = `${location.pathname}?${params}`;
  if (mode === 'push') history.pushState(null, '', url);
  else history.replaceState(null, '', url);
}

function renderSummaries(currencies, baseMonth, comparisonMonth) {
  const container = $('currencySummaries');
  if (!currencies.length) {
    container.innerHTML = '<p class="empty-state">这两个月暂无分类消费。</p>';
    return;
  }
  container.innerHTML = currencies.map(item => {
    const currency = escapeHtml(item.currency);
    const deltaClass = moneyClass(item.delta_cents);
    return `<section class="currency-summary" aria-label="${currency} 月度净支出汇总">
      <h3>币种：${currency}</h3>
      <div class="cards">
        <article class="card"><span>${escapeHtml(baseMonth)} 分类净支出</span><strong>${currencyAmount(item.base_cents, item.currency)}</strong></article>
        <article class="card"><span>${escapeHtml(comparisonMonth)} 分类净支出</span><strong>${currencyAmount(item.current_cents, item.currency)}</strong></article>
        <article class="card"><span>净支出差额（对比 − 基准）</span><strong class="${deltaClass}">${signedCurrencyAmount(item.delta_cents, item.currency)}</strong></article>
      </div>
    </section>`;
  }).join('');
}

function renderCategoryTable(item, baseMonth, comparisonMonth) {
  const currency = escapeHtml(item.currency);
  const rows = (item.categories || []).map(category => {
    const selected = category.category === activeCategory && item.currency === activeCurrency;
    const change = category.change_percent === null || category.change_percent === undefined
      ? '—'
      : `${Number(category.change_percent) > 0 ? '+' : ''}${Number(category.change_percent).toFixed(1)}%`;
    return `<tr data-category="${escapeHtml(category.category)}" data-currency="${currency}" tabindex="0" role="button" aria-label="${escapeHtml(category.category)}，${currency}，查看交易明细" class="${selected ? 'selected' : ''}">
      <td class="category-name">${escapeHtml(category.category)}</td>
      <td class="amount">${currencyAmount(category.base_cents, item.currency)}</td>
      <td class="amount">${currencyAmount(category.current_cents, item.currency)}</td>
      <td class="amount ${moneyClass(category.delta_cents)}">${signedCurrencyAmount(category.delta_cents, item.currency)}</td>
      <td class="amount muted">${change}</td>
    </tr>`;
  }).join('');
  const content = rows || '<tr><td class="empty" colspan="5">这两个月此币种暂无分类消费</td></tr>';
  return `<section class="currency-results" aria-label="${currency} 分类对比">
    <h3>币种：${currency}</h3>
    <div class="table-wrap"><table>
      <thead><tr><th>分类</th><th class="amount">${escapeHtml(baseMonth)}（${currency}）</th><th class="amount">${escapeHtml(comparisonMonth)}（${currency}）</th><th class="amount">净支出差额</th><th class="amount">变化率</th></tr></thead>
      <tbody>${content}</tbody>
    </table></div>
  </section>`;
}

function renderComparison(data) {
  const currencies = data.currencies || [];
  renderSummaries(currencies, data.base_month, data.month);
  $('comparisonResults').innerHTML = currencies.length
    ? currencies.map(item => renderCategoryTable(item, data.base_month, data.month)).join('')
    : '<p class="empty-state">这两个月暂无分类消费。</p>';
}

function transactionLink(id, isRefund = false) {
  const href = `/transactions/${encodeURIComponent(id)}${isRefund ? '?ledger=refund' : ''}`;
  return `<a href="${href}">#${escapeHtml(id)}</a>`;
}

function transactionNote(note) {
  return note ? `<small class="transaction-note">备注：${escapeHtml(note)}</small>` : '';
}

function renderExpenseRows(items, currency) {
  return items.map(item => {
    const expense = `<tr>
      <td>${transactionLink(item.id)}</td>
      <td>${escapeHtml(item.date)}</td>
      <td class="description">${escapeHtml(item.description)}${transactionNote(item.note)}</td>
      <td class="amount">${currencyAmount(item.gross_expense_cents, currency)}</td>
      <td class="amount income">${currencyAmount(item.refund_cents, currency)}</td>
      <td class="amount expense">${currencyAmount(item.amount_cents, currency)}</td>
    </tr>`;
    const refunds = (item.refunds || []).map(refund => `<tr class="refund-row">
      <td>${transactionLink(refund.id, true)}</td>
      <td>${escapeHtml(refund.date)}</td>
      <td class="description">到账退款（关联原消费 ${transactionLink(item.id)}）· ${escapeHtml(refund.description)}${transactionNote(refund.note)}</td>
      <td class="amount muted">—</td>
      <td class="amount income">${currencyAmount(refund.amount_cents, currency)}</td>
      <td class="amount muted">—</td>
    </tr>`).join('');
    return expense + refunds;
  }).join('');
}

function renderMonthTransactions(container, month, items, currency, totalCents) {
  const total = totalCents ?? items.reduce((sum, item) => sum + Number(item.amount_cents || 0), 0);
  const rows = items.length ? renderExpenseRows(items, currency) : '<tr><td class="empty" colspan="6">该月此分类暂无交易</td></tr>';
  container.insertAdjacentHTML('beforeend', `<section class="month-transactions">
    <h3>${escapeHtml(month)} <span class="muted">· 净支出 ${currencyAmount(total, currency)}</span></h3>
    <div class="table-wrap"><table>
      <thead><tr><th>编号</th><th>日期</th><th>摘要</th><th class="amount">分类支出</th><th class="amount">退款</th><th class="amount">净支出</th></tr></thead>
      <tbody>${rows}</tbody>
    </table></div>
  </section>`);
}

function shellQuote(value) {
  return `'${String(value).replace(/'/g, `'\\''`)}'`;
}

function showCliCommand(baseMonth, comparisonMonth, category, currency) {
  const command = `pocket-ledger transaction compare-months --months ${shellQuote(baseMonth)} ${shellQuote(comparisonMonth)} --category ${shellQuote(category)} --currency ${shellQuote(currency)}`;
  $('cliQuery').innerHTML = `<code class="cli-command">${escapeHtml(command)}</code><button class="cli-copy" type="button" data-copy-command="${escapeHtml(command)}">复制命令</button>`;
}

async function showCategory(category, currency, historyMode = 'push') {
  const baseMonth = $('baseMonth').value;
  const comparisonMonth = $('comparisonMonth').value;
  if (!baseMonth || !comparisonMonth || !category || !currency) return;
  activeCategory = category;
  activeCurrency = currency;
  for (const row of $('comparisonResults').querySelectorAll('[data-category]')) {
    row.classList.toggle('selected', row.dataset.category === category && row.dataset.currency === currency);
  }
  updateUrl(baseMonth, comparisonMonth, category, currency, historyMode);
  const request = ++transactionRequest;
  $('detailPanel').hidden = false;
  $('selectedCategory').textContent = `${category} · ${currency} · ${baseMonth} 与 ${comparisonMonth}`;
  showCliCommand(baseMonth, comparisonMonth, category, currency);
  $('categoryTransactions').innerHTML = '<p class="empty-state">正在读取分类明细…</p>';
  try {
    const params = new URLSearchParams({base_month: baseMonth, month: comparisonMonth, category, currency});
    const data = await getJson('/api/month-category-comparison/transactions', params);
    if (request !== transactionRequest || activeCategory !== category || activeCurrency !== currency) return;
    const container = $('categoryTransactions');
    container.replaceChildren();
    renderMonthTransactions(container, data.base_month, data.base_transactions || [], currency, data.base_total_cents);
    renderMonthTransactions(container, data.month, data.comparison_transactions || [], currency, data.comparison_total_cents);
  } catch (error) {
    if (request !== transactionRequest) return;
    $('categoryTransactions').innerHTML = `<p class="empty-state error">${escapeHtml(error.message)}</p>`;
  }
}

async function compare({historyMode = 'replace', restoreDetail = false} = {}) {
  if (!$('comparisonForm').reportValidity()) return;
  const baseMonth = $('baseMonth').value;
  const comparisonMonth = $('comparisonMonth').value;
  const paramsFromUrl = new URLSearchParams(location.search);
  const categoryFromUrl = restoreDetail ? paramsFromUrl.get('category') || '' : '';
  const currencyFromUrl = restoreDetail ? paramsFromUrl.get('currency') || '' : '';
  const request = ++comparisonRequest;
  ++transactionRequest;
  activeCategory = '';
  activeCurrency = '';
  $('detailPanel').hidden = true;
  $('status').className = 'status';
  $('status').textContent = '正在读取账本…';
  if (historyMode) updateUrl(baseMonth, comparisonMonth, '', '', historyMode);
  const params = new URLSearchParams({month: comparisonMonth, base_month: baseMonth});
  try {
    const data = await getJson('/api/month-category-comparison', params);
    if (request !== comparisonRequest) return;
    renderComparison(data);
    $('status').textContent = '按币种分别比较，币种间不换算；分类按净支出差额降序排列，增加优先。点击分类查看两月明细。';
    if (categoryFromUrl && currencyFromUrl) {
      const hasCategory = (data.currencies || []).some(item => item.currency === currencyFromUrl && (item.categories || []).some(category => category.category === categoryFromUrl));
      if (hasCategory) await showCategory(categoryFromUrl, currencyFromUrl, 'replace');
    }
  } catch (error) {
    if (request !== comparisonRequest) return;
    $('currencySummaries').replaceChildren();
    $('comparisonResults').innerHTML = `<p class="empty-state error">${escapeHtml(error.message)}</p>`;
    $('status').className = 'status error';
    $('status').textContent = error.message;
  }
}

$('comparisonForm').addEventListener('submit', event => {
  event.preventDefault();
  compare({historyMode: 'push'});
});

$('comparisonResults').addEventListener('click', event => {
  const row = event.target.closest('[data-category]');
  if (row) showCategory(row.dataset.category, row.dataset.currency);
});

$('comparisonResults').addEventListener('keydown', event => {
  if (event.key !== 'Enter' && event.key !== ' ') return;
  const row = event.target.closest('[data-category]');
  if (!row) return;
  event.preventDefault();
  showCategory(row.dataset.category, row.dataset.currency);
});

$('closeDetails').addEventListener('click', () => {
  ++transactionRequest;
  activeCategory = '';
  activeCurrency = '';
  $('detailPanel').hidden = true;
  for (const row of $('comparisonResults').querySelectorAll('[data-category]')) row.classList.remove('selected');
  updateUrl($('baseMonth').value, $('comparisonMonth').value);
});

$('cliQuery').addEventListener('click', async event => {
  const button = event.target.closest('[data-copy-command]');
  if (!button) return;
  try {
    await navigator.clipboard.writeText(button.dataset.copyCommand);
    button.textContent = '已复制';
    setTimeout(() => { if (button.isConnected) button.textContent = '复制命令'; }, 1800);
  } catch (error) {
    $('status').className = 'status error';
    $('status').textContent = '复制失败，请手动选中命令复制。';
  }
});

window.addEventListener('popstate', () => {
  const params = new URLSearchParams(location.search);
  $('baseMonth').value = params.get('base_month') || initialBaseMonth;
  $('comparisonMonth').value = params.get('month') || initialComparisonMonth;
  compare({historyMode: '', restoreDetail: true});
});

const initialBaseMonth = $('baseMonth').value;
const initialComparisonMonth = $('comparisonMonth').value;
const initialParams = new URLSearchParams(location.search);
if (initialParams.has('base_month')) $('baseMonth').value = initialParams.get('base_month');
if (initialParams.has('month')) $('comparisonMonth').value = initialParams.get('month');
compare({historyMode: 'replace', restoreDetail: true});
