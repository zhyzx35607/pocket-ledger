(() => {
  const moneyFormatter = new Intl.NumberFormat('zh-CN', {
    style: 'currency', currency: 'CNY', maximumFractionDigits: 2,
  });
  const monthInput = document.querySelector('#month');
  const transactionBody = document.querySelector('#transactions-body');
  const categoryList = document.querySelector('#categories');
  const notice = document.querySelector('#notice');
  const linkDialog = document.createElement('dialog');
  linkDialog.innerHTML = `
    <div class="dialog-inner">
      <div class="dialog-heading">
        <div><p class="eyebrow">退款关联</p><h2>选择原购物支出</h2><p id="dialog-refund-copy"></p></div>
        <button class="close-button" type="button" aria-label="关闭">×</button>
      </div>
      <label class="sr-only" for="candidate-search">搜索支出记录</label>
      <input id="candidate-search" class="candidate-search" type="search" placeholder="搜索说明、分类或日期">
      <div class="candidate-list" id="candidate-list" aria-live="polite"></div>
    </div>`;
  document.body.append(linkDialog);

  let transactions = [];
  let noticeTimer;
  let candidateTimer;
  let candidateRequestId = 0;
  let selectedRefund;
  const byId = () => new Map(transactions.map((item) => [String(item.id), item]));

  function node(tag, className, text) {
    const item = document.createElement(tag);
    if (className) item.className = className;
    if (text !== undefined && text !== null) item.textContent = String(text);
    return item;
  }

  function cents(value) {
    const number = Number(value);
    return Number.isFinite(number) ? Math.round(number) : 0;
  }

  function formatMoney(value) {
    return moneyFormatter.format(cents(value) / 100);
  }

  function kindName(kind) {
    return ({ income: '普通收入', expense: '支出', refund: '退款到账' })[kind] || '交易';
  }

  async function api(path, options = {}) {
    const response = await fetch(path, {
      ...options,
      headers: { ...(options.body ? { 'Content-Type': 'application/json' } : {}), ...options.headers },
    });
    const contentType = response.headers.get('content-type') || '';
    let result = null;
    if (contentType.includes('application/json')) result = await response.json();
    else result = await response.text();
    if (!response.ok) {
      const reason = result && typeof result === 'object' ? result.error || result.message : result;
      throw new Error(reason || `请求失败（${response.status}）`);
    }
    return result;
  }

  function showNotice(message, isError = false) {
    notice.textContent = message;
    notice.classList.toggle('error', isError);
    notice.hidden = false;
    clearTimeout(noticeTimer);
    noticeTimer = setTimeout(() => { notice.hidden = true; }, 3600);
  }

  function refundTotals() {
    const totals = new Map();
    for (const transaction of transactions) {
      if (transaction.kind !== 'refund' || transaction.linked_expense_id == null) continue;
      const expenseId = String(transaction.linked_expense_id);
      totals.set(expenseId, (totals.get(expenseId) || 0) + cents(transaction.amount_cents));
    }
    return totals;
  }

  function renderSummary(summary) {
    const cashflow = summary.cashflow || {};
    const consumption = summary.consumption || {};
    document.querySelector('#ordinary-income').textContent = formatMoney(cashflow.income_cents);
    document.querySelector('#cash-refunds').textContent = formatMoney(cashflow.refund_cents);
    document.querySelector('#cash-expenses').textContent = formatMoney(cashflow.expense_cents);
    document.querySelector('#cash-net').textContent = formatMoney(cashflow.net_cents);
    document.querySelector('#gross-expense').textContent = formatMoney(consumption.gross_expense_cents);
    document.querySelector('#linked-refunds').textContent = formatMoney(consumption.refund_cents);
    document.querySelector('#net-expense').textContent = formatMoney(consumption.net_expense_cents);

    const categories = Array.isArray(summary.categories) ? summary.categories : [];
    categoryList.replaceChildren();
    if (!categories.length) {
      categoryList.append(node('p', 'muted', '本月没有消费记录。'));
      return;
    }
    const largest = Math.max(...categories.map((item) => cents(item.net_expense_cents)), 1);
    for (const category of categories) {
      const row = node('div', 'category-row');
      row.append(node('span', 'category-name', category.category || '未分类'));
      const values = node('span', 'category-values');
      values.append(node('span', '', '总额 '), node('b', '', formatMoney(category.gross_expense_cents)));
      values.append(node('span', 'refund-value', ` − ${formatMoney(category.refund_cents)}`));
      values.append(node('span', '', '实际 '), node('b', '', formatMoney(category.net_expense_cents)));
      const bar = node('div', 'category-bar');
      const fill = node('i');
      fill.style.width = `${Math.max(0, cents(category.net_expense_cents)) / largest * 100}%`;
      bar.append(fill);
      row.append(values, bar);
      categoryList.append(row);
    }
  }

  function relationForRefund(refund, transactionMap) {
    if (refund.linked_expense_id == null) return null;
    return transactionMap.get(String(refund.linked_expense_id)) || null;
  }

  function renderTransactions() {
    const kindFilter = document.querySelector('#kind-filter').value;
    const transactionMap = byId();
    const totals = refundTotals();
    const rows = transactions
      .filter((transaction) => kindFilter === 'all' || transaction.kind === kindFilter)
      .slice()
      .sort((left, right) => String(right.date).localeCompare(String(left.date)) || String(right.id).localeCompare(String(left.id)));
    transactionBody.replaceChildren();
    document.querySelector('#empty-note').hidden = transactions.length > 0;
    if (!rows.length) {
      const empty = node('tr');
      empty.append(node('td', 'empty-cell', kindFilter === 'all' ? '还没有交易记录。' : '没有符合筛选条件的记录。'));
      empty.firstChild.colSpan = 5;
      transactionBody.append(empty);
      return;
    }
    for (const transaction of rows) {
      const row = node('tr');
      row.append(node('td', '', transaction.date || ''));

      const title = node('td');
      const detailLink = node('a', 'transaction-title transaction-detail-link', transaction.description || '未命名交易');
      const detailUrl = `/transactions/${encodeURIComponent(transaction.id)}${transaction.kind === 'refund' ? '?ledger=refund' : ''}`;
      detailLink.href = detailUrl;
      detailLink.setAttribute('aria-label', `查看“${transaction.description || '未命名交易'}”详情`);
      title.append(detailLink);
      title.append(node('span', `kind-label ${transaction.kind || ''}`, kindName(transaction.kind)));
      row.append(title);
      row.append(node('td', '', transaction.category || '未分类'));

      const amountCell = node('td', transaction.kind === 'refund' ? 'amount-refund' : transaction.kind === 'income' ? 'amount-income' : '');
      amountCell.textContent = `${transaction.kind === 'income' ? '+' : transaction.kind === 'refund' ? '+' : '−'} ${formatMoney(transaction.amount_cents)}`;
      row.append(amountCell);

      const relation = node('td');
      if (transaction.kind === 'refund') {
        const expense = relationForRefund(transaction, transactionMap);
        if (expense) {
          const totalRefunded = totals.get(String(expense.id)) || 0;
          const actual = Math.max(0, cents(expense.amount_cents) - totalRefunded);
          const expenseLink = node('a', 'relation-detail expense-detail-link', `原支出 ${expense.date} · ${expense.category || '未分类'} · 查看详情 →`);
          expenseLink.href = `/transactions/${encodeURIComponent(expense.id)}`;
          relation.append(node('span', 'relation-detail', `退款到账 ${transaction.date}`), expenseLink);
          relation.append(node('strong', 'relation-detail', `原额 ${formatMoney(expense.amount_cents)} · 累计退款 ${formatMoney(totalRefunded)} · 实际支出 ${formatMoney(actual)}`));
          const change = node('button', 'link-button', '更换原支出');
          change.type = 'button';
          change.addEventListener('click', () => openLinkDialog(transaction));
          const unlink = node('button', 'unlink-button', '解除关联');
          unlink.type = 'button';
          unlink.addEventListener('click', () => unlinkRefund(transaction));
          relation.append(change, unlink);
        } else {
          relation.append(node('span', 'relation-detail', '尚未关联原支出'));
          const link = node('button', 'link-button', '搜索并关联原支出 →');
          link.type = 'button';
          link.addEventListener('click', () => openLinkDialog(transaction));
          relation.append(link);
        }
      } else if (transaction.kind === 'expense') {
        const totalRefunded = totals.get(String(transaction.id)) || 0;
        const actual = Math.max(0, cents(transaction.amount_cents) - totalRefunded);
        if (totalRefunded) {
          relation.append(node('span', 'relation-detail', `原额 ${formatMoney(transaction.amount_cents)} · 累计退款 ${formatMoney(totalRefunded)}`));
          relation.append(node('strong', 'relation-detail', `实际支出 ${formatMoney(actual)}`));
        } else {
          relation.append(node('span', 'relation-detail', '暂无关联退款'));
        }
      } else {
        relation.append(node('span', 'relation-detail', '—'));
      }
      row.append(relation);
      transactionBody.append(row);
    }
  }

  async function refresh() {
    const month = monthInput.value;
    try {
      const [transactionResult, summaryResult] = await Promise.all([
        api('/api/transactions'),
        api(`/api/summary?month=${encodeURIComponent(month)}`),
      ]);
      transactions = Array.isArray(transactionResult) ? transactionResult : transactionResult.transactions || [];
      const summary = summaryResult.summary || summaryResult;
      renderSummary(summary);
      renderTransactions();
    } catch (error) {
      showNotice(`读取账本失败：${error.message}`, true);
      transactionBody.replaceChildren();
      const row = node('tr');
      const message = node('td', 'empty-cell', '无法读取账本，请确认服务正在运行后重试。');
      message.colSpan = 5;
      row.append(message);
      transactionBody.append(row);
    }
  }

  function openLinkDialog(refund) {
    selectedRefund = refund;
    document.querySelector('#dialog-refund-copy').textContent = `${refund.date} 到账 ${formatMoney(refund.amount_cents)} · 搜索一笔原购物支出。`;
    const search = document.querySelector('#candidate-search');
    search.value = '';
    linkDialog.showModal();
    search.focus();
    loadCandidates('');
  }

  async function loadCandidates(query) {
    const requestId = ++candidateRequestId;
    const refundId = String(selectedRefund.id);
    const list = document.querySelector('#candidate-list');
    list.replaceChildren(node('p', 'dialog-message', '正在搜索支出记录…'));
    try {
      const result = await api(`/api/candidates?refund_id=${encodeURIComponent(refundId)}&q=${encodeURIComponent(query)}`);
      if (requestId !== candidateRequestId || String(selectedRefund?.id) !== refundId || !linkDialog.open) return;
      const candidates = Array.isArray(result) ? result : result.candidates || [];
      list.replaceChildren();
      if (!candidates.length) {
        list.append(node('p', 'dialog-message', '没有找到匹配的支出。'));
        return;
      }
      const totals = refundTotals();
      for (const candidate of candidates) {
        const id = String(candidate.id);
        const alreadyRefunded = cents(candidate.linked_refund_cents ?? candidate.refunded_cents ?? totals.get(id) ?? 0);
        const remainingCents = candidate.available_remaining_cents
          ?? candidate.remaining_cents
          ?? cents(candidate.amount_cents) - alreadyRefunded;
        const remaining = cents(remainingCents);
        const row = node('div', 'candidate');
        const detail = node('div');
        detail.append(node('strong', '', `${candidate.date || ''} · ${candidate.description || '未命名支出'}`));
        detail.append(node('p', '', `${candidate.category || '未分类'} · 原额 ${formatMoney(candidate.amount_cents)} · 累计退款 ${formatMoney(alreadyRefunded)} · 本笔可关联额度 ${formatMoney(remaining)}`));
        const choose = node('button', 'primary-button', '关联');
        choose.type = 'button';
        choose.disabled = candidate.can_link_refund == null
          ? remaining < cents(selectedRefund.amount_cents)
          : !candidate.can_link_refund;
        choose.title = choose.disabled ? '退款金额超过这笔支出的剩余金额' : '';
        choose.addEventListener('click', () => linkRefund(candidate, choose));
        row.append(detail, choose);
        list.append(row);
      }
    } catch (error) {
      if (requestId !== candidateRequestId || String(selectedRefund?.id) !== refundId || !linkDialog.open) return;
      list.replaceChildren(node('p', 'dialog-message', `搜索失败：${error.message}`));
    }
  }

  async function linkRefund(expense, button) {
    const refund = selectedRefund;
    button.disabled = true;
    button.textContent = '正在关联…';
    try {
      await api('/api/refund-links', {
        method: 'POST',
        body: JSON.stringify({ refund_id: refund.id, expense_id: expense.id }),
      });
      if (String(selectedRefund?.id) === String(refund.id) && linkDialog.open) linkDialog.close();
      showNotice('已关联原支出，统计已更新。');
      await refresh();
    } catch (error) {
      button.disabled = false;
      button.textContent = '关联';
      showNotice(`关联失败：${error.message}`, true);
    }
  }

  async function unlinkRefund(refund) {
    try {
      await api(`/api/refund-links?refund_id=${encodeURIComponent(refund.id)}`, { method: 'DELETE' });
      showNotice('已解除退款关联，统计已更新。');
      await refresh();
    } catch (error) {
      showNotice(`解除关联失败：${error.message}`, true);
    }
  }

  document.querySelector('.close-button').addEventListener('click', () => linkDialog.close());
  linkDialog.addEventListener('click', (event) => {
    if (event.target === linkDialog) linkDialog.close();
  });
  document.querySelector('#candidate-search').addEventListener('input', (event) => {
    clearTimeout(candidateTimer);
    const query = event.target.value.trim();
    candidateTimer = setTimeout(() => loadCandidates(query), 180);
  });
  document.querySelector('#kind-filter').addEventListener('change', renderTransactions);
  monthInput.addEventListener('change', refresh);

  document.querySelector('#csv-file').addEventListener('change', async (event) => {
    const file = event.target.files && event.target.files[0];
    if (!file) return;
    document.querySelector('#csv-text').value = await file.text();
  });
  document.querySelector('#import-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const csv = document.querySelector('#csv-text').value.trim();
    if (!csv) {
      showNotice('请先选择 CSV 文件或粘贴账单内容。', true);
      return;
    }
    const submit = event.currentTarget.querySelector('button[type="submit"]');
    submit.disabled = true;
    try {
      const result = await api('/api/import', { method: 'POST', body: JSON.stringify({ csv }) });
      const imported = result && typeof result === 'object' ? result.imported : null;
      showNotice(imported == null ? '账单导入完成。' : `已导入 ${imported} 笔交易。`);
      const currentLedger = await api('/api/transactions');
      const rows = Array.isArray(currentLedger) ? currentLedger : currentLedger.transactions || [];
      const latest = rows.reduce((month, item) => String(item.date || '').slice(0, 7) > month
        ? String(item.date).slice(0, 7) : month, '');
      if (latest) monthInput.value = latest;
      await refresh();
    } catch (error) {
      showNotice(`导入失败：${error.message}`, true);
    } finally {
      submit.disabled = false;
    }
  });

  const currentMonth = new Date();
  monthInput.value = `${currentMonth.getFullYear()}-${String(currentMonth.getMonth() + 1).padStart(2, '0')}`;
  refresh();
})();
