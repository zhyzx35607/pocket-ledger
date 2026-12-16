(() => {
  const $ = (id) => document.getElementById(id);
  const state = { file: null, csvText: '', headers: [], preview: null, previewPayload: null, lastResult: null, accounts: [], categories: [] };
  const selectors = {
    date: $('map-date'), amount: $('map-amount'), description: $('map-description'),
    account: $('map-account'), category: $('map-category'), note: $('map-note'),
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
      method: payload ? 'POST' : 'GET',
      headers: payload ? { 'Content-Type': 'application/json' } : {},
      body: payload ? JSON.stringify(payload) : undefined,
    });
    const body = await response.json();
    if (!response.ok) throw new Error(body.error || '请求失败');
    return body;
  }

  function parseFirstRow(text) {
    const sample = text.slice(0, 8192);
    const counts = [',', '\t', ';'].map((delimiter) => {
      let quoted = false;
      let count = 0;
      for (let i = 0; i < sample.length && sample[i] !== '\n' && sample[i] !== '\r'; i += 1) {
        if (sample[i] === '"') {
          if (quoted && sample[i + 1] === '"') i += 1;
          else quoted = !quoted;
        } else if (!quoted && sample[i] === delimiter) count += 1;
      }
      return { delimiter, count };
    }).sort((a, b) => b.count - a.count);
    const delimiter = counts[0].count ? counts[0].delimiter : ',';
    const cells = [];
    let cell = '';
    let quoted = false;
    const clean = text.replace(/^\uFEFF/, '');
    for (let i = 0; i < clean.length; i += 1) {
      const char = clean[i];
      if (char === '"') {
        if (quoted && clean[i + 1] === '"') { cell += '"'; i += 1; }
        else quoted = !quoted;
      } else if (!quoted && char === delimiter) {
        cells.push(cell.trim()); cell = '';
      } else if (!quoted && (char === '\n' || char === '\r')) {
        if (char === '\r' && clean[i + 1] === '\n') i += 1;
        cells.push(cell.trim());
        break;
      } else cell += char;
    }
    if (cell || !cells.length) cells.push(cell.trim());
    return cells;
  }

  function detectEncoding(bytes, selected) {
    if (selected && selected !== 'auto') return selected;
    if (bytes.length >= 2 && bytes[0] === 0xff && bytes[1] === 0xfe) return 'utf-16le';
    if (bytes.length >= 2 && bytes[0] === 0xfe && bytes[1] === 0xff) return 'utf-16be';
    // Many bank exports use BOM-less UTF-16. CSV delimiters and ASCII header
    // text leave a regular NUL-byte cadence that is more reliable than trying
    // GB18030 first (which accepts NUL bytes without reporting a decode error).
    const sample = bytes.subarray(0, Math.min(bytes.length, 8192));
    let evenNuls = 0;
    let oddNuls = 0;
    for (let i = 0; i < sample.length; i += 1) {
      if (sample[i] === 0) {
        if (i % 2) oddNuls += 1;
        else evenNuls += 1;
      }
    }
    if (sample.length >= 4 && oddNuls > sample.length / 8) return 'utf-16le';
    if (sample.length >= 4 && evenNuls > sample.length / 8) return 'utf-16be';
    try { new TextDecoder('utf-8', { fatal: true }).decode(bytes); return 'utf-8'; }
    catch (_) { return 'gb18030'; }
  }

  async function readFile(file) {
    const bytes = new Uint8Array(await file.arrayBuffer());
    const requested = $('encoding').value;
    let encoding = detectEncoding(bytes, requested);
    let text;
    try { text = new TextDecoder(encoding).decode(bytes); }
    catch (_) {
      encoding = 'gb18030';
      text = new TextDecoder(encoding).decode(bytes);
    }
    state.file = file;
    state.csvText = text.replace(/^\uFEFF/, '');
    state.headers = parseFirstRow(state.csvText);
    state.preview = null;
    state.previewPayload = null;
    if (!state.headers.length || state.headers.every((header) => !header)) {
      throw new Error('没有读取到 CSV 表头，请检查文件和编码设置。');
    }
    $('file-label').textContent = file.name;
    $('file-meta').textContent = `文件：${file.name} · ${formatBytes(file.size)} · 识别编码：${encoding} · 表头 ${state.headers.length} 列`;
    $('file-meta').hidden = false;
    $('mapping-toolbar').hidden = false;
    $('mapping-panel').hidden = false;
    $('preview-panel').hidden = true;
    $('result-panel').hidden = true;
    fillHeaderOptions();
    $('encoding').dataset.detected = encoding;
  }

  function formatBytes(size) {
    return size < 1024 ? `${size} 字节` : `${(size / 1024).toFixed(1)} KB`;
  }

  function fillHeaderOptions(mapping = null) {
    const headers = state.headers;
    for (const [field, select] of Object.entries(selectors)) {
      select.replaceChildren();
      if (field === 'category') select.add(new Option('不指定（导入后使用未分类）', ''));
      if (field === 'account') select.add(new Option('不从 CSV 读取', ''));
      if (field === 'note') select.add(new Option('不从 CSV 读取备注', ''));
      headers.forEach((header, index) => select.add(new Option(header || `第 ${index + 1} 列`, header)));
      const picked = mapping && field in mapping ? (mapping[field] || '') : suggestHeader(field, headers);
      if ([...select.options].some((option) => option.value === picked)) select.value = picked;
      else if (field !== 'category' && select.options.length) select.selectedIndex = 0;
    }
  }

  function suggestHeader(field, headers) {
    if (field === 'description') {
      const merchant = headers.find((header) => /交易对方|商户|收款方|付款方|merchant|payee/i.test(header));
      if (merchant) return merchant;
    }
    const patterns = {
      date: /日期|时间|date|time|交易日/i,
      amount: /金额|amount|收支|支出金额|收入金额|交易额/i,
      description: /商户|摘要|说明|描述|对方|商品|merchant|description|payee|交易名称/i,
      account: /账户|账号|卡号|account/i,
      category: /分类|category/i,
      note: /备注|附言|note|memo/i,
    };
    return headers.find((header) => patterns[field].test(header)) || '';
  }

  function mappingValue() {
    return Object.fromEntries(Object.entries(selectors).map(([field, select]) => [field, select.value]));
  }

  function requestPayload() {
    if (!state.file || !state.csvText) throw new Error('请先选择 CSV 文件。');
    for (const field of ['date', 'amount', 'description']) {
      if (!selectors[field].value) throw new Error('请匹配日期、金额和商户说明字段。');
    }
    const encoding = $('encoding').value === 'auto' ? ($('encoding').dataset.detected || 'utf-8') : $('encoding').value;
    return {
      csv_text: state.csvText,
      filename: state.file.name,
      mapping: mappingValue(),
      amount_direction: $('amount-direction').value,
      encoding,
      date_format: $('date-format').value,
      decimal_separator: $('decimal-separator').value,
      thousands_separator: $('thousands-separator').value,
      default_account_id: $('default-account').value || null,
    };
  }

  function money(cents) {
    const amount = Number(cents || 0) / 100;
    return `¥${amount.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  }

  function kindName(kind) {
    return ({ income: '收入', expense: '支出', refund: '退款' })[kind] || kind || '—';
  }

  function statusText(status) {
    return ({ ready: '可导入', duplicate: '疑似重复', error: '需修正' })[status] || status || '待检查';
  }

  function renderPreview(data) {
    state.preview = data;
    const rows = Array.isArray(data.rows) ? data.rows : (Array.isArray(data.preview) ? data.preview : []);
    fillCategories([...state.categories, ...rows.map((row) => row.category).filter(Boolean)]);
    const summary = data.summary || {};
    const counts = [
      ['总行数', summary.total ?? data.total ?? rows.length, ''],
      ['可导入', summary.ready ?? data.valid_count ?? rows.filter((row) => row.status === 'ready').length, ''],
      ['疑似重复', summary.duplicates ?? data.duplicate_count ?? rows.filter((row) => row.status === 'duplicate').length, 'warning'],
      ['需修正', summary.errors ?? data.failed_count ?? rows.filter((row) => row.status === 'error').length, 'error'],
    ];
    $('preview-summary').replaceChildren(...counts.map(([label, count, tone]) => {
      const item = document.createElement('div'); item.className = `summary-item ${tone}`;
      const caption = document.createElement('span'); caption.textContent = label;
      const value = document.createElement('strong'); value.textContent = String(count);
      item.append(caption, value); return item;
    }));
    const duplicateCount = Number(summary.duplicates ?? data.duplicate_count ?? rows.filter((row) => row.status === 'duplicate').length);
    $('duplicate-note').textContent = duplicateCount
      ? `发现 ${duplicateCount} 行与已有交易相似。默认跳过这些记录，取消勾选下方选项后可将其一并写入。`
      : '暂未发现重复记录。';
    $('duplicate-note').hidden = false;
    $('duplicate-choice').hidden = duplicateCount < 1;
    $('skip-duplicates').checked = true;

    const body = $('preview-rows');
    body.replaceChildren();
    if (!rows.length) {
      const row = document.createElement('tr'); const cell = document.createElement('td');
      cell.colSpan = 9; cell.className = 'empty'; cell.textContent = '没有可预览的交易行。'; row.append(cell); body.append(row);
    }
    rows.forEach((item) => {
      const row = document.createElement('tr');
      const status = item.status || (item.error ? 'error' : 'ready');
      row.className = status === 'duplicate' ? 'row-duplicate' : status === 'error' ? 'row-error' : '';
      row.dataset.lineNumber = String(item.line_number ?? item.line ?? '');
      row.dataset.status = status;
      const values = [item.line_number ?? item.line ?? '—', item.date || '—', item.description || '—', item.account_name || '未指定'];
      values.forEach((value) => {
        const cell = document.createElement('td');
        cell.textContent = value;
        row.append(cell);
      });
      const categoryCell = document.createElement('td');
      const category = document.createElement('input');
      category.className = 'preview-edit';
      category.type = 'text';
      category.setAttribute('list', 'category-options');
      category.setAttribute('aria-label', `第 ${item.line_number ?? '未知'} 行分类`);
      category.value = item.category || '未分类';
      category.dataset.override = 'category';
      category.disabled = status === 'error' || (status === 'duplicate' && $('skip-duplicates').checked);
      categoryCell.append(category);
      row.append(categoryCell);
      const noteCell = document.createElement('td');
      const note = document.createElement('input');
      note.className = 'preview-edit';
      note.type = 'text';
      note.maxLength = 500;
      note.placeholder = '添加备注';
      note.setAttribute('aria-label', `第 ${item.line_number ?? '未知'} 行备注`);
      note.value = item.note || '';
      note.dataset.override = 'note';
      note.disabled = status === 'error' || (status === 'duplicate' && $('skip-duplicates').checked);
      noteCell.append(note);
      row.append(noteCell);
      const kindCell = document.createElement('td');
      kindCell.textContent = kindName(item.kind);
      row.append(kindCell);
      const amount = document.createElement('td'); amount.className = 'amount';
      amount.textContent = Number.isFinite(Number(item.amount_cents)) ? money(item.amount_cents) : (item.amount || '—');
      const result = document.createElement('td');
      const badge = document.createElement('span'); badge.className = `status status-${status}`; badge.textContent = statusText(status);
      result.append(badge);
      if (item.error || (item.errors && item.errors.length)) {
        const reason = document.createElement('div'); reason.className = 'hint'; reason.textContent = item.error || item.errors.join('、'); result.append(reason);
      }
      row.append(amount, result); body.append(row);
    });
    $('preview-note').textContent = duplicateCount
      ? '可直接修改每行分类或备注。疑似重复记录是否写入，由上方选项决定。'
      : '可直接修改每行分类或备注。错误行不会写入账本。';
    updateDuplicateSelection();
    $('mapping-panel').hidden = true;
    $('preview-panel').hidden = false;
    $('preview-panel').scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  function csvCell(value) {
    const text = String(value ?? '');
    return /[",\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
  }

  function failedCsvFromPreview() {
    const rows = state.preview?.rows || [];
    const skipDuplicates = $('skip-duplicates').checked;
    const rejected = rows.filter((row) => row.status === 'error' || (skipDuplicates && row.status === 'duplicate'));
    return ['原始行号,日期,商户或说明,分类,金额,状态,原因', ...rejected.map((row) => [
      row.line_number, row.date, row.description, row.category, row.amount, statusText(row.status), row.error || (row.status === 'duplicate' ? '疑似重复' : ''),
    ].map(csvCell).join(','))].join('\r\n');
  }

  function downloadFailures(csv = '') {
    const content = csv || failedCsvFromPreview();
    if (!content) return;
    const blob = new Blob(['\uFEFF', content], { type: 'text/csv;charset=utf-8' });
    const anchor = document.createElement('a');
    anchor.href = URL.createObjectURL(blob);
    anchor.download = '导入失败与重复行.csv';
    anchor.click();
    URL.revokeObjectURL(anchor.href);
  }

  function fillSavedMappings(items) {
    const select = $('saved-mappings');
    (Array.isArray(items) ? items : []).forEach((item) => {
      const option = new Option(item.name, item.name);
      option._mapping = item;
      select.add(option);
    });
  }

  function fillAccounts(items) {
    state.accounts = Array.isArray(items) ? items : [];
    const fallback = $('default-account');
    fallback.replaceChildren(new Option('不指定账户', ''));
    state.accounts.forEach((account) => fallback.add(new Option(account.name, String(account.id))));
  }

  function fillCategories(items) {
    state.categories = Array.isArray(items) ? [...new Set(items.map(String).filter(Boolean))] : [];
    $('category-options').replaceChildren(...state.categories.map((category) => new Option(category, category)));
  }

  function rowOverrides() {
    const includeDuplicates = !$('skip-duplicates').checked;
    return [...$('preview-rows').querySelectorAll('tr[data-status]')]
      .filter((row) => row.dataset.status === 'ready' || (row.dataset.status === 'duplicate' && includeDuplicates))
      .map((row) => ({
      line_number: Number(row.dataset.lineNumber),
      category: row.querySelector('[data-override="category"]').value.trim() || '未分类',
      note: row.querySelector('[data-override="note"]').value.trim(),
    })).filter((item) => Number.isInteger(item.line_number));
  }

  function updateDuplicateSelection() {
    const skipDuplicates = $('skip-duplicates').checked;
    $('preview-rows').querySelectorAll('tr[data-status="duplicate"] [data-override]').forEach((input) => {
      input.disabled = skipDuplicates;
    });
    const rows = state.preview?.rows || [];
    const readyCount = rows.filter((row) => row.status === 'ready').length;
    const duplicateCount = rows.filter((row) => row.status === 'duplicate').length;
    $('import-button').disabled = readyCount + (skipDuplicates ? 0 : duplicateCount) < 1;
  }

  function cancelImport() {
    state.file = null;
    state.csvText = '';
    state.headers = [];
    state.preview = null;
    state.previewPayload = null;
    $('csv-file').value = '';
    $('file-label').textContent = '点击选择账单 CSV 文件';
    ['file-meta', 'mapping-toolbar', 'mapping-panel', 'preview-panel'].forEach((id) => { $(id).hidden = true; });
    notice('已取消导入，账本未发生变化。');
    $('drop-zone').scrollIntoView({ behavior: 'smooth', block: 'center' });
  }

  async function loadMeta() {
    try {
      const meta = await api('/api/import-transactions/meta');
      fillSavedMappings(meta.saved_mappings || meta.mappings || []);
      fillAccounts(meta.accounts || []);
      fillCategories(meta.categories || []);
    } catch (error) { console.warn('导入映射暂不可用：', error.message); }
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
  $('drop-zone').addEventListener('dragover', (event) => { event.preventDefault(); $('drop-zone').classList.add('dragging'); });
  $('drop-zone').addEventListener('dragleave', () => $('drop-zone').classList.remove('dragging'));
  $('drop-zone').addEventListener('drop', async (event) => {
    event.preventDefault(); $('drop-zone').classList.remove('dragging');
    const file = event.dataTransfer.files?.[0];
    if (!file) return;
    if (!/\.csv$/i.test(file.name) && file.type !== 'text/csv') { notice('请选择 CSV 格式文件。', true); return; }
    try { await readFile(file); } catch (error) { notice(error.message, true); }
  });
  $('saved-mappings').addEventListener('change', async (event) => {
    const option = event.target.selectedOptions[0];
    const item = option?._mapping;
    if (!item) return;
    if (item.encoding && ['utf-8', 'gb18030', 'utf-16le'].includes(item.encoding)) $('encoding').value = item.encoding;
    if (state.file) {
      try { await readFile(state.file); }
      catch (error) { notice(error.message, true); return; }
    }
    fillHeaderOptions(item.mapping || item.fields || {});
    if (item.amount_direction) $('amount-direction').value = item.amount_direction;
  });
  $('save-mapping').addEventListener('change', () => { $('mapping-name').disabled = !$('save-mapping').checked; });
  $('preview-button').addEventListener('click', async () => {
    const button = $('preview-button'); button.disabled = true; button.textContent = '正在分析账单…';
    try {
      const payload = requestPayload();
      const data = await api('/api/import-transactions/preview', payload);
      state.previewPayload = payload;
      renderPreview(data);
    } catch (error) { notice(error.message, true); }
    finally { button.disabled = false; button.textContent = '检查导入预览 →'; }
  });
  $('edit-button').addEventListener('click', () => { $('preview-panel').hidden = true; $('mapping-panel').hidden = false; $('mapping-panel').scrollIntoView({ behavior: 'smooth' }); });
  $('cancel-button').addEventListener('click', cancelImport);
  $('cancel-mapping-button').addEventListener('click', cancelImport);
  $('skip-duplicates').addEventListener('change', updateDuplicateSelection);
  $('import-button').addEventListener('click', async () => {
    if (!state.preview || !state.previewPayload) return;
    if ($('save-mapping').checked && !$('mapping-name').value.trim()) { notice('请填写这组映射的名称。', true); $('mapping-name').focus(); return; }
    const skipDuplicates = $('skip-duplicates').checked;
    const button = $('import-button'); button.disabled = true; button.textContent = '正在写入账本…';
    $('cancel-button').disabled = true;
    $('cancel-mapping-button').disabled = true;
    try {
      const payload = {
        ...state.previewPayload,
        row_overrides: rowOverrides(),
        skip_duplicates: skipDuplicates,
        save_mapping: $('save-mapping').checked,
        mapping_name: $('mapping-name').value.trim(),
      };
      const result = await api('/api/import-transactions/commit', payload);
      state.lastResult = result;
      const imported = result.imported ?? result.summary?.imported ?? 0;
      const duplicates = result.duplicates ?? result.skipped ?? 0;
      const failures = Number(result.failed ?? (Array.isArray(result.errors) ? result.errors.length : result.errors) ?? 0);
      $('result-heading').textContent = imported ? '账单已导入' : '导入已完成';
      const duplicateResult = skipDuplicates
        ? `跳过重复 ${duplicates} 条`
        : `已请求一并写入疑似重复记录，因已存在而未再次写入 ${duplicates} 条`;
      $('result-copy').textContent = `成功导入 ${imported} 条，${duplicateResult}，失败 ${failures} 条。${result.batch_id ? `本次批次编号：${result.batch_id}` : ''}`;
      $('undo-button').hidden = !result.batch_id || imported < 1;
      $('undo-button').disabled = false;
      $('undo-button').textContent = '撤销本次导入';
      $('undo-message').hidden = true;
      $('download-failures').hidden = failures < 1 && duplicates < 1;
      $('download-failures').dataset.csv = result.failed_csv || '';
      $('result-panel').hidden = false;
      $('result-panel').scrollIntoView({ behavior: 'smooth', block: 'center' });
      $('preview-panel').hidden = true;
      $('mapping-panel').hidden = true;
      if ($('save-mapping').checked) {
        const option = new Option($('mapping-name').value.trim(), $('mapping-name').value.trim());
        option._mapping = { name: option.value, mapping: mappingValue(), amount_direction: $('amount-direction').value };
        $('saved-mappings').add(option);
      }
    } catch (error) { notice(error.message, true); }
    finally {
      button.disabled = false; button.textContent = '确认导入账本';
      $('cancel-button').disabled = false;
      $('cancel-mapping-button').disabled = false;
    }
  });
  $('download-failures').addEventListener('click', () => downloadFailures($('download-failures').dataset.csv));
  $('undo-button').addEventListener('click', async () => {
    const button = $('undo-button');
    if (!state.lastResult?.batch_id) return;
    if (!window.confirm('确定撤销本次导入吗？本批次新增的交易及其关联的小票等附件都会从账本中移除。')) return;
    button.disabled = true; button.textContent = '正在撤销…';
    try {
      const result = await api('/api/import-transactions/undo', { batch_id: state.lastResult.batch_id });
      $('undo-message').textContent = `已撤销本批次导入的 ${result.removed ?? 0} 条交易。`;
      $('undo-message').hidden = false;
      button.hidden = true;
    } catch (error) { notice(error.message, true); button.disabled = false; button.textContent = '撤销本次导入'; }
  });
  loadMeta();
})();
