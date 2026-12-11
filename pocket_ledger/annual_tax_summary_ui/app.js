const $ = id => document.getElementById(id);
const labels = {income: '收入', expense: '支出', refund: '退款', refund_pending: '待退款'};
const initial = new URLSearchParams(location.search);
$('year').value = initial.get('year') || new Date().getFullYear();
$('kind').value = initial.get('kind') || '';
let selectedCategory = initial.get('category') || '';
let categoryYear = null;
let requestNumber = 0;

function money(cents) {
  return (Number(cents || 0) / 100).toLocaleString('zh-CN', {minimumFractionDigits: 2, maximumFractionDigits: 2});
}
function cell(row, text, className = '') {
  const td = document.createElement('td');
  td.textContent = text;
  td.className = className;
  row.append(td);
  return td;
}
function emptyRow(body, columns, text) {
  const row = body.insertRow();
  const td = cell(row, text, 'empty');
  td.colSpan = columns;
}
function updateCategoryOptions(categories) {
  const available = categories.map(item => item.category);
  // 换年度后，原分类可能不存在。自动回到全部分类，避免筛选器显示一个
  // 实际不会返回结果的旧值。
  if (selectedCategory && !available.includes(selectedCategory)) selectedCategory = '';
  const options = [new Option('全部分类', ''), ...available.map(category => new Option(category, category))];
  $('category').replaceChildren(...options);
  $('category').value = selectedCategory;
}
async function fetchSummary(params) {
  const response = await fetch('/api/annual-tax-summary?' + params);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || '无法读取年度汇总');
  return data;
}
function drawSummary(data) {
  $('income').textContent = '¥' + money(data.income_cents);
  $('expenses').textContent = '¥' + money(data.expense_cents);
  $('refunds').textContent = '¥' + money(data.refunds_cents);
  $('pendingRefunds').textContent = '¥' + money(data.pending_refunds_cents);
  $('linkedRefunds').textContent = '¥' + money(data.linked_refund_cents);
  $('netExpenses').textContent = '¥' + money(data.net_expense_cents);
  const net = data.net_cents;
  $('net').textContent = '¥' + money(net);
  $('net').className = net < 0 ? 'expense' : 'income';
  $('count').textContent = data.transactions.length + ' 条';
  $('scope').textContent = data.year + ' 年 · ' + ($('category').value || '全部分类') + ' · ' + (labels[$('kind').value] || '全部收支');
  const categories = $('categoryRows');
  categories.replaceChildren();
  for (const item of data.categories) {
    const row = categories.insertRow();
    cell(row, item.category);
    cell(row, money(item.income_cents), 'amount income');
    cell(row, money(item.expense_cents), 'amount expense');
    cell(row, money(item.refund_cents), 'amount income');
    cell(row, money(item.pending_refund_cents), 'amount');
    cell(row, money(item.net_expense_cents), 'amount expense');
  }
  if (!data.categories.length) emptyRow(categories, 6, '当前筛选下暂无分类交易');
  const transactions = $('transactionRows');
  transactions.replaceChildren();
  for (const item of data.transactions) {
    const row = transactions.insertRow();
    const link = document.createElement('a');
    link.href = '/transactions/' + encodeURIComponent(item.id);
    link.textContent = '#' + item.id;
    cell(row, '').append(link);
    cell(row, item.date);
    cell(row, item.description, 'description');
    cell(row, item.category);
    cell(row, labels[item.kind] || item.kind);
    cell(row, money(Math.abs(item.amount_cents)), 'amount ' + (item.amount_cents < 0 ? 'expense' : 'income'));
  }
  if (!data.transactions.length) emptyRow(transactions, 6, '当前年度和筛选条件下暂无交易');
}
async function refresh() {
  if (!$('filters').reportValidity()) return;
  const currentRequest = ++requestNumber;
  const year = String($('year').value).padStart(4, '0');
  $('status').className = 'status';
  $('status').textContent = '正在读取年度账本…';
  $('downloadCsv').setAttribute('aria-disabled', 'true');
  try {
    if (categoryYear !== year) {
      const full = await fetchSummary(new URLSearchParams({year}));
      if (currentRequest !== requestNumber) return;
      updateCategoryOptions(full.categories);
      categoryYear = year;
    }
    const params = new URLSearchParams({year});
    if ($('category').value) params.set('category', $('category').value);
    if ($('kind').value) params.set('kind', $('kind').value);
    const data = await fetchSummary(params);
    if (currentRequest !== requestNumber) return;
    drawSummary(data);
    $('downloadCsv').href = '/annual-tax-summary.csv?' + params;
    $('downloadCsv').removeAttribute('aria-disabled');
    $('status').textContent = data.year + ' 年，共 ' + data.transactions.length + ' 条明细；拆分交易按分类分行，CSV 导出与当前筛选一致。';
    history.replaceState(null, '', '/annual-tax-summary?' + params);
  } catch (error) {
    if (currentRequest !== requestNumber) return;
    $('status').className = 'status error';
    $('status').textContent = error.message;
  }
}
$('filters').addEventListener('submit', event => {event.preventDefault(); refresh();});
$('year').addEventListener('change', refresh);
$('kind').addEventListener('change', refresh);
$('category').addEventListener('change', () => {selectedCategory = $('category').value; refresh();});
refresh();
