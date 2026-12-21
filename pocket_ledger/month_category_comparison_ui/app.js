const $ = id => document.getElementById(id);
let comparisonRequest = 0;
let transactionRequest = 0;
let activeCategory = '';
let activeComparison = null;

function money(cents) {
  return (Number(cents || 0) / 100).toLocaleString('zh-CN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

function currencyMoney(cents, currency) {
  const prefix = currency === 'CNY' ? '¥' : currency ? currency + ' ' : '';
  return prefix + money(cents);
}

function signedMoney(cents, currency) {
  const amount = Number(cents || 0);
  return (amount > 0 ? '+' : amount < 0 ? '−' : '') + currencyMoney(Math.abs(amount), currency);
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
  const unit = data.currency === 'CNY' ? '元' : data.currency;
  const unitLabel = unit ? '（' + unit + '）' : '';
  $('baseTotalLabel').textContent = data.base_month + ' 分类净支出';
  $('comparisonTotalLabel').textContent = data.month + ' 分类净支出';
  $('baseTotal').textContent = currencyMoney(data.base_total_cents, data.currency);
  $('comparisonTotal').textContent = currencyMoney(data.total_cents, data.currency);
  $('totalDelta').textContent = signedMoney(data.delta_cents, data.currency);
  $('totalDelta').className = data.delta_cents > 0 ? 'expense' : data.delta_cents < 0 ? 'income' : '';
  $('baseColumnLabel').textContent = data.base_month + ' 基准' + unitLabel;
  $('comparisonColumnLabel').textContent = data.month + ' 对比' + unitLabel;

  let change = '与基准月持平';
  if (data.delta_cents !== 0) {
    change = data.delta_cents > 0 ? '较基准月增加' : '较基准月减少';
    if (data.base_total_cents) {
      change += ' ' + Math.abs(data.delta_cents * 100 / data.base_total_cents).toFixed(1) + '%';
    } else {
      change = '较基准月新增支出';
    }
  }
  $('totalChange').textContent = change;

  const currentMonths = new Map();
  if (data.base_as_of_date) currentMonths.set(data.base_month, data.base_as_of_date);
  if (data.as_of_date) currentMonths.set(data.month, data.as_of_date);
  $('periodStatus').textContent = currentMonths.size
    ? Array.from(currentMonths, ([month, asOfDate]) => month + ' 数据读取截至 ' + asOfDate + '（自然月尚未结束）。').join(' ')
    : '按所选自然月全部已记账记录统计。';
  const increases = data.categories.filter(item => item.delta_cents > 0).slice(0, 3);
  $('increaseSummary').textContent = increases.length
    ? '主要增支分类（按差额取前三项）为' + increases.map(item => item.category + ' ' + signedMoney(item.delta_cents, data.currency)).join('、') + '。'
    : '所选月份各分类净支出均未增加。';
  $('comparisonSummary').hidden = false;

  const results = $('comparisonResults');
  results.replaceChildren();
  for (const item of data.categories) {
    const row = results.insertRow();
    row.dataset.category = item.category;
    row.tabIndex = 0;
    row.setAttribute('aria-label', item.category + '，查看交易明细');
    if (item.category === activeCategory) row.classList.add('selected');
    cell(row, item.category, 'category-name');
    cell(row, money(item.base_cents), 'amount');
    cell(row, money(item.current_cents), 'amount');
    cell(row, signedMoney(item.delta_cents, data.currency), 'amount ' + (item.delta_cents > 0 ? 'expense' : item.delta_cents < 0 ? 'income' : ''));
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

function addExpenseRow(body, item) {
  const row = body.insertRow();
  const idCell = cell(row, '');
  idCell.append(transactionLink(item.id));
  cell(row, item.date);
  cell(row, item.description, 'description');
  cell(row, money(item.gross_expense_cents), 'amount');
  cell(row, money(item.refund_cents), 'amount income');
  cell(row, money(item.amount_cents), 'amount expense');

  for (const refund of item.refunds || []) {
    const refundRow = body.insertRow();
    refundRow.className = 'refund-row';
    const refundId = cell(refundRow, '');
    refundId.append(transactionLink(refund.id));
    cell(refundRow, refund.date);
    cell(refundRow, '到账退款（关联原消费 #' + item.id + '）· ' + refund.description, 'description');
    cell(refundRow, '—', 'amount muted');
    cell(refundRow, money(refund.amount_cents), 'amount income');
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
  const unit = currency === 'CNY' ? '元' : currency;
  const unitLabel = unit ? '（' + unit + '）' : '';
  const head = table.createTHead().insertRow();
  for (const label of ['编号', '日期', '摘要', '支出' + unitLabel, '退款' + unitLabel, '净支出' + unitLabel]) {
    const th = document.createElement('th');
    th.textContent = label;
    if (head.cells.length >= 3) th.className = 'amount';
    head.append(th);
  }
  const body = document.createElement('tbody');
  for (const item of items) addExpenseRow(body, item);
  table.append(body);
  wrap.append(table);
  section.append(wrap);
  container.append(section);
}

async function showCategory(category) {
  if (!activeComparison) return;
  const {base_month: baseMonth, month: comparisonMonth, currency} = activeComparison;
  activeCategory = category;
  for (const row of $('comparisonResults').querySelectorAll('[data-category]')) {
    row.classList.toggle('selected', row.dataset.category === category);
  }
  const request = ++transactionRequest;
  $('selectedCategory').textContent = category + ' · ' + baseMonth + ' 与 ' + comparisonMonth;
  $('categoryTransactions').replaceChildren();
  const loading = document.createElement('p');
  loading.className = 'empty-state';
  loading.textContent = '正在读取分类明细…';
  $('categoryTransactions').append(loading);
  try {
    const params = new URLSearchParams({base_month: baseMonth, month: comparisonMonth, category});
    const data = await getJson('/api/month-category-comparison/transactions', params);
    if (request !== transactionRequest) return;
    const container = $('categoryTransactions');
    container.replaceChildren();
    renderMonthTransactions(container, data.base_month, data.base_transactions, data.base_transactions[0]?.currency || currency);
    renderMonthTransactions(container, data.month, data.comparison_transactions, data.comparison_transactions[0]?.currency || currency);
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
  activeComparison = null;
  $('status').className = 'status';
  $('status').textContent = '正在读取账本…';
  $('baseTotalLabel').textContent = $('baseMonth').value + ' 分类净支出';
  $('comparisonTotalLabel').textContent = $('comparisonMonth').value + ' 分类净支出';
  $('baseTotal').textContent = '—';
  $('comparisonTotal').textContent = '—';
  $('totalDelta').textContent = '—';
  $('totalDelta').className = '';
  $('totalChange').textContent = '';
  $('comparisonSummary').hidden = true;
  $('comparisonResults').replaceChildren();
  $('comparisonResults').setAttribute('aria-busy', 'true');
  emptyRow($('comparisonResults'), 5, '正在读取分类对比…');
  $('categoryTransactions').replaceChildren();
  $('selectedCategory').textContent = '选择上方分类查看两个月的明细';
  const empty = document.createElement('p');
  empty.className = 'empty-state';
  empty.textContent = '点击分类名称，查看原始支出及其退款记录。';
  $('categoryTransactions').append(empty);
  const params = new URLSearchParams({month: $('comparisonMonth').value, base_month: $('baseMonth').value});
  try {
    const data = await getJson('/api/month-category-comparison', params);
    if (request !== comparisonRequest) return;
    activeComparison = data;
    renderComparison(data);
    $('status').textContent = '差额为对比月减基准月，正数表示净支出增加。点击分类名称查看两月明细。';
    history.replaceState(null, '', '/month-category-comparison?' + params);
  } catch (error) {
    if (request !== comparisonRequest) return;
    $('status').className = 'status error';
    $('status').textContent = error.message;
    $('comparisonResults').replaceChildren();
    emptyRow($('comparisonResults'), 5, '请检查所选月份后重新比较。');
  } finally {
    if (request === comparisonRequest) $('comparisonResults').setAttribute('aria-busy', 'false');
  }
}

$('comparisonForm').addEventListener('submit', event => {
  event.preventDefault();
  compare();
});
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
compare();
