(() => {
  const $ = (id) => document.getElementById(id);
  const monthInput = $('month');
  const calendar = $('calendar');
  const status = $('status');
  const transactions = $('transactions');
  const selectedClass = 'selected';
  const amount = (cents) => `¥${(Number(cents || 0) / 100).toFixed(2)}`;
  const escapeHtml = (value) => String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
  const localToday = () => {
    const now = new Date();
    return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
  };
  let dayRows = [];
  let selectedDate = '';

  async function request(url) {
    const response = await fetch(url, {headers: {'Accept':'application/json'}});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || '读取失败，请稍后重试。');
    return data;
  }

  function paintDays() {
    const [year, month] = monthInput.value.split('-').map(Number);
    const firstWeekday = (new Date(year, month - 1, 1).getDay() + 6) % 7;
    const count = new Date(year, month, 0).getDate();
    const byDate = new Map(dayRows.map(row => [row.date, row]));
    const maxExpense = Math.max(0, ...dayRows.map(row => Number(row.expense_cents || 0)));
    const cells = [];
    for (let index = 0; index < firstWeekday; index += 1) cells.push('<div class="blank" aria-hidden="true"></div>');
    for (let day = 1; day <= count; day += 1) {
      const date = `${monthInput.value}-${String(day).padStart(2, '0')}`;
      const row = byDate.get(date);
      const hasTransactions = row && Number(row.transaction_count || 0) > 0;
      const intensity = hasTransactions && maxExpense > 0 ? Number(row.expense_cents || 0) / maxExpense : 0;
      const background = hasTransactions && Number(row.expense_cents || 0) > 0
        ? `background:rgba(226,143,125,${(0.10 + intensity * 0.34).toFixed(2)})` : '';
      const classes = ['day', date === localToday() ? 'today' : '', date === selectedDate ? selectedClass : ''].filter(Boolean).join(' ');
      const income = Number(row?.income_cents || 0);
      cells.push(`<button class="${classes}" type="button" data-date="${date}" style="${background}" aria-label="${date}${hasTransactions ? `，支出 ${amount(row.expense_cents)}，收入 ${amount(income)}，${row.transaction_count} 笔交易` : '，无交易'}" aria-pressed="${date === selectedDate}"><span class="day-number">${day}${date === localToday() ? '<span class="today-label">今天</span>' : ''}</span>${hasTransactions ? `<span class="day-amount">−${amount(row.expense_cents)}</span>${income ? `<span class="day-income">＋${amount(income)}</span>` : ''}<span class="day-count">${row.transaction_count} 笔</span>` : ''}</button>`);
    }
    calendar.innerHTML = cells.join('');
    calendar.querySelectorAll('[data-date]').forEach(button => button.addEventListener('click', () => selectDate(button.dataset.date)));
  }

  async function selectDate(date) {
    selectedDate = date;
    paintDays();
    $('detailTitle').textContent = `${date} 交易明细`;
    $('daySummary').textContent = '';
    transactions.innerHTML = '<p class="empty">正在读取当天账目…</p>';
    try {
      const data = await request(`/api/spending-calendar/${encodeURIComponent(date)}/transactions`);
      const items = data.transactions || [];
      const expense = Number(data.expense_cents ?? dayRows.find(row => row.date === date)?.expense_cents ?? 0);
      const income = Number(data.income_cents ?? dayRows.find(row => row.date === date)?.income_cents ?? 0);
      $('daySummary').textContent = `支出 ${amount(expense)} · 收入 ${amount(income)} · ${items.length} 笔`;
      if (!items.length) {
        transactions.innerHTML = '<p class="empty">这一天没有交易。</p>';
        return;
      }
      transactions.innerHTML = items.map(item => {
        const cents = Math.abs(Number(item.amount_cents ?? item.signed_amount_cents ?? 0));
        const isIncome = item.kind === 'income' || item.is_expense === false || Number(item.signed_amount_cents || 0) > 0;
        const isRefund = item.kind === 'refund';
        const label = isRefund ? '退款' : (isIncome ? '收入' : '支出');
        const signed = isIncome || isRefund ? '+' : '−';
        const description = item.description ?? item.merchant ?? '未命名交易';
        const extra = item.refund_cents ? `<div class="refund-note">累计退款 ${amount(item.refund_cents)} · 实际支出 ${amount(item.net_expense_cents)}</div>` : '';
        const id = encodeURIComponent(item.id);
        return `<article class="transaction"><div class="transaction-main"><a class="transaction-title transaction-link" href="/transactions/${id}">${escapeHtml(description)}</a><div class="transaction-meta">${escapeHtml(item.category || '未分类')} · ${label}</div>${extra}</div><a class="transaction-amount ${isIncome || isRefund ? 'income' : 'expense'} transaction-link" href="/transactions/${id}">${signed}${amount(cents)}</a></article>`;
      }).join('');
    } catch (error) {
      transactions.innerHTML = `<p class="empty">${escapeHtml(error.message)}</p>`;
    }
  }

  async function loadMonth() {
    if (!/^\d{4}-\d{2}$/.test(monthInput.value)) return;
    status.textContent = '';
    calendar.innerHTML = '<p class="empty">正在读取月历…</p>';
    $('downloadCsv').href = `/spending-calendar.csv?month=${encodeURIComponent(monthInput.value)}`;
    try {
      const data = await request(`/api/spending-calendar?month=${encodeURIComponent(monthInput.value)}`);
      dayRows = data.days || [];
      const summary = data.summary || {};
      $('monthIncome').textContent = amount(summary.cashflow?.income_cents ?? dayRows.reduce((sum, day) => sum + Number(day.income_cents || 0), 0));
      $('monthExpenses').textContent = amount(summary.cashflow?.expense_cents ?? dayRows.reduce((sum, day) => sum + Number(day.expense_cents || 0), 0));
      $('monthCount').textContent = `${summary.transaction_count ?? dayRows.reduce((sum, day) => sum + Number(day.transaction_count || 0), 0)} 笔`;
      selectedDate = selectedDate.startsWith(`${monthInput.value}-`) ? selectedDate : '';
      paintDays();
      if (selectedDate) await selectDate(selectedDate);
      else {
        $('detailTitle').textContent = '选择一个日期';
        $('daySummary').textContent = '';
        transactions.innerHTML = '<p class="empty">点击月历中的日期查看当天账目。</p>';
      }
    } catch (error) {
      dayRows = [];
      paintDays();
      status.textContent = error.message;
    }
  }

  function shiftMonth(delta) {
    const [year, month] = monthInput.value.split('-').map(Number);
    const shifted = new Date(year, month - 1 + delta, 1);
    monthInput.value = `${shifted.getFullYear()}-${String(shifted.getMonth() + 1).padStart(2, '0')}`;
    loadMonth();
  }

  monthInput.value = localToday().slice(0, 7);
  monthInput.addEventListener('change', loadMonth);
  $('previousMonth').addEventListener('click', () => shiftMonth(-1));
  $('nextMonth').addEventListener('click', () => shiftMonth(1));
  $('thisMonth').addEventListener('click', () => { monthInput.value = localToday().slice(0, 7); loadMonth(); });
  loadMonth();
})();
