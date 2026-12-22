const $ = id => document.getElementById(id);
let comparisonRequest = 0;
let transactionRequest = 0;
let activeCategory = '';
let activeCurrency = '';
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

function currencyUnit(currency) {
  return currency === 'CNY' ? '元' : currency;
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

function sortedCategories(categories) {
  const results = [...categories];
  if ($('sortOrder').value === 'category') {
    return results.sort((left, right) => left.category.localeCompare(right.category, 'zh-CN'));
  }
  return results.sort((left, right) =>
    right.delta_cents - left.delta_cents || left.category.localeCompare(right.category, 'zh-CN'));
}

function renderCurrencySections(data) {
  const container = $('currencySections');
  container.replaceChildren();
  const currencies = data.currencies || [];
  if (!currencies.length) {
    const empty = document.createElement('p');
    empty.className = 'empty-state';
    empty.textContent = '所选月份暂无分类净支出';
    container.append(empty);
    return;
  }

  for (const item of currencies) {
    const section = document.createElement('section');
    section.className = 'currency-section';
    section.dataset.currency = item.currency;

    const heading = document.createElement('h3');
    heading.textContent = item.currency + ' 分类净支出';
    section.append(heading);

    const cards = document.createElement('div');
    cards.className = 'currency-cards';
    const change = item.delta_cents === 0
      ? '与基准月持平'
      : item.base_total_cents === 0
        ? '较基准月新增支出'
        : (item.delta_cents > 0 ? '较基准月增加 ' : '较基准月减少 ')
          + Math.abs(item.delta_cents * 100 / item.base_total_cents).toFixed(1) + '%';
    const cardValues = [
      [data.base_month + ' 分类净支出', currencyMoney(item.base_total_cents, item.currency), ''],
      [data.month + ' 分类净支出', currencyMoney(item.total_cents, item.currency), ''],
      ['净支出差额（对比月 − 基准月）', signedMoney(item.delta_cents, item.currency),
        item.delta_cents > 0 ? 'expense' : item.delta_cents < 0 ? 'income' : '', change],
    ];
    for (const [label, amount, className, note = ''] of cardValues) {
      const card = document.createElement('article');
      card.className = 'card';
      const labelNode = document.createElement('span');
      labelNode.textContent = label;
      const amountNode = document.createElement('strong');
      amountNode.textContent = amount;
      if (className) amountNode.className = className;
      card.append(labelNode, amountNode);
      if (note) {
        const noteNode = document.createElement('small');
        noteNode.textContent = note;
        card.append(noteNode);
      }
      cards.append(card);
    }
    section.append(cards);

    const wrap = document.createElement('div');
    wrap.className = 'table-wrap';
    const table = document.createElement('table');
    const unitLabel = '（' + currencyUnit(item.currency) + '）';
    const header = table.createTHead().insertRow();
    for (const label of [
      '分类', data.base_month + ' 基准' + unitLabel, data.month + ' 对比' + unitLabel,
      '差额（对比 − 基准）', '变化率（相对基准月）',
    ]) {
      const th = document.createElement('th');
      th.textContent = label;
      if (header.cells.length > 0) th.className = 'amount';
      header.append(th);
    }
    const body = document.createElement('tbody');
    for (const category of sortedCategories(item.categories || [])) {
      const row = body.insertRow();
      row.dataset.currency = item.currency;
      row.dataset.category = category.category;
      row.tabIndex = 0;
      row.setAttribute('aria-label', item.currency + ' ' + category.category + '，查看交易明细');
      if (item.currency === activeCurrency && category.category === activeCategory) {
        row.classList.add('selected');
      }
      const categoryLink = document.createElement('a');
      const categoryParams = new URLSearchParams({
        base_month: data.base_month, month: data.month, category: category.category, currency: item.currency,
      });
      categoryLink.href = '/month-category-comparison?' + categoryParams + '#transactionsTitle';
      categoryLink.textContent = category.category;
      cell(row, '', 'category-name').append(categoryLink);
      cell(row, money(category.base_cents), 'amount');
      cell(row, money(category.current_cents), 'amount');
      cell(row, signedMoney(category.delta_cents, item.currency),
        'amount ' + (category.delta_cents > 0 ? 'expense' : category.delta_cents < 0 ? 'income' : ''));
      const changeText = category.change_percent === null
        ? category.delta_cents > 0 ? '新增支出' : '—'
        : (category.change_percent > 0 ? '+' : '') + Number(category.change_percent).toFixed(1) + '%';
      cell(row, changeText, 'amount muted');
    }
    if (!(item.categories || []).length) emptyRow(body, 5, '这两个月暂无分类消费');
    table.append(body);
    wrap.append(table);
    section.append(wrap);
    container.append(section);
  }
}

function renderComparison(data) {
  const currentMonths = new Map();
  if (data.base_as_of_date) currentMonths.set(data.base_month, data.base_as_of_date);
  if (data.as_of_date) currentMonths.set(data.month, data.as_of_date);
  $('periodStatus').textContent = currentMonths.size
    ? Array.from(currentMonths, ([month, asOfDate]) => month + ' 数据读取截至 ' + asOfDate + '（自然月尚未结束）。').join(' ')
    : '按所选自然月全部已记账记录统计。';

  const increasesByCurrency = (data.currencies || []).map(item => {
    const increases = (item.categories || [])
      .filter(category => category.delta_cents > 0)
      .sort((left, right) => right.delta_cents - left.delta_cents
        || left.category.localeCompare(right.category, 'zh-CN'))
      .slice(0, 3);
    return increases.length
      ? item.currency + '：' + increases.map(category => category.category + ' '
        + signedMoney(category.delta_cents, item.currency)).join('、')
      : '';
  }).filter(Boolean);
  $('increaseSummary').textContent = increasesByCurrency.length
    ? '各币种主要增支分类（按差额取前三项）：' + increasesByCurrency.join('；') + '。'
    : '所选月份各分类净支出均未增加。';
  $('comparisonSummary').hidden = false;
  renderCurrencySections(data);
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

function renderMonthTransactions(container, month, items, currency, role) {
  const section = document.createElement('section');
  section.className = 'month-transactions';
  const roleLabel = document.createElement('p');
  roleLabel.className = 'month-role';
  roleLabel.textContent = role;
  const heading = document.createElement('h3');
  heading.textContent = month;
  section.append(roleLabel, heading);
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
  const unitLabel = '（' + currencyUnit(currency) + '）';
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

async function showCategory(currency, category) {
  if (!activeComparison) return;
  const {base_month: baseMonth, month: comparisonMonth} = activeComparison;
  activeCategory = category;
  activeCurrency = currency;
  const params = new URLSearchParams({base_month: baseMonth, month: comparisonMonth, category, currency});
  history.replaceState(null, '', '/month-category-comparison?' + params + '#transactionsTitle');
  for (const row of $('currencySections').querySelectorAll('[data-category]')) {
    row.classList.toggle('selected', row.dataset.currency === currency && row.dataset.category === category);
  }
  const request = ++transactionRequest;
  $('selectedCategory').textContent = currency + ' ' + category + ' · ' + baseMonth + ' 与 ' + comparisonMonth;
  $('categoryTransactions').replaceChildren();
  const loading = document.createElement('p');
  loading.className = 'empty-state';
  loading.textContent = '正在读取分类明细…';
  $('categoryTransactions').append(loading);
  try {
    const data = await getJson('/api/month-category-comparison/transactions', params);
    if (request !== transactionRequest) return;
    const container = $('categoryTransactions');
    container.replaceChildren();
    renderMonthTransactions(container, data.base_month, data.base_transactions, currency, '基准月份');
    renderMonthTransactions(container, data.month, data.comparison_transactions, currency, '对比月份');
  } catch (error) {
    if (request !== transactionRequest) return;
    $('categoryTransactions').replaceChildren();
    const message = document.createElement('p');
    message.className = 'empty-state error';
    message.textContent = error.message;
    $('categoryTransactions').append(message);
  }
}

async function compare(selection = null) {
  if (!$('comparisonForm').reportValidity()) return;
  const request = ++comparisonRequest;
  ++transactionRequest;
  activeCategory = '';
  activeCurrency = '';
  activeComparison = null;
  $('status').className = 'status';
  $('status').textContent = '正在读取账本…';
  $('comparisonSummary').hidden = true;
  $('currencySections').replaceChildren();
  $('currencySections').setAttribute('aria-busy', 'true');
  const loading = document.createElement('p');
  loading.className = 'empty-state';
  loading.textContent = '正在读取分类对比…';
  $('currencySections').append(loading);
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
    if (selection && (data.currencies || []).some(item => item.currency === selection.currency
      && (item.categories || []).some(category => category.category === selection.category))) {
      showCategory(selection.currency, selection.category);
    }
  } catch (error) {
    if (request !== comparisonRequest) return;
    $('status').className = 'status error';
    $('status').textContent = error.message;
    $('currencySections').replaceChildren();
    const message = document.createElement('p');
    message.className = 'empty-state';
    message.textContent = '请检查所选月份后重新比较。';
    $('currencySections').append(message);
  } finally {
    if (request === comparisonRequest) $('currencySections').setAttribute('aria-busy', 'false');
  }
}

$('comparisonForm').addEventListener('submit', event => {
  event.preventDefault();
  compare();
});
$('sortOrder').addEventListener('change', () => {
  if (activeComparison) renderCurrencySections(activeComparison);
});
$('currencySections').addEventListener('click', event => {
  const row = event.target.closest('[data-category]');
  if (!row || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  showCategory(row.dataset.currency, row.dataset.category);
});
$('currencySections').addEventListener('keydown', event => {
  if (event.key !== 'Enter' && event.key !== ' ') return;
  if (event.target.closest('a')) return;
  const row = event.target.closest('[data-category]');
  if (!row) return;
  event.preventDefault();
  showCategory(row.dataset.currency, row.dataset.category);
});
const initialParams = new URLSearchParams(location.search);
compare({category: initialParams.get('category'), currency: initialParams.get('currency')});
