const $ = id => document.getElementById(id);
let comparisonRequest = 0;
let transactionRequest = 0;
let activeCategory = '';

function money(cents, currency = 'CNY') {
  const amount = (Number(cents || 0) / 100).toLocaleString('zh-CN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  return currency === 'CNY' ? amount : currency + ' ' + amount;
}

function currencyMoney(cents, currency) {
  return (currency === 'CNY' ? '¥' : '') + money(cents, currency);
}

function signedMoney(cents, currency) {
  const amount = Number(cents || 0);
  return (amount > 0 ? '+' : amount < 0 ? '−' : '') + currencyMoney(Math.abs(amount), currency);
}

function renderCurrencies(currencies, currency) {
  const select = $('currency');
  select.replaceChildren();
  for (const code of [...new Set(['CNY', ...currencies, currency])].sort()) {
    const option = document.createElement('option');
    option.value = code;
    option.textContent = code === 'CNY' ? 'CNY · 人民币' : code === 'USD' ? 'USD · 美元' : code;
    select.append(option);
  }
  select.value = currency;
}

function cell(row, text, className = '') {
  const td = row.insertCell();
  td.textContent = text;
  td.className = className;
  return td;
}

function emptyRow(body, columns, text) {
  const row = body.insertRow();
  const td = cell(row, text, 'empty');
  td.colSpan = columns;
}

async function getJson(path, params) {
  const response = await fetch(path + '?' + params);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || '无法读取月度分类对比');
  return data;
}

function renderComparison(data) {
  const currency = data.currency;
  renderCurrencies(data.currencies, currency);
  $('baseTotalLabel').textContent = data.base_month + ' 分类净支出';
  $('comparisonTotalLabel').textContent = data.month + ' 分类净支出';
  $('baseTotal').textContent = currencyMoney(data.base_total_cents, currency);
  $('comparisonTotal').textContent = currencyMoney(data.total_cents, currency);
  $('totalDelta').textContent = signedMoney(data.delta_cents, currency);
  $('totalDelta').className = data.delta_cents > 0 ? 'expense' : data.delta_cents < 0 ? 'income' : '';
  $('baseAmountHeader').textContent = '基准月（' + currency + '）';
  $('comparisonAmountHeader').textContent = '对比月（' + currency + '）';
  $('deltaAmountHeader').textContent = '净支出差额（' + currency + '）';

  const results = $('comparisonResults');
  results.replaceChildren();
  for (const item of data.categories) {
    const row = results.insertRow();
    row.dataset.category = item.category;
    row.tabIndex = 0;
    row.setAttribute('aria-label', item.category + '，查看交易明细');
    if (item.category === activeCategory) row.classList.add('selected');
    cell(row, item.category, 'category-name');
    cell(row, money(item.base_cents, currency), 'amount');
    cell(row, money(item.current_cents, currency), 'amount');
    cell(row, signedMoney(item.delta_cents, currency), 'amount ' + (item.delta_cents > 0 ? 'expense' : item.delta_cents < 0 ? 'income' : ''));
    cell(row, item.change_percent === null ? '—' : (item.change_percent > 0 ? '+' : '') + Number(item.change_percent).toFixed(1) + '%', 'amount muted');
  }
  if (!data.categories.length) emptyRow(results, 5, '这两个月暂无分类消费');
}

function transactionLink(id) {
  const link = document.createElement('a');
  link.href = '/transactions/' + encodeURIComponent(id);
  link.textContent = '#' + id;
  return link;
}

function addExpenseRow(body, item, currency) {
  const itemCurrency = item.currency || currency;
  const row = body.insertRow();
  const idCell = cell(row, '');
  idCell.append(transactionLink(item.id));
  cell(row, item.date);
  const description = cell(row, item.description, 'description');
  if (item.note) {
    const note = document.createElement('small');
    note.className = 'transaction-note';
    note.textContent = '备注：' + item.note;
    description.append(note);
  }
  cell(row, money(item.gross_expense_cents, itemCurrency), 'amount');
  cell(row, money(item.refund_cents, itemCurrency), 'amount income');
  cell(row, money(item.amount_cents, itemCurrency), 'amount expense');

  for (const refund of item.refunds || []) {
    const refundRow = body.insertRow();
    refundRow.className = 'refund-row';
    const refundId = cell(refundRow, '');
    refundId.append(transactionLink(refund.id));
    cell(refundRow, refund.date);
    cell(refundRow, '到账退款（关联原消费 #' + item.id + '）· ' + refund.description, 'description');
    cell(refundRow, '—', 'amount muted');
    cell(refundRow, money(refund.amount_cents, refund.currency || itemCurrency), 'amount income');
    cell(refundRow, '—', 'amount muted');
  }
}

function renderMonthTransactions(container, month, items, currency) {
  const section = document.createElement('section');
  section.className = 'month-transactions';
  const heading = document.createElement('h3');
  heading.textContent = month;
  section.append(heading);
  if (!items.length) {
    const empty = document.createElement('p');
    empty.className = 'empty-state';
    empty.textContent = '该月此分类暂无交易';
    section.append(empty);
    container.append(section);
    return;
  }

  const wrap = document.createElement('div');
  wrap.className = 'table-wrap';
  const table = document.createElement('table');
  table.innerHTML = '<thead><tr><th>编号</th><th>日期</th><th>摘要</th><th class="amount">支出</th><th class="amount">退款</th><th class="amount">净支出</th></tr></thead>';
  for (const header of table.querySelectorAll('th.amount')) {
    header.textContent += '（' + currency + '）';
  }
  const body = document.createElement('tbody');
  for (const item of items) addExpenseRow(body, item, currency);
  table.append(body);
  wrap.append(table);
  section.append(wrap);
  container.append(section);
}

async function showCategory(category) {
  const baseMonth = $('baseMonth').value;
  const comparisonMonth = $('comparisonMonth').value;
  const currency = $('currency').value;
  if (!baseMonth || !comparisonMonth) return;
  activeCategory = category;
  for (const row of $('comparisonResults').querySelectorAll('[data-category]')) {
    row.classList.toggle('selected', row.dataset.category === category);
  }
  const request = ++transactionRequest;
  $('selectedCategory').textContent = category + ' · ' + currency + ' · ' + baseMonth + ' 与 ' + comparisonMonth;
  $('categoryTransactions').replaceChildren();
  const loading = document.createElement('p');
  loading.className = 'empty-state';
  loading.textContent = '正在读取分类明细…';
  $('categoryTransactions').append(loading);
  try {
    const params = new URLSearchParams({base_month: baseMonth, month: comparisonMonth, category, currency});
    const data = await getJson('/api/month-category-comparison/transactions', params);
    if (request !== transactionRequest) return;
    const container = $('categoryTransactions');
    container.replaceChildren();
    renderMonthTransactions(container, data.base_month, data.base_transactions, currency);
    renderMonthTransactions(container, data.month, data.comparison_transactions, currency);
  } catch (error) {
    if (request !== transactionRequest) return;
    $('categoryTransactions').replaceChildren();
    const message = document.createElement('p');
    message.className = 'empty-state error';
    message.textContent = error.message;
    $('categoryTransactions').append(message);
  }
}

async function compare() {
  if (!$('comparisonForm').reportValidity()) return;
  const request = ++comparisonRequest;
  ++transactionRequest;
  activeCategory = '';
  $('status').className = 'status';
  $('status').textContent = '正在读取账本…';
  $('baseTotal').textContent = '—';
  $('comparisonTotal').textContent = '—';
  $('totalDelta').textContent = '—';
  $('totalDelta').className = '';
  $('comparisonResults').replaceChildren();
  emptyRow($('comparisonResults'), 5, '正在读取分类消费…');
  $('categoryTransactions').replaceChildren();
  $('selectedCategory').textContent = '选择上方分类查看两个月的明细';
  const empty = document.createElement('p');
  empty.className = 'empty-state';
  empty.textContent = '点击分类名称，查看原始支出及其退款记录。';
  $('categoryTransactions').append(empty);
  const params = new URLSearchParams({month: $('comparisonMonth').value, base_month: $('baseMonth').value, currency: $('currency').value});
  try {
    const data = await getJson('/api/month-category-comparison', params);
    if (request !== comparisonRequest) return;
    renderComparison(data);
    $('status').textContent = '仅比较 ' + data.currency + '，不合并不同币种；按净支出差额降序排列，增加优先；退款按原消费月份抵扣一次。点击分类名称查看两月明细。';
    params.set('currency', data.currency);
    history.replaceState(null, '', '/month-category-comparison?' + params);
  } catch (error) {
    if (request !== comparisonRequest) return;
    $('status').className = 'status error';
    $('status').textContent = error.message;
  }
}

$('comparisonForm').addEventListener('submit', event => {
  event.preventDefault();
  compare();
});
$('currency').addEventListener('change', compare);
$('comparisonResults').addEventListener('click', event => {
  const row = event.target.closest('[data-category]');
  if (row) showCategory(row.dataset.category);
});
$('comparisonResults').addEventListener('keydown', event => {
  if (event.key !== 'Enter' && event.key !== ' ') return;
  const row = event.target.closest('[data-category]');
  if (!row) return;
  event.preventDefault();
  showCategory(row.dataset.category);
});
const initialCurrency = (new URLSearchParams(location.search).get('currency') || 'CNY').trim().toUpperCase() || 'CNY';
renderCurrencies([], initialCurrency);
compare();
