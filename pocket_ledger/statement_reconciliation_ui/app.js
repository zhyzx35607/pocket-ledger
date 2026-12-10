(() => {
  const $ = (id) => document.getElementById(id);
  const state = { file: null, csvText: '', headers: [], encoding: 'utf-8', session: null, categories: [] };
  const mappings = {
    date: $('map-date'), amount: $('map-amount'), description: $('map-description'), category: $('map-category'),
  };
  let noticeTimer;

  function notice(message, error = false) {
    const box = $('message');
    box.textContent = message;
    box.classList.toggle('error', error);
    box.hidden = false;
    clearTimeout(noticeTimer);
    noticeTimer = setTimeout(() => { box.hidden = true; }, 4200);
  }

  async function api(path, payload) {
    const response = await fetch(path, {
      method: payload === undefined ? 'GET' : 'POST',
      headers: payload === undefined ? {} : { 'Content-Type': 'application/json' },
      body: payload === undefined ? undefined : JSON.stringify(payload),
    });
    let data = {};
    try { data = await response.json(); } catch (_) { /* Keep the API error below readable. */ }
    if (!response.ok) throw new Error(data.error || '请求失败，请稍后重试。');
    return data;
  }

  function html(value) {
    return String(value ?? '').replace(/[&<>"']/g, (character) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    })[character]);
  }

  function unwrapSession(data) {
    return data.session || data.reconciliation || data;
  }

  function renderAccounts(accounts) {
    const select = $('account');
    select.replaceChildren(new Option('请选择账户', ''));
    accounts.forEach((account) => select.add(new Option(account.name, account.id)));
    if (accounts.length === 1) select.value = String(accounts[0].id);
  }

  function detectEncoding(bytes, requested) {
    if (requested && requested !== 'auto') return requested;
    if (bytes[0] === 0xff && bytes[1] === 0xfe) return 'utf-16le';
    if (bytes[0] === 0xfe && bytes[1] === 0xff) return 'utf-16be';
    const sample = bytes.subarray(0, Math.min(bytes.length, 8192));
    let evenNuls = 0;
    let oddNuls = 0;
    for (let index = 0; index < sample.length; index += 1) {
      if (sample[index] === 0) {
        if (index % 2) oddNuls += 1;
        else evenNuls += 1;
      }
    }
    if (sample.length >= 4 && oddNuls > sample.length / 8) return 'utf-16le';
    if (sample.length >= 4 && evenNuls > sample.length / 8) return 'utf-16be';
    try { new TextDecoder('utf-8', { fatal: true }).decode(bytes); return 'utf-8'; }
    catch (_) { return 'gb18030'; }
  }

  function firstRow(text) {
    const clean = text.replace(/^\uFEFF/, '');
    const sample = clean.slice(0, 8192).split(/[\r\n]/, 1)[0] || '';
    const delimiters = [',', '\t', ';'];
    let delimiter = ',';
    let maximum = -1;
    for (const candidate of delimiters) {
      let quoted = false;
      let count = 0;
      for (let index = 0; index < sample.length; index += 1) {
        if (sample[index] === '"') {
          if (quoted && sample[index + 1] === '"') index += 1;
          else quoted = !quoted;
        } else if (!quoted && sample[index] === candidate) count += 1;
      }
      if (count > maximum) { maximum = count; delimiter = candidate; }
    }
    const cells = [];
    let cell = '';
    let quoted = false;
    for (let index = 0; index < clean.length; index += 1) {
      const character = clean[index];
      if (character === '"') {
        if (quoted && clean[index + 1] === '"') { cell += '"'; index += 1; }
        else quoted = !quoted;
      } else if (!quoted && character === delimiter) {
        cells.push(cell.trim()); cell = '';
      } else if (!quoted && (character === '\n' || character === '\r')) {
        if (character === '\r' && clean[index + 1] === '\n') index += 1;
        cells.push(cell.trim());
        break;
      } else cell += character;
    }
    if (cell || !cells.length) cells.push(cell.trim());
    return cells;
  }

  function suggestedHeader(field) {
    const patterns = {
      date: /日期|时间|date|time|交易日/i,
      amount: /金额|amount|收支|支出金额|收入金额|交易额/i,
      description: /交易对方|商户|收款方|付款方|摘要|说明|描述|对方|merchant|description|payee/i,
      category: /分类|category/i,
    };
    return state.headers.find((header) => patterns[field].test(header)) || '';
  }

  function fillMappingOptions() {
    Object.entries(mappings).forEach(([field, select]) => {
      select.replaceChildren();
      if (field === 'category') select.add(new Option('不指定分类', ''));
      state.headers.forEach((header, index) => select.add(new Option(header || `第 ${index + 1} 列`, header)));
      const suggested = suggestedHeader(field);
      if ([...select.options].some((option) => option.value === suggested)) select.value = suggested;
      else if (field !== 'category' && select.options.length) select.selectedIndex = 0;
    });
  }

  async function readFile(file) {
    const bytes = new Uint8Array(await file.arrayBuffer());
    const encoding = detectEncoding(bytes, $('encoding').value);
    let text;
    try { text = new TextDecoder(encoding).decode(bytes); }
    catch (_) {
      text = new TextDecoder('gb18030').decode(bytes);
    }
    state.file = file;
    state.encoding = encoding;
    state.csvText = text.replace(/^\uFEFF/, '');
    state.headers = firstRow(state.csvText);
    if (!state.headers.length || state.headers.every((header) => !header)) {
      throw new Error('没有读取到 CSV 表头，请检查文件和编码设置。');
    }
    $('file-label').textContent = file.name;
    $('file-meta').textContent = `文件：${file.name} · ${file.size < 1024 ? `${file.size} 字节` : `${(file.size / 1024).toFixed(1)} KB`} · 编码：${encoding} · ${state.headers.length} 列`;
    $('file-meta').hidden = false;
    $('mapping-panel').hidden = false;
    $('preview-button').disabled = false;
    fillMappingOptions();
  }

  function money(cents) {
    const value = Number(cents || 0) / 100;
    const sign = value > 0 ? '+' : value < 0 ? '−' : '';
    return `${sign}¥${Math.abs(value).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  }

  function statusLabel(status) {
    return ({ matched: '已匹配', statement_only: '流水独有', duplicate_suspected: '疑似重复', invalid: '无效流水', recorded: '已补记', ledger_only: '账本独有' })[status] || status || '待核对';
  }

  function summaryItems(summary) {
    return [
      ['流水行数', summary.total ?? 0, ''], ['已匹配', summary.matched ?? 0, ''],
      ['已补记', summary.recorded ?? 0, ''], ['流水独有', summary.statement_only ?? 0, 'warning'],
      ['疑似重复', summary.duplicate_suspected ?? 0, 'warning'], ['账本独有', summary.ledger_only ?? 0, ''],
    ];
  }

  function showSummary(summary) {
    $('summary').replaceChildren(...summaryItems(summary).map(([label, count, tone]) => {
      const item = document.createElement('div');
      item.className = `summary-item ${tone}`;
      const caption = document.createElement('span'); caption.textContent = label;
      const value = document.createElement('strong'); value.textContent = String(count);
      item.append(caption, value);
      return item;
    }));
    const duplicates = Number(summary.duplicate_suspected || 0);
    $('duplicate-note').textContent = duplicates
      ? `有 ${duplicates} 条流水与已有记录或同一文件中的其他行相似。疑似重复只作提示，需要你逐笔决定是否补记。`
      : '暂未发现疑似重复流水。';
    $('duplicate-note').hidden = duplicates === 0;
  }

  function rowActions(item) {
    const itemPath = `/api/statement-reconciliation/${encodeURIComponent(state.session.session_id)}/items/${encodeURIComponent(item.id)}`;
    if (item.status === 'recorded') return '<span class="candidate-note">已写入账本并保存核对状态</span>';
    if (item.status === 'invalid') return `<span class="row-error">${html(item.error || '流水信息无效')}</span>`;
    if (item.status === 'matched') {
      const candidate = (item.ledger_candidates || []).find((entry) => entry.transaction_id === item.matched_transaction_id);
      const label = candidate ? `${candidate.date} · ${candidate.description} · ${money(candidate.amount_cents)}` : `账本交易 #${item.matched_transaction_id}`;
      return `<span class="candidate-note">关联到 ${html(label)}</span><button class="row-button secondary" data-action="unlink" data-path="${itemPath}">解除关联</button>`;
    }

    const candidates = item.ledger_candidates || [];
    const controls = candidates.length
      ? `<div class="candidate-controls"><select aria-label="选择账本候选" data-candidate="${html(item.id)}"><option value="">选择匹配的账本记录</option>${candidates.map((candidate) => `<option value="${candidate.transaction_id}">${html(candidate.date)} · ${html(candidate.description || '无说明')} · ${html(money(candidate.amount_cents))}${candidate.days_apart ? ` · 相差 ${candidate.days_apart} 天` : ''}</option>`).join('')}</select><button class="row-button" data-action="link" data-path="${itemPath}" data-item="${html(item.id)}">确认关联</button></div>`
      : '<span class="candidate-note">没有金额和日期范围内的账本候选</span>';
    const category = `<label class="candidate-note">补记分类<input class="category-input" data-category="${html(item.id)}" value="${html(item.category || '未分类')}" list="category-options"></label>`;
    return `<div class="row-actions">${controls}${category}<button class="row-button secondary" data-action="confirm" data-path="${itemPath}" data-item="${html(item.id)}">${item.duplicate_suspected ? '仍要补记这笔' : '确认补记'}</button></div>`;
  }

  function renderSession(data) {
    state.session = unwrapSession(data);
    const session = state.session;
    localStorage.setItem('pocket-ledger-statement-session', session.session_id);
    $('saved-panel').hidden = false;
    $('new-session').hidden = false;
    const account = $('account').selectedOptions[0]?.textContent || `账户 #${session.account_id}`;
    const range = [session.date_from, session.date_to].filter(Boolean).join(' 至 ') || '全部日期';
    $('session-meta').textContent = `${session.source_name || '银行流水'} · ${account} · ${range} · 日期匹配前后 ${session.date_window_days} 天`;
    showSummary(session.summary || {});
    const items = session.items || session.rows || [];
    $('statement-rows').innerHTML = items.length ? items.map((item) => `
      <tr class="${item.duplicate_suspected ? 'row-duplicate' : ''} ${item.status === 'invalid' ? 'row-invalid' : ''}">
        <td>${html(item.statement_date || item.date || '—')}<small>第 ${item.line_number} 行</small></td>
        <td>${html(item.description || '（无说明）')}</td>
        <td class="amount ${Number(item.amount_cents) > 0 ? 'income' : 'expense'}">${item.amount_cents == null ? '—' : html(money(item.amount_cents))}<small>${item.kind === 'income' ? '收入' : '支出'}</small></td>
        <td>${html(item.category || '未分类')}<small class="status status-${html(item.status)}">${html(statusLabel(item.status))}</small></td>
        <td>${rowActions(item)}</td>
      </tr>`).join('') : '<tr><td class="empty" colspan="5">文件中没有可核对的流水行</td></tr>';
    const ledgerRows = session.ledger_only || [];
    $('ledger-rows').innerHTML = ledgerRows.length ? ledgerRows.map((item) => `
      <tr><td>${html(item.date)}</td><td>${html(item.description || '（无说明）')}</td><td class="amount ${Number(item.amount_cents) > 0 ? 'income' : 'expense'}">${html(money(item.amount_cents))}</td><td>${html(item.category || '未分类')}</td></tr>`).join('') : '<tr><td class="empty" colspan="4">所选账户和日期范围内没有账本独有记录</td></tr>';
    $('category-options').replaceChildren(...(state.categories || []).map((category) => new Option(category, category)));
  }

  function requestPayload() {
    if (!state.file || !state.csvText) throw new Error('请先选择 CSV 文件。');
    for (const field of ['date', 'amount', 'description']) {
      if (!mappings[field].value) throw new Error('请映射日期、金额和交易说明字段。');
    }
    if (!$('account').value) throw new Error('请选择要核对的账本账户。');
    const from = $('date-from').value;
    const to = $('date-to').value;
    if (from && to && from > to) throw new Error('核对开始日期不能晚于结束日期。');
    return {
      csv_text: state.csvText,
      filename: state.file.name,
      mapping: Object.fromEntries(Object.entries(mappings).map(([field, select]) => [field, select.value || null])),
      account_id: $('account').value,
      date_from: from || null,
      date_to: to || null,
      date_window_days: Number($('date-window').value),
      amount_direction: $('amount-direction').value,
      encoding: state.encoding,
      date_format: $('date-format').value,
      decimal_separator: $('decimal-separator').value,
      thousands_separator: $('thousands-separator').value || null,
    };
  }

  async function saveAction(button, payload) {
    button.disabled = true;
    try { renderSession(await api(button.dataset.path, payload)); }
    catch (error) { notice(error.message, true); }
    finally { button.disabled = false; }
  }

  $('csv-file').addEventListener('change', async (event) => {
    const file = event.target.files?.[0];
    if (!file) return;
    try { await readFile(file); }
    catch (error) { notice(error.message, true); }
  });
  $('encoding').addEventListener('change', async () => {
    if (state.file) {
      try { await readFile(state.file); }
      catch (error) { notice(error.message, true); }
    }
  });
  $('preview-button').addEventListener('click', async (event) => {
    const button = event.currentTarget;
    try {
      const payload = requestPayload();
      button.disabled = true;
      renderSession(await api('/api/statement-reconciliation/preview', payload));
      $('saved-panel').scrollIntoView({ behavior: 'smooth', block: 'start' });
    } catch (error) { notice(error.message, true); }
    finally { button.disabled = false; }
  });
  $('refresh-button').addEventListener('click', async () => {
    if (!state.session) return;
    try { renderSession(await api(`/api/statement-reconciliation/${encodeURIComponent(state.session.session_id)}`)); notice('已重新读取并刷新核对状态。'); }
    catch (error) { notice(error.message, true); }
  });
  $('new-session').addEventListener('click', () => {
    localStorage.removeItem('pocket-ledger-statement-session');
    state.session = null;
    state.file = null;
    state.csvText = '';
    $('csv-file').value = '';
    $('file-label').textContent = '选择银行流水 CSV';
    $('file-meta').hidden = true;
    $('mapping-panel').hidden = true;
    $('saved-panel').hidden = true;
    $('new-session').hidden = true;
    $('preview-button').disabled = true;
  });
  $('statement-rows').addEventListener('click', async (event) => {
    const button = event.target.closest('button[data-action]');
    if (!button) return;
    if (button.dataset.action === 'confirm') {
      const item = (state.session.items || state.session.rows || []).find((entry) => String(entry.id) === button.dataset.item);
      if (item?.duplicate_suspected && !window.confirm('这条流水被标记为疑似重复。仍要将它补记为新交易吗？')) return;
      const category = document.querySelector(`[data-category="${CSS.escape(button.dataset.item)}"]`)?.value || '未分类';
      await saveAction(button, { category });
    } else if (button.dataset.action === 'link') {
      const selected = document.querySelector(`[data-candidate="${CSS.escape(button.dataset.item)}"]`)?.value;
      if (!selected) { notice('请先选择一条账本候选。', true); return; }
      await saveAction(button, { transaction_id: selected });
    } else if (button.dataset.action === 'unlink') {
      await saveAction(button, { transaction_id: null });
    }
  });

  async function start() {
    try {
      const meta = await api('/api/statement-reconciliation/meta');
      state.categories = meta.categories || [];
      renderAccounts(meta.accounts || []);
      const requested = new URLSearchParams(location.search).get('session');
      const saved = requested || localStorage.getItem('pocket-ledger-statement-session');
      if (saved) renderSession(await api(`/api/statement-reconciliation/${encodeURIComponent(saved)}`));
    } catch (error) {
      notice(error.message, true);
    }
  }
  start();
})();
