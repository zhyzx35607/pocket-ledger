const $ = id => document.getElementById(id);
let comparisonRequest = 0;
let transactionRequest = 0;
let activeCategory = '';

function money(cents) {
  return (Number(cents || 0) / 100).toLocaleString('zh-CN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

function signedMoney(cents) {
  const amount = Number(cents || 0);
  return (amount > 0 ? '+' : amount < 0 ? '−' : '') + '¥' + money(Math.abs(amount));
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

function periodName(period) {
  return period === 'full_month' ? '完整月份' : '截至同期';
}

function rangeLabel(startDate, endDate) {
  return startDate + ' 至 ' + endDate;
}

function clearResults(message) {
  $('comparisonResults').replaceChildren();
  if (message) emptyRow($('comparisonResults'), 5, message);
  $('baseTotalLabel').textContent = '基准区间分类净支出';
  $('comparisonTotalLabel').textContent = '对比区间分类净支出';
  $('baseTotal').textContent = '—';
  $('comparisonTotal').textContent = '—';
  $('totalDelta').textContent = '—';
  $('totalDelta').className = '';
  $('baseColumnLabel').textContent = '基准区间（元）';
  $('comparisonColumnLabel').textContent = '对比区间（元）';
  $('rangeSummary').textContent = '';
}

async function getJson(path, params) {
  const response = await fetch(path + '?' + params);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || '无法读取月度分类对比');
  return data;
}

function renderComparison(data) {
  const baseRange = rangeLabel(data.base_start_date, data.base_end_date);
  const comparisonRange = rangeLabel(data.start_date, data.end_date);
  const mode = periodName(data.period);
  $('baseTotalLabel').textContent = '基准区间 · ' + mode;
  $('comparisonTotalLabel').textContent = '对比区间 · ' + mode;
  $('baseTotal').textContent = '¥' + money(data.base_total_cents);
  $('comparisonTotal').textContent = '¥' + money(data.total_cents);
  $('totalDelta').textContent = signedMoney(data.delta_cents);
  $('totalDelta').className = data.delta_cents > 0 ? 'expense' : data.delta_cents < 0 ? 'income' : '';
  $('baseColumnLabel').textContent = '基准区间（元）';
  $('comparisonColumnLabel').textContent = '对比区间（元）';
  $('rangeSummary').textContent = mode + '：基准 ' + baseRange + '；对比 ' + comparisonRange + '。按净支出差额降序排列，增加优先。';

  const results = $('comparisonResults');
  results.replaceChildren();
  const categories = [...data.categories].sort((left, right) =>
    Number(right.delta_cents) - Number(left.delta_cents) ||
    String(left.category).localeCompare(String(right.category), 'zh-CN')
  );
  for (const item of categories) {
    const row = results.insertRow();
    row.dataset.category = item.category;
    if (item.category === activeCategory) row.classList.add('selected');
    const categoryCell = cell(row, '', 'category-name');
    const categoryButton = document.createElement('button');
    categoryButton.type = 'button';
    categoryButton.className = 'category-button';
    categoryButton.dataset.category = item.category;
    categoryButton.textContent = item.category;
    categoryButton.setAttribute('aria-label', item.category + '，查看交易明细');
    categoryCell.append(categoryButton);
    cell(row, money(item.base_cents), 'amount');
    cell(row, money(item.current_cents), 'amount');
    cell(row, signedMoney(item.delta_cents), 'amount ' + (item.delta_cents > 0 ? 'expense' : item.delta_cents < 0 ? 'income' : ''));
    cell(row, item.change_percent === null ? '新增支出' : (item.change_percent > 0 ? '+' : '') + Number(item.change_percent).toFixed(1) + '%', 'amount muted');
  }
  if (!data.categories.length) emptyRow(results, 5, '所选比较区间暂无分类消费');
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

function renderMonthTransactions(container, label, items) {
  const section = document.createElement('section');
  section.className = 'month-transactions';
  const heading = document.createElement('h3');
  heading.textContent = label;
  section.append(heading);
  if (!items.length) {
    const empty = document.createElement('p');
    empty.className = 'empty-state';
    empty.textContent = '该区间此分类暂无交易';
    section.append(empty);
    container.append(section);
    return;
  }

  const wrap = document.createElement('div');
  wrap.className = 'table-wrap';
  const table = document.createElement('table');
  table.innerHTML = '<thead><tr><th>编号</th><th>日期</th><th>摘要</th><th class="amount">支出（元）</th><th class="amount">退款（元）</th><th class="amount">净支出（元）</th></tr></thead>';
  const body = document.createElement('tbody');
  for (const item of items) addExpenseRow(body, item);
  table.append(body);
  wrap.append(table);
  section.append(wrap);
  container.append(section);
}

async function showCategory(category) {
  const baseMonth = $('baseMonth').value;
  const comparisonMonth = $('comparisonMonth').value;
  const period = $('period').value;
  const asOf = $('asOf').value;
  if (!baseMonth || !comparisonMonth || !asOf) return;
  activeCategory = category;
  for (const row of $('comparisonResults').querySelectorAll('[data-category]')) {
    row.classList.toggle('selected', row.dataset.category === category);
  }
  const request = ++transactionRequest;
  $('selectedCategory').textContent = category + ' · 正在读取所选比较范围';
  $('categoryTransactions').replaceChildren();
  const loading = document.createElement('p');
  loading.className = 'empty-state';
  loading.textContent = '正在读取分类明细…';
  $('categoryTransactions').append(loading);
  try {
    const params = new URLSearchParams({base_month: baseMonth, month: comparisonMonth, category, period, as_of: asOf});
    const data = await getJson('/api/month-category-comparison/transactions', params);
    if (request !== transactionRequest) return;
    const container = $('categoryTransactions');
    container.replaceChildren();
    const mode = periodName(data.period);
    const baseRange = rangeLabel(data.base_start_date, data.base_end_date);
    const comparisonRange = rangeLabel(data.start_date, data.end_date);
    $('selectedCategory').textContent = category + ' · ' + mode;
    renderMonthTransactions(container, '基准区间（' + baseRange + '）', data.base_transactions);
    renderMonthTransactions(container, '对比区间（' + comparisonRange + '）', data.comparison_transactions);
  } catch (error) {
    if (request !== transactionRequest) return;
    activeCategory = '';
    for (const row of $('comparisonResults').querySelectorAll('[data-category]')) {
      row.classList.remove('selected');
    }
    $('selectedCategory').textContent = category + ' · 明细读取失败';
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
  clearResults('正在读取比较结果…');
  $('categoryTransactions').replaceChildren();
  $('selectedCategory').textContent = '选择上方分类查看比较区间明细';
  const empty = document.createElement('p');
  empty.className = 'empty-state';
  empty.textContent = '点击分类名称，查看原始支出及其退款记录。';
  $('categoryTransactions').append(empty);
  const params = new URLSearchParams({
    month: $('comparisonMonth').value,
    base_month: $('baseMonth').value,
    period: $('period').value,
    as_of: $('asOf').value,
  });
  try {
    const data = await getJson('/api/month-category-comparison', params);
    if (request !== comparisonRequest) return;
    renderComparison(data);
    $('status').textContent = '已按' + periodName(data.period) + '比较；退款按原消费月份抵扣一次。';
    history.replaceState(null, '', '/month-category-comparison?' + params);
  } catch (error) {
    if (request !== comparisonRequest) return;
    clearResults('读取失败，请调整条件后重新比较。');
    $('status').className = 'status error';
    $('status').textContent = error.message;
  }
}

function invalidateResults() {
  ++comparisonRequest;
  ++transactionRequest;
  activeCategory = '';
  clearResults('条件已更改，请重新比较。');
  $('categoryTransactions').replaceChildren();
  const empty = document.createElement('p');
  empty.className = 'empty-state';
  empty.textContent = '条件已更改，请重新比较后查看分类明细。';
  $('categoryTransactions').append(empty);
  $('selectedCategory').textContent = '选择上方分类查看比较区间明细';
  $('status').className = 'status';
  $('status').textContent = '条件已更改，请重新比较。';
}

$('comparisonForm').addEventListener('submit', event => {
  event.preventDefault();
  compare();
});
$('comparisonForm').addEventListener('input', invalidateResults);
$('comparisonResults').addEventListener('click', event => {
  const button = event.target.closest('button[data-category]');
  if (button) showCategory(button.dataset.category);
});
compare();
