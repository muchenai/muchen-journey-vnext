import { escapeHtml as esc } from './core.js?v=20261030-member-action-spacing';

const maxRows = 1000;
const xpPerPoint = 10;
const employeeNoHeaders = ['工号', '员工工号', '学员工号', '员工编号'];
const nameHeaders = ['姓名', '学员姓名', '员工姓名', '飞书姓名'];
const pointHeaders = ['线下积分', '积分', '培训积分', '线下培训积分', '发放积分'];
const fmt = value => value.toLocaleString('zh-CN');

function cells(text, separator) {
  const rows = [];
  let record = [], value = '', quoted = false;
  function endRecord() {
    record.push(value.trim());
    if (record.some(Boolean)) rows.push(record);
    record = [];
    value = '';
  }
  for (let i = 0; i < text.length; i++) {
    const char = text[i];
    if (char === '"') {
      if (quoted && text[i + 1] === '"') { value += '"'; i++; }
      else quoted = !quoted;
    } else if (!quoted && char === separator) {
      record.push(value.trim());
      value = '';
    } else if (!quoted && (char === '\r' || char === '\n')) {
      if (char === '\r' && text[i + 1] === '\n') i++;
      endRecord();
    } else value += char;
  }
  if (quoted) throw new Error('名单中的引号不完整，请检查后重新导入。');
  endRecord();
  return rows;
}

export function parseRoster(text) {
  const clean = text.replace(/^\uFEFF/, '').trim();
  const firstLine = clean.split(/[\r\n]/, 1)[0];
  return parseRosterTable(cells(clean, firstLine.includes('\t') ? '\t' : ','));
}

function grantRow(rowNumber, employeeNo, displayName, points) {
  return {
    rowNumber,
    employeeNo: String(employeeNo ?? '').trim(),
    displayName: String(displayName ?? '').trim(),
    points: String(points ?? '').trim(),
    candidates: [],
    needsMatch: true,
  };
}

export function parseRosterTable(table) {
  const cleanedRows = table
    .map(row => (Array.isArray(row) ? row : []).map(cell => String(cell ?? '').trim()))
    .filter(row => row.some(Boolean));
  const [header = [], ...records] = cleanedRows;
  const empCols = header.flatMap((label, i) => employeeNoHeaders.includes(label) ? [i] : []);
  const nameCols = header.flatMap((label, i) => nameHeaders.includes(label) ? [i] : []);
  const pointCols = header.flatMap((label, i) => pointHeaders.includes(label) ? [i] : []);
  if (empCols.length !== 1 || pointCols.length !== 1 || nameCols.length > 1) {
    throw new Error('名单表头需包含「工号」「姓名」「线下积分」（其中「工号」为唯一关键列，「姓名」仅作展示）。可下载最新模板填写。');
  }
  const empCol = empCols[0];
  const nameCol = nameCols.length === 1 ? nameCols[0] : -1;
  const pointCol = pointCols[0];
  const selected = header.includes('学员ID') ? records.filter(row => row[pointCol]) : records;
  if (!selected.length) throw new Error('没有可导入的名单，请按模板填写工号、姓名和线下积分后重新导入。');
  if (selected.length > maxRows) throw new Error('每批最多导入 1000 人，请拆分名单。');
  return selected.map((row, idx) => grantRow(
    idx + 2,
    row[empCol] || '',
    nameCol >= 0 ? (row[nameCol] || '') : '',
    row[pointCol] || '',
  ));
}

async function readRosterFile(file) {
  if (!/\.(xlsx|xls|csv|tsv|txt)$/i.test(file.name)) {
    throw new Error('请选择 Excel 工作簿（.xlsx、.xls）、CSV 或制表符分隔的文本名单。');
  }
  if (file.size > 2 * 1024 * 1024) throw new Error('名单文件超过 2 MB，请拆分后导入。');
  if (/\.xlsx?$/i.test(file.name)) {
    const { readExcelTable } = await import('./offline-experience-excel.js?v=20261208-xp-upgrade');
    return parseRosterTable(await readExcelTable(file));
  }
  const bytes = new Uint8Array(await file.arrayBuffer());
  let text;
  if (bytes[0] === 0xff && bytes[1] === 0xfe) text = new TextDecoder('utf-16le').decode(bytes);
  else if (bytes[0] === 0xfe && bytes[1] === 0xff) text = new TextDecoder('utf-16be').decode(bytes);
  else {
    try { text = new TextDecoder('utf-8', { fatal: true }).decode(bytes); }
    catch { text = new TextDecoder('gb18030').decode(bytes); }
  }
  return parseRoster(text);
}

function pointsValue(raw) {
  const trimmed = String(raw ?? '').trim();
  if (!/^\d+$/.test(trimmed)) return null;
  const points = Number(trimmed);
  return points > 0 && Number.isSafeInteger(points * xpPerPoint) ? points : null;
}

export function applyRosterMatches(rows, employeeMatches) {
  const byEmp = new Map(
    (employeeMatches || []).map(group => [String(group.employeeNo ?? '').trim().toLowerCase(), group.candidates || []]),
  );
  for (const row of rows) {
    const norm = row.employeeNo.trim().toLowerCase();
    row.candidates = norm ? (byEmp.get(norm) || []) : [];
    row.needsMatch = false;
  }
}

export function reviewRoster(rows) {
  const firstSeenRowByEmp = new Map();
  for (const row of rows) {
    const norm = row.employeeNo.trim().toLowerCase();
    if (norm && !firstSeenRowByEmp.has(norm)) {
      firstSeenRowByEmp.set(norm, row.rowNumber);
    }
  }

  let validCount = 0;
  let failedCount = 0;
  let pendingMatchCount = 0;
  let totalPoints = 0;

  const reviewed = rows.map(row => {
    const emp = row.employeeNo.trim();
    const norm = emp.toLowerCase();
    const points = pointsValue(row.points);
    const firstRow = norm ? firstSeenRowByEmp.get(norm) : null;
    const isDuplicate = Boolean(norm && firstRow !== row.rowNumber);
    const person = row.candidates.length === 1 ? row.candidates[0] : null;

    let issue = '';
    if (!emp) {
      issue = '未填写工号，不入账';
    } else if (row.needsMatch) {
      issue = '等待按工号校验';
      pendingMatchCount++;
    } else if (!row.candidates.length) {
      issue = `工号「${emp}」不存在，不入账`;
    } else if (row.candidates.length > 1) {
      issue = `工号「${emp}」对应多人，请核实通讯录，不入账`;
    } else if (isDuplicate) {
      issue = `与第 ${firstRow} 行工号重复，重复行不入账`;
    } else if (points === null) {
      issue = '线下积分须为正整数，不入账';
    }

    const valid = !issue && Boolean(person) && points !== null;
    if (valid) {
      validCount++;
      totalPoints += points;
    } else if (!row.needsMatch) {
      failedCount++;
    }
    return { row, person: valid ? person : (person || null), points, issue, valid };
  });

  const totalXp = totalPoints * xpPerPoint;
  const overflow = !Number.isSafeInteger(totalXp);
  const ready = validCount > 0 && pendingMatchCount === 0 && !overflow;
  return { reviewed, totalPoints, totalXp, validCount, failedCount, pendingMatchCount, overflow, ready };
}

function personDisplayCell(row, check) {
  const sheetName = row.displayName.trim();
  if (check.person) {
    const p = check.person;
    const mismatchNote = sheetName && sheetName !== p.name
      ? `<small class="xp-name-note">表内展示姓名：${esc(sheetName)}（按工号匹配为准）</small>`
      : '';
    const dept = p.department ? `<small>${esc(p.department)}</small>` : '';
    return `<strong>${esc(p.name)}</strong>${dept}${mismatchNote}`;
  }
  return sheetName
    ? `<span class="xp-unmatched-name">${esc(sheetName)}</span><small>表内展示姓名（未匹配到有效工号）</small>`
    : '<span class="xp-muted">—</span>';
}

export function bindGrantRoster(container, {
  matchEmployeeNos,
  importCloudDoc,
  onChange = () => {},
  isSimulation = () => false,
}) {
  container.innerHTML = `<div class="xp-roster">
    <div class="xp-roster-upload">
      <div class="xp-roster-import-grid">
        <div class="xp-roster-file-box">
          <div class="xp-roster-actions">
            <label class="btn btn-secondary xp-roster-picker">在线上传名单文件<input type="file" data-xp-file accept=".xlsx,.xls,.csv,.tsv,.txt" aria-label="选择名单文件"></label>
            <button type="button" class="btn btn-ghost" data-xp-template>下载最新模板（含工号）</button>
          </div>
          <small class="field-hint">支持 Excel（.xlsx、.xls）、CSV、TSV。表头为「工号」「姓名」「线下积分」，以<strong>工号</strong>作为唯一校验键，姓名仅作展示。</small>
        </div>
        <div class="xp-roster-cloud-box">
          <label class="xp-cloud-label" for="xp-cloud-doc-url">粘贴飞书云文档链接</label>
          <div class="xp-cloud-input-row">
            <input id="xp-cloud-doc-url" type="url" data-xp-cloud-url maxlength="2000" autocomplete="off"
              placeholder="粘贴飞书电子表格 / 多维表格 / 云文档 / 知识库链接">
            <button type="button" class="btn btn-secondary" data-xp-cloud-parse>解析云文档</button>
          </div>
          <small class="field-hint">与本地表格共用同一套「工号 · 姓名 · 线下积分」模板解析；需开启组织内链接可读或授权给应用。</small>
        </div>
      </div>
    </div>
    <p class="xp-roster-notice" data-xp-notice role="status" hidden></p>
    <section class="xp-roster-review" data-xp-review hidden>
      <div class="xp-roster-heading">
        <div><h3>核对批量发放名单</h3><small data-xp-source></small></div>
        <div class="xp-roster-toolbar">
          <div class="xp-filter-pills" role="tablist" aria-label="筛选导入行">
            <button type="button" class="xp-filter-pill is-active" data-xp-filter="all">全部</button>
            <button type="button" class="xp-filter-pill" data-xp-filter="valid">可入账</button>
            <button type="button" class="xp-filter-pill" data-xp-filter="failed">失败行</button>
          </div>
          <button type="button" class="btn btn-secondary" data-xp-rematch>重新校验工号</button>
        </div>
      </div>
      <div class="xp-roster-table-wrap"><table class="xp-roster-table">
        <thead><tr>
          <th scope="col">行号</th>
          <th scope="col">工号（关键键）</th>
          <th scope="col">人员（姓名仅展示）</th>
          <th scope="col">线下积分</th>
          <th scope="col">折合经验</th>
          <th scope="col">校验状态 / 失败原因</th>
          <th scope="col">操作</th>
        </tr></thead>
        <tbody></tbody></table></div>
      <p class="xp-roster-summary" data-xp-summary aria-live="polite"></p>
    </section></div>`;

  const find = selector => container.querySelector(selector);
  const input = find('[data-xp-file]');
  const cloudUrlInput = find('[data-xp-cloud-url]');
  const cloudParseBtn = find('[data-xp-cloud-parse]');
  const notice = find('[data-xp-notice]');
  const review = find('[data-xp-review]');
  const body = find('tbody');
  const retry = find('[data-xp-rematch]');
  const template = find('[data-xp-template]');
  const filterBtns = [...container.querySelectorAll('[data-xp-filter]')];

  let rows = [];
  let snapshotId = '';
  let sourceLabel = '';
  let filename = '';
  let filterMode = 'all';
  let busy = false;
  let loading = false;
  let version = 0;
  let verdict = reviewRoster(rows);

  const isReady = () => !loading && Boolean(snapshotId) && verdict.ready;

  function announce(message, tone = '') {
    notice.textContent = message;
    notice.hidden = !message;
    notice.dataset.tone = tone;
  }

  function showValidationBanner() {
    if (verdict.failedCount > 0 && verdict.validCount > 0) {
      announce(
        `共校验 ${rows.length} 行：${verdict.validCount} 行工号有效可正常入账，${verdict.failedCount} 行校验失败将报错且不入账（可切换「失败行」查看具体原因，发放后仍可回看）。`,
        'warning',
      );
    } else if (verdict.failedCount > 0 && verdict.validCount === 0) {
      announce(
        `导入的 ${rows.length} 行均未通过工号校验（0 行可入账），请查看每行失败原因或修正工号后点「重新校验工号」。`,
        'error',
      );
    } else {
      announce('');
    }
  }

  function toggleControls() {
    input.disabled = busy || loading;
    cloudUrlInput.disabled = busy || loading;
    cloudParseBtn.disabled = busy || loading;
    retry.disabled = loading || busy;
    for (const btn of filterBtns) btn.disabled = busy;
    for (const el of body.querySelectorAll('input, select, button')) el.disabled = loading || busy;
  }

  function updateFilterPills() {
    const counts = {
      all: rows.length,
      valid: verdict.validCount,
      failed: verdict.failedCount,
    };
    const labels = {
      all: `全部 (${counts.all})`,
      valid: `可入账 (${counts.valid})`,
      failed: `失败不入账 (${counts.failed})`,
    };
    for (const btn of filterBtns) {
      const mode = btn.dataset.xpFilter;
      btn.textContent = labels[mode];
      btn.classList.toggle('is-active', filterMode === mode);
      btn.dataset.hasAlert = mode === 'failed' && counts.failed > 0 ? 'true' : 'false';
    }
  }

  function applyRowVisibility() {
    for (let i = 0; i < rows.length; i++) {
      const tr = body.querySelector(`tr[data-row-index="${i}"]`);
      if (!tr) continue;
      const check = verdict.reviewed[i];
      if (filterMode === 'valid') tr.hidden = !check.valid;
      else if (filterMode === 'failed') tr.hidden = check.valid;
      else tr.hidden = false;
    }
  }

  function summarize() {
    verdict = reviewRoster(rows);
    for (let i = 0; i < rows.length; i++) {
      const line = body.querySelector(`tr[data-row-index="${i}"]`);
      if (!line) continue;
      const check = verdict.reviewed[i];
      line.dataset.tone = check.issue ? 'error' : '';
      line.querySelector('[data-xp-person-cell]').innerHTML = personDisplayCell(rows[i], check);
      line.querySelector('[data-xp-converted]').textContent = check.valid ? fmt(check.points * xpPerPoint) : '不入账';
      const status = line.querySelector('[data-xp-status]');
      status.textContent = check.issue || '工号校验通过 · 待入账';
      status.dataset.tone = check.issue ? 'error' : 'success';
      line.querySelector('[data-xp-points]').setAttribute('aria-invalid', String(check.points === null));
      line.querySelector('[data-xp-emp]').setAttribute('aria-invalid', String(!check.person));
    }
    updateFilterPills();
    applyRowVisibility();
    const failNote = verdict.failedCount ? ` · 失败不入账 ${verdict.failedCount} 行` : '';
    find('[data-xp-summary]').textContent = verdict.overflow
      ? '总经验超出有效范围，请检查积分。'
      : `名单共 ${rows.length} 行 · 可入账 ${verdict.validCount} 人${failNote} · 本次入账合计 ${fmt(verdict.totalPoints)} 积分（折合 ${fmt(verdict.totalXp)} 经验）`;
    onChange();
  }

  function render() {
    review.hidden = !rows.length;
    find('[data-xp-source]').textContent = [filename, sourceLabel].filter(Boolean).join(' · ');
    body.innerHTML = rows.map((row, i) => {
      const check = verdict.reviewed[i] || { person: null, points: null, issue: '', valid: false };
      return `<tr data-row-index="${i}">
        <td class="xp-numeric">第 ${row.rowNumber} 行</td>
        <td><input class="xp-roster-emp" type="text" data-xp-emp="${i}" aria-label="第 ${row.rowNumber} 行工号" value="${esc(row.employeeNo)}" placeholder="填写工号" maxlength="80" autocomplete="off"></td>
        <td class="xp-roster-person" data-xp-person-cell>${personDisplayCell(row, check)}</td>
        <td><input class="xp-roster-points" type="text" inputmode="numeric" aria-label="第 ${row.rowNumber} 行线下积分" value="${esc(row.points)}" data-xp-points="${i}" autocomplete="off"></td>
        <td class="xp-numeric" data-xp-converted></td>
        <td><span class="xp-roster-status" data-xp-status></span></td>
        <td><button type="button" class="btn btn-ghost xp-roster-remove" data-xp-remove-row="${i}" aria-label="移除第 ${row.rowNumber} 行">移除</button></td>
      </tr>`;
    }).join('');
    toggleControls();
    summarize();
  }

  async function match(versionAtStart) {
    const employeeNos = [...new Set(rows.map(row => row.employeeNo.trim()).filter(Boolean))];
    if (!employeeNos.length) {
      loading = false;
      for (const row of rows) {
        row.candidates = [];
        row.needsMatch = false;
      }
      announce('名单中未填写任何工号，请补充工号后点「重新校验工号」。', 'error');
      render();
      return;
    }
    announce(isSimulation() ? '正在模拟按工号校验飞书通讯录…' : '正在按工号校验飞书通讯录…');
    render();
    const result = await matchEmployeeNos(employeeNos);
    if (version !== versionAtStart) return;
    if (!result?.snapshotId || !Array.isArray(result.employeeMatches)) {
      throw new Error('未能读取完整的工号校验结果，请重新校验。');
    }
    sourceLabel = result.sourceLabel;
    snapshotId = result.snapshotId;
    applyRosterMatches(rows, result.employeeMatches);
    loading = false;
    render();
    showValidationBanner();
  }

  async function loadTable(importer, label) {
    if (busy) return;
    const mine = ++version;
    if (importer) {
      rows = [];
      filename = label;
      filterMode = 'all';
    }
    snapshotId = '';
    sourceLabel = '';
    loading = true;
    announce(importer ? `正在读取「${label}」…` : '正在重新校验工号…');
    render();
    try {
      if (importer) {
        const imported = await importer();
        if (version !== mine) return;
        rows = imported;
      }
      await match(mine);
    } catch (error) {
      if (version !== mine) return;
      loading = false;
      for (const row of rows) row.needsMatch = false;
      announce(error.message || '名单读取或工号校验失败，请重试。', 'error');
      render();
    }
  }

  input.onchange = () => {
    const file = input.files?.[0];
    input.value = '';
    if (file) void loadTable(() => readRosterFile(file), file.name);
  };

  async function handleCloudImport() {
    const url = cloudUrlInput.value.trim();
    if (!url) {
      cloudUrlInput.focus();
      announce('请先粘贴飞书云文档链接（支持飞书电子表格、多维表格、云文档或知识库）。', 'warning');
      return;
    }
    if (!importCloudDoc) {
      announce('当前环境不支持读取飞书云文档。', 'error');
      return;
    }
    await loadTable(async () => {
      const doc = await importCloudDoc(url);
      if (!doc || !Array.isArray(doc.rows)) throw new Error('未能从飞书云文档读取到表格内容。');
      filename = `飞书云文档：${doc.title || '在线名单'}`;
      return parseRosterTable(doc.rows);
    }, '飞书云文档');
  }

  cloudParseBtn.onclick = () => { if (!loading && !busy) void handleCloudImport(); };
  cloudUrlInput.addEventListener('keydown', event => {
    if (event.key === 'Enter') {
      event.preventDefault();
      if (!loading && !busy) void handleCloudImport();
    }
  });

  retry.onclick = () => { if (!loading && !busy && rows.length) void loadTable(null, filename); };

  for (const btn of filterBtns) {
    btn.onclick = () => {
      filterMode = btn.dataset.xpFilter;
      updateFilterPills();
      applyRowVisibility();
    };
  }

  template.onclick = async () => {
    if (template.disabled || busy) return;
    template.disabled = true;
    try {
      const { createExcelTemplate } = await import('./offline-experience-excel.js?v=20261208-xp-upgrade');
      const bytes = await createExcelTemplate();
      const url = URL.createObjectURL(new Blob([bytes], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }));
      const link = document.createElement('a');
      link.href = url;
      link.download = '培训积分名单模板.xlsx';
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch {
      announce('Excel 模板暂未生成，请重试下载。', 'error');
    } finally {
      template.disabled = false;
    }
  };

  body.addEventListener('input', event => {
    if (loading || busy) return;
    const el = event.target;
    if (el.hasAttribute('data-xp-points')) {
      rows[Number(el.dataset.xpPoints)].points = el.value;
    } else if (el.hasAttribute('data-xp-emp')) {
      const row = rows[Number(el.dataset.xpEmp)];
      row.employeeNo = el.value;
      row.needsMatch = true;
      row.candidates = [];
    } else return;
    summarize();
  });

  body.addEventListener('click', event => {
    const button = event.target.closest('[data-xp-remove-row]');
    if (!button || loading || busy) return;
    rows.splice(Number(button.dataset.xpRemoveRow), 1);
    if (!rows.length) {
      snapshotId = '';
      announce('待发名单已清空，可重新上传文件或粘贴飞书云文档链接。');
    }
    render();
    if (rows.length && snapshotId) showValidationBanner();
  });

  body.addEventListener('keydown', event => {
    if (event.key !== 'Enter' || event.target.tagName !== 'INPUT') return;
    event.preventDefault();
    if (event.target.hasAttribute('data-xp-emp') && !busy && !loading) void loadTable(null, filename);
  });

  return {
    isReady,
    getSnapshotId: () => snapshotId,
    getSourceName: () => filename || '批量名单',
    getVerdict: () => verdict,
    getDraftRows: () => rows.map(({ employeeNo, displayName, points }) => ({ employeeNo, name: displayName, points })),
    loadSample(sampleRows, label = '演示名单') {
      return loadTable(
        async () => parseRosterTable([
          ['工号', '姓名', '线下积分'],
          ...sampleRows.map(r => [r.employeeNo ?? '', r.name ?? '', r.points ?? '']),
        ]),
        label,
      );
    },
    reset() {
      if (busy) return;
      version++;
      rows = [];
      snapshotId = sourceLabel = filename = '';
      filterMode = 'all';
      loading = false;
      announce('');
      render();
    },
    getRows() {
      if (!isReady()) throw new Error('没有可入账的有效工号记录，请先核对名单。');
      return verdict.reviewed
        .filter(item => item.valid && item.person)
        .map(({ person, points }) => {
          const out = { employeeNo: person.employeeNo, name: person.name, points };
          if (person.openId) out.openId = person.openId;
          if (person.id) out.learnerId = person.id;
          return out;
        });
    },
    getFailedRows() {
      return verdict.reviewed
        .filter(item => !item.valid)
        .map(({ row, issue }) => ({
          rowNumber: row.rowNumber,
          employeeNo: row.employeeNo || '（未填）',
          displayName: row.displayName || '—',
          points: row.points || '—',
          reason: issue || '校验未通过，未入账',
        }));
    },
    setBusy(value) {
      busy = Boolean(value);
      toggleControls();
    },
  };
}
