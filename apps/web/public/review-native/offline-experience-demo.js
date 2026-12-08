import { escapeHtml as esc, icon } from './core.js?v=20261030-member-action-spacing';
import { bindGrantRoster } from './offline-experience-roster.js?v=20261208-xp-upgrade';
import {
  bindSingleRecipientPicker,
  grantModes,
  showGrantMode,
  singleFields,
  singleGrant,
} from './offline-experience-modes.js?v=20261208-xp-upgrade';

const demoContacts = [
  { id: 'demo:1', openId: 'ou_demo_1', key: 'feishu:ou_demo_1', employeeNo: 'MCE00001001', detail: 'MCE00001001', name: '张三', department: '平台中心 / 产品部', isFeishu: true },
  { id: 'demo:2', openId: 'ou_demo_2', key: 'feishu:ou_demo_2', employeeNo: 'MCE00001002', detail: 'MCE00001002', name: '李四', department: '平台中心 / 开发部', isFeishu: true },
  { id: 'demo:3', openId: 'ou_demo_3', key: 'feishu:ou_demo_3', employeeNo: 'MCE00001003', detail: 'MCE00001003', name: '张三', department: '交付中心 / 运营部', isFeishu: true },
  { id: 'demo:4', openId: 'ou_demo_4', key: 'feishu:ou_demo_4', employeeNo: 'MCE00001352', detail: 'MCE00001352', name: '李忠旭', department: '产品开发部', isFeishu: true },
];

const sample = [
  { employeeNo: 'MCE00001001', name: '张三', points: 2 },
  { employeeNo: 'MCE00001002', name: '李四', points: 3 },
  { employeeNo: 'MCE99999999', name: '王五', points: 2 },
];
const storageKey = 'journey:experience:feishu-demo:last-grant:v1';

export function simulatedEmployeeDirectory(employeeNos) {
  const byEmp = new Map(demoContacts.map(c => [c.employeeNo.toLowerCase(), c]));
  const employeeMatches = employeeNos.map(emp => {
    const match = byEmp.get(String(emp).trim().toLowerCase());
    return { employeeNo: emp, candidates: match ? [match] : [] };
  });
  return {
    source: 'demo',
    sourceLabel: `模拟飞书通讯录 · 共 ${demoContacts.length} 位在职成员`,
    snapshotId: 'demo-only',
    employeeMatches,
  };
}

let latestRecords = [];
function readRecords() {
  try {
    const value = JSON.parse(sessionStorage.getItem(storageKey) || '[]');
    if (Array.isArray(value)) latestRecords = value;
  } catch { /* Keep in-memory history when browser storage is unavailable. */ }
  return latestRecords;
}

function saveRecords(records) {
  latestRecords = [...records, ...readRecords()];
  try { sessionStorage.setItem(storageKey, JSON.stringify(latestRecords)); } catch { /* Keep in tab. */ }
}

export function bindExperienceDemo(root, { rows, batch, reason, mode, historyPanel, failureReviewPanel = () => '', exit }) {
  root.innerHTML = `<section class="xp-panel xp-demo-panel" aria-labelledby="xp-demo-heading">
    <div class="xp-heading-row"><h2 id="xp-demo-heading">经验发放演示</h2><button class="btn btn-secondary" type="button" data-xp-exit>退出模拟</button></div>
    <p class="xp-demo-note">可按姓名、工号或拼音首字母搜索模拟飞书成员直接发放，也可上传表格或粘贴飞书云文档链接按「工号」批量校验发放。演示记录仅保存在当前标签页。</p>
    <form><fieldset class="xp-controls">
      ${grantModes(mode)}
      <div class="xp-fields xp-batch-fields">
        <label class="xp-field">培训批次<input name="batch" required maxlength="100" value="${esc(batch || '入职培训演示')}"></label>
        <label class="xp-field">发放事由<input name="reason" required maxlength="240" value="${esc(reason || '完成线下培训')}"></label>
      </div>
      <fieldset class="xp-controls" data-xp-list></fieldset>
      ${singleFields(demoContacts, { enabled: false })}
      <div class="xp-footer"><button type="submit" class="btn btn-primary" disabled>${icon('send', 16)}<span>确认模拟发放</span></button></div>
    </fieldset></form></section>
    <div data-xp-demo-result role="status"></div>
    <div data-xp-demo-failures></div>
    <div data-xp-demo-history></div>`;

  const form = root.querySelector('form');
  const submit = form.querySelector('[type=submit]');
  const submitLabel = submit.querySelector('span');
  const result = root.querySelector('[data-xp-demo-result]');
  const failuresBox = root.querySelector('[data-xp-demo-failures]');
  const history = root.querySelector('[data-xp-demo-history]');
  const exitButton = root.querySelector('[data-xp-exit]');
  exitButton.onclick = exit;

  let demoFailures = [];
  function renderHistory() {
    failuresBox.innerHTML = failureReviewPanel(demoFailures);
    failuresBox.querySelector('[data-clear-all-failures]')?.addEventListener('click', () => {
      demoFailures = [];
      renderHistory();
    });
    failuresBox.querySelectorAll('[data-dismiss-failure]').forEach(btn => {
      btn.onclick = () => {
        demoFailures.splice(Number(btn.dataset.dismissFailure), 1);
        renderHistory();
      };
    });
    history.innerHTML = historyPanel({ grants: readRecords(), canGrant: true }, true);
  }
  renderHistory();

  let roster;
  const holder = root.querySelector('[data-xp-list]');
  const isList = () => form.elements.mode.value === 'list';

  function update() {
    showGrantMode(form);
    if (isList() && roster) {
      const v = roster.getVerdict();
      submitLabel.textContent = v.validCount > 0 && v.failedCount > 0
        ? `确认模拟发放（入账 ${v.validCount} 人，跳过 ${v.failedCount} 条失败行）`
        : '确认模拟发放';
    } else {
      submitLabel.textContent = '确认模拟发放';
    }
    submit.disabled = !(isList() ? roster?.isReady() : singleGrant(form));
  }

  bindSingleRecipientPicker(form, demoContacts, { onChange: update });
  form.addEventListener('input', update);
  form.addEventListener('change', update);

  roster = bindGrantRoster(holder, {
    isSimulation: () => true,
    async matchEmployeeNos(employeeNos) {
      await new Promise(resolve => setTimeout(resolve, 350));
      return simulatedEmployeeDirectory(employeeNos);
    },
    async importCloudDoc(url) {
      await new Promise(resolve => setTimeout(resolve, 350));
      if (!/^https:\/\/[^/]+\.(feishu\.cn|larksuite\.com)\//i.test(url)) {
        throw new Error('请输入有效的飞书云文档链接（*.feishu.cn）。');
      }
      return {
        title: '演示飞书在线表格',
        kind: 'sheets',
        rows: [
          ['工号', '姓名', '线下积分'],
          ['MCE00001001', '张三', '2'],
          ['MCE00001003', '张三', '4'],
          ['MCE99999999', '不存在示例', '1'],
        ],
      };
    },
    onChange: update,
  });

  const custom = rows.length > 0 && rows.some(r => r.employeeNo);
  const initialRows = custom ? rows : sample;
  function start() {
    result.replaceChildren();
    form.hidden = false;
    return roster.loadSample(initialRows, custom ? '已导入名单' : '示例名单（含 1 条失败行演示）');
  }

  form.onsubmit = event => {
    event.preventDefault();
    if (form.hidden || submit.disabled || !form.reportValidity()) return;
    const time = new Date().toISOString();
    const list = isList();
    const selected = list ? roster.getRows() : [singleGrant(form)];
    const failedRows = list ? roster.getFailedRows() : [];
    const batchName = form.elements.batch.value.trim();
    const grants = selected.map(row => {
      const person = demoContacts.find(p => p.openId === row.openId || p.id === row.learnerId) || row;
      return {
        name: person.name,
        employeeNo: person.employeeNo || '',
        department: person.department || '',
        points: row.points ?? null,
        xp: row.xp ?? row.points * 10,
        batch: batchName,
        reason: form.elements.reason.value.trim(),
        by: '模拟管理员',
        time,
      };
    });
    saveRecords(grants);
    if (list && failedRows.length > 0) {
      demoFailures = [{
        batch: batchName,
        source: roster.getSourceName(),
        time,
        added: grants.length,
        skipped: 0,
        failedRows,
      }, ...demoFailures];
    }
    form.hidden = true;
    const total = grants.reduce((sum, row) => sum + row.xp, 0);
    const failNote = failedRows.length ? `（另有 ${failedRows.length} 行工号不存在未入账，见下方失败行回看）` : '';
    result.innerHTML = `<div class="xp-demo-receipt"><div>${icon('checkCircle', 20)}<strong>模拟发放完成</strong><span>已入账 ${grants.length} 人，共 ${total.toLocaleString('zh-CN')} 经验${esc(failNote)}</span></div><button class="btn btn-secondary" type="button">再试一次</button></div>`;
    result.querySelector('button').onclick = start;
    renderHistory();
  };
  void start();
}
