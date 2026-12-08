import { experienceRequest as request } from './experience-request.js';
import { escapeHtml as esc, icon } from './core.js?v=20261030-member-action-spacing';

import { bindGrantRoster } from './offline-experience-roster.js?v=20261208-xp-upgrade';
import { bindExperienceDemo } from './offline-experience-demo.js?v=20261208-xp-upgrade';
import {
  bindSingleRecipientPicker,
  grantModes,
  showGrantMode,
  singleFields,
  singleGrant,
} from './offline-experience-modes.js?v=20261208-xp-upgrade';

const endpoint = '/api/review-native/experience';
const failureStorageKey = 'journey:experience:batch-failures:v1';
const formatNumber = number => Number(number).toLocaleString('zh-CN');

function readFailureReports() {
  try {
    const parsed = JSON.parse(sessionStorage.getItem(failureStorageKey) || '[]');
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function saveFailureReports(reports) {
  try {
    sessionStorage.setItem(failureStorageKey, JSON.stringify(reports.slice(0, 10)));
  } catch {
    /* Keep in-memory state if sessionStorage is unavailable. */
  }
}

function grantPanel(data) {
  const heading = `<div class="xp-heading-row"><h2 id="xp-grant-heading">发放经验</h2><button class="btn btn-secondary xp-demo-entry" type="button" data-xp-open-demo>${icon('eye', 16)}发放演示</button></div>`;
  return `<section class="xp-panel" aria-labelledby="xp-grant-heading">${heading}
    <form id="xp-grant"><fieldset class="xp-controls">
      ${grantModes('single')}
      <div class="xp-fields xp-batch-fields">
        <label class="xp-field">培训批次<input name="batch" required maxlength="100" placeholder="例如：11 月入职培训第一批"></label>
        <label class="xp-field">发放事由<input name="reason" required maxlength="240" placeholder="例如：完成线下入职培训"></label>
      </div>
      <fieldset class="xp-controls" data-xp-list disabled hidden></fieldset>
      ${singleFields(data.learners, data.directory)}
      <p class="xp-error" data-xp-error role="alert" hidden></p>
      <div class="xp-footer"><button type="submit" class="btn btn-primary" disabled>${icon('send', 16)}<span>确认发放经验</span></button></div>
    </fieldset></form></section>`;
}

export function failureReviewPanel(reports) {
  if (!reports?.length) return '';
  const blocks = reports.map((report, idx) => {
    const date = new Date(report.time);
    const time = Number.isNaN(date.valueOf()) ? '—' : date.toLocaleString('zh-CN', { hour12: false });
    const rowsHtml = (report.failedRows || []).map(item => `
      <tr data-tone="error">
        <td class="xp-numeric">第 ${esc(item.rowNumber)} 行</td>
        <td><strong>${esc(item.employeeNo)}</strong></td>
        <td>${esc(item.displayName)}</td>
        <td class="xp-numeric">${esc(item.points)}</td>
        <td><span class="xp-roster-status" data-tone="error">${esc(item.reason)}</span></td>
      </tr>`).join('');
    return `<article class="xp-failure-report" data-failure-report="${idx}">
      <div class="xp-failure-report-head">
        <div>
          <strong>批次：${esc(report.batch)}</strong>
          <small>${esc(report.source || '批量导入')} · ${esc(time)} · 已入账 ${formatNumber(report.added)} 人，失败未入账 ${formatNumber(report.failedRows.length)} 行</small>
        </div>
        <button type="button" class="btn btn-ghost xp-failure-dismiss" data-dismiss-failure="${idx}">收起此批次</button>
      </div>
      <div class="xp-table-scroll" role="region" aria-label="失败未入账明细" tabindex="0">
        <table class="xp-failure-table">
          <thead><tr>
            <th scope="col">原表行号</th>
            <th scope="col">工号</th>
            <th scope="col">表内姓名</th>
            <th scope="col" class="xp-numeric">填写积分</th>
            <th scope="col">失败原因（未入账）</th>
          </tr></thead>
          <tbody>${rowsHtml}</tbody>
        </table>
      </div>
    </article>`;
  }).join('');

  return `<section class="xp-panel xp-failure-panel" aria-labelledby="xp-failure-heading">
    <div class="xp-heading-row">
      <div>
        <h2 id="xp-failure-heading">批量导入失败行回看（未入账）</h2>
        <small class="xp-failure-subtitle">以下记录因工号不存在或数据校验未通过，系统未予入账，可核对工号后重新补发。</small>
      </div>
      <button type="button" class="btn btn-secondary" data-clear-all-failures>清空回看记录</button>
    </div>
    <div class="xp-failure-list">${blocks}</div>
  </section>`;
}

function historyPanel({ grants }, demo = false) {
  const rows = grants.map(grant => {
    const date = new Date(grant.time);
    const time = Number.isNaN(date.valueOf()) ? '—' : date.toLocaleString('zh-CN', { hour12: false });
    const sub = [grant.employeeNo ? `工号 ${grant.employeeNo}` : '', grant.department || ''].filter(Boolean).join(' · ');
    return `<tr><td><strong>${esc(grant.name)}</strong>${sub ? `<small>${esc(sub)}</small>` : ''}</td>
      <td><strong>${esc(grant.batch)}</strong><small>${esc(grant.reason)}</small></td>
      <td class="xp-numeric">${grant.points == null ? '—' : formatNumber(grant.points)}</td>
      <td class="xp-numeric xp-earned">+${formatNumber(grant.xp ?? grant.points * 10)}</td>
      <td>${esc(grant.by)}</td><td class="xp-date">${esc(time)}</td></tr>`;
  }).join('');
  const title = demo ? '模拟发放记录' : '发放记录';
  const headingId = demo ? 'xp-demo-history-heading' : 'xp-history-heading';
  return `<section class="xp-panel" aria-labelledby="${headingId}">
    <div class="xp-heading-row"><h2 id="${headingId}">${title}</h2><span class="xp-count">${formatNumber(grants.length)} 条记录</span></div>
    ${rows ? `<div class="xp-table-scroll" role="region" aria-label="${title}" tabindex="0"><table class="xp-history-table"><thead><tr>
      <th scope="col">学员</th><th scope="col">培训批次 / 事由</th><th scope="col" class="xp-numeric">线下积分</th><th scope="col" class="xp-numeric">发放经验</th><th scope="col">操作人</th><th scope="col">发放时间</th>
      </tr></thead><tbody>${rows}</tbody></table></div>` : `<div class="xp-empty">${icon('clock', 22)}<p>暂无${title}</p></div>`}
  </section>`;
}

function bindGrantForm(form, data, ui, { onIssued, onFailureReport }) {
  const { batch, reason } = form.elements;
  const submit = form.querySelector('[type=submit]');
  const submitLabel = submit.querySelector('span');
  const notice = form.querySelector('[data-xp-error]');
  const listPanel = form.querySelector('[data-xp-list]');
  const isList = () => form.elements.mode.value === 'list';
  let busy = false;
  let roster;

  function update() {
    showGrantMode(form);
    if (!busy) {
      if (isList() && roster) {
        const v = roster.getVerdict();
        submitLabel.textContent = v.validCount > 0 && v.failedCount > 0
          ? `确认发放经验（入账 ${v.validCount} 人，跳过 ${v.failedCount} 条失败行）`
          : '确认发放经验';
      } else {
        submitLabel.textContent = '确认发放经验';
      }
    }
    submit.disabled = busy || !(isList() ? roster?.isReady() : singleGrant(form));
  }

  bindSingleRecipientPicker(form, data.learners || [], {
    onChange: update,
    async onSyncDirectory() {
      try {
        const synced = await request({}, endpoint + '/directory/sync');
        const count = synced?.learners?.length ?? 0;
        ui.toast(`飞书通讯录已同步（共 ${formatNumber(count)} 位可选成员）`);
        return synced.learners;
      } catch (error) {
        if (error.status === 403 && form.isConnected) ui.denyExperience();
        else ui.toast(error.message || '同步飞书通讯录失败', 'error');
        return null;
      }
    },
  });

  roster = bindGrantRoster(listPanel, {
    matchEmployeeNos: async employeeNos => {
      try { return await request({ employeeNos }, endpoint + '/directory'); }
      catch (error) { if (error.status === 403 && form.isConnected) ui.denyExperience(); throw error; }
    },
    importCloudDoc: async url => {
      try { return await request({ url }, endpoint + '/cloud-doc'); }
      catch (error) { if (error.status === 403 && !error.message.includes('云文档') && form.isConnected) ui.denyExperience(); throw error; }
    },
    onChange: update,
  });

  function setMode() {
    notice.hidden = true;
    update();
  }
  for (const choice of form.querySelectorAll('input[name=mode]')) choice.onchange = setMode;
  form.addEventListener('input', () => { notice.hidden = true; update(); });
  setMode();

  form.onsubmit = async event => {
    event.preventDefault();
    if (busy || submit.disabled || !form.reportValidity()) return;
    notice.hidden = true;
    try {
      const list = isList();
      const rows = list ? roster.getRows() : [singleGrant(form)];
      const failedRows = list ? roster.getFailedRows() : [];
      const sourceName = list ? roster.getSourceName() : '';
      const batchName = batch.value.trim();
      const body = {
        action: 'grant',
        batch: batchName,
        reason: reason.value.trim(),
        mode: list ? 'list' : 'single',
        rows,
      };
      if (list) body.snapshotId = roster.getSnapshotId();
      busy = true;
      form.closest('.xp-panel').querySelector('[data-xp-open-demo]').disabled = true;
      form.querySelector('.xp-controls').disabled = true;
      roster.setBusy(true);
      submitLabel.textContent = '正在发放…';
      update();
      const result = await request(body);
      if (list && failedRows.length > 0) {
        onFailureReport({
          batch: batchName,
          source: sourceName,
          time: new Date().toISOString(),
          added: result.added,
          skipped: result.skipped,
          failedRows,
        });
      }
      const message = result.added ? `已向 ${result.added} 位学员发放经验` : '该名单有效人员已完成发放';
      const skipMsg = result.skipped ? `，${result.skipped} 条同批次已发记录已跳过` : '';
      const failMsg = failedRows.length ? `，${failedRows.length} 条工号校验失败未入账（可在下方回看原因）` : '';
      ui.toast(message + skipMsg + failMsg);
      if (form.isConnected) await onIssued();
    } catch (error) {
      if (error.status === 403 && form.isConnected) { ui.denyExperience(); return; }
      notice.textContent = error.message;
      notice.hidden = false;
    } finally {
      if (form.isConnected) {
        busy = false;
        form.closest('.xp-panel').querySelector('[data-xp-open-demo]').disabled = false;
        form.querySelector('.xp-controls').disabled = false;
        roster.setBusy(false);
        update();
      }
    }
  };
  return roster;
}

export async function bindOfflineExperience(root, ui) {
  const page = document.createElement('div');
  page.className = 'xp-workspace';
  page.innerHTML = `<header class="xp-page-heading"><div><h1>经验管理</h1><p>每 1 线下积分可发放 10 经验 · 已对接飞书通讯录</p></div><span data-xp-identity></span></header>
    <div class="xp-sections" data-xp-live><p role="status">正在读取经验管理数据…</p></div>
    <div class="xp-sections" data-xp-demo hidden></div>`;
  root.replaceChildren(page);
  const live = page.querySelector('[data-xp-live]');
  const demo = page.querySelector('[data-xp-demo]');
  const identity = page.querySelector('[data-xp-identity]');
  let form, roster;
  let failureReports = readFailureReports();

  function bindFailureEvents() {
    live.querySelector('[data-clear-all-failures]')?.addEventListener('click', () => {
      failureReports = [];
      saveFailureReports(failureReports);
      live.querySelector('.xp-failure-panel')?.remove();
    });
    live.querySelectorAll('[data-dismiss-failure]').forEach(btn => {
      btn.onclick = () => {
        const idx = Number(btn.dataset.dismissFailure);
        failureReports.splice(idx, 1);
        saveFailureReports(failureReports);
        const holder = live.querySelector('[data-xp-failures-slot]');
        if (holder) {
          holder.innerHTML = failureReviewPanel(failureReports);
          bindFailureEvents();
        }
      };
    });
  }

  function addFailureReport(report) {
    failureReports = [report, ...failureReports].slice(0, 10);
    saveFailureReports(failureReports);
  }

  function toggleDemo(active, mode = 'single') {
    const url = new URL(location.href);
    if (active) url.searchParams.set('demo', mode === 'list' ? 'feishu' : 'single');
    else url.searchParams.delete('demo');
    window.history.replaceState(window.history.state, '', url);
    live.hidden = active;
    demo.hidden = !active;
    identity.hidden = active;
    if (active) {
      bindExperienceDemo(demo, {
        rows: roster?.getDraftRows() ?? [],
        batch: form?.elements.batch.value,
        reason: form?.elements.reason.value,
        mode,
        historyPanel,
        failureReviewPanel,
        exit: () => toggleDemo(false),
      });
    } else {
      demo.replaceChildren();
      const entry = live.querySelector('[data-xp-open-demo]');
      if (entry) entry.focus();
      else void load();
    }
  }

  async function load() {
    try {
      const data = await request();
      if (!page.isConnected) return;
      if (!data.canGrant) { ui.denyExperience(); return; }
      identity.textContent = '当前身份 · ' + data.current.name;
      live.innerHTML = grantPanel(data)
        + `<div data-xp-failures-slot>${failureReviewPanel(failureReports)}</div>`
        + historyPanel(data);
      bindFailureEvents();
      form = live.querySelector('#xp-grant');
      roster = form && bindGrantForm(form, data, ui, {
        onIssued: load,
        onFailureReport: addFailureReport,
      });
      live.querySelector('[data-xp-open-demo]').onclick = () => toggleDemo(true, form?.elements.mode.value);
    } catch (error) {
      if (!page.isConnected) return;
      if (error.status === 403) { ui.denyExperience(); return; }
      live.innerHTML = `<div class="xp-panel"><p role="alert">${esc(error.message)}</p><button type="button" class="btn btn-secondary">重新读取</button></div>`;
      live.querySelector('button').onclick = load;
    }
  }

  const initialDemo = new URL(location.href).searchParams.get('demo');
  await load();
  if (page.isConnected && form && (initialDemo === 'feishu' || initialDemo === 'single')) {
    toggleDemo(true, initialDemo === 'feishu' ? 'list' : 'single');
  }
}
