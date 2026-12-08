import { escapeHtml as e } from './core.js?v=20261118-document-rubric';

const base = '/api/review-native/account-reset/accounts';

async function accountRequest(path, options = {}) {
  const response = await fetch(base + path, { credentials: 'same-origin', cache: 'no-store', ...options });
  const result = await response.json().catch(() => null);
  if (!response.ok || !result?.ok) {
    const error = new Error(result?.error || '账号服务暂时无法连接，请稍后重试。');
    error.status = response.status;
    throw error;
  }
  return result.data;
}

function accountIdentity(account) {
  const fields = [...account.identities, '账号编号 ' + account.accountCode];
  return `<strong>${e(account.name)}${account.isSelf ? '（本人）' : ''}</strong>
    <small>${fields.map(e).join(' · ')}</small>`;
}

export function openAccountReset({ openModal, closeModal, currentUser, canResetOthers, onReset }) {
  const guidance = canResetOthers ? '按姓名查询本组织的学员，核对账号后查看重置范围。' : '可重置你自己的学员账号。请先查询并核对身份。';
  openModal(`<div class="modal-heading"><h2 id="account-reset-title">重置账号数据</h2></div>
    <div class="account-reset-body"></div>`, modal => {
    modal.classList.add('account-reset-dialog');
    modal.setAttribute('aria-labelledby', 'account-reset-title');
    const body = modal.querySelector('.account-reset-body');
    let query = canResetOthers ? '' : currentUser.name;
    let matches = null;
    let hasMore = false;
    let revision = 0;
    let changed = false;
    modal.addEventListener('review-close', () => {
      revision++;
      if (changed) onReset();
    }, { once: true });

    function searchView() {
      const requestNumber = ++revision;
      body.innerHTML = `<p class="account-reset-hint">${guidance}</p>
        <form class="account-reset-search">
          <label for="account-reset-name">学员姓名</label>
          <div><input id="account-reset-name" maxlength="120" autocomplete="off" placeholder="输入姓名" value="${e(query)}" required>
          <button class="btn btn-primary" type="submit">查询</button></div>
        </form>
        <p class="account-reset-status" role="status"></p><div class="account-reset-results"></div>
        <button class="btn btn-secondary" type="button" data-more hidden>显示更多账号</button>`;
      const input = body.querySelector('input');
      const form = body.querySelector('form');
      const status = body.querySelector('[role=status]');
      const results = body.querySelector('.account-reset-results');
      const more = body.querySelector('[data-more]');
      let searchNumber = 0;

      function showMatches() {
        status.textContent = matches === null ? '' : matches.length ? `已列出 ${matches.length} 个匹配账号` : '未找到匹配的学员，请核对姓名。';
        more.hidden = !hasMore;
        more.disabled = false;
        results.innerHTML = (matches || []).map((account, index) =>
          `<button class="account-reset-account" type="button" data-account="${index}">
            <span>${accountIdentity(account)}</span><span class="account-reset-action">查看范围</span>
          </button>`).join('');
      }
      showMatches();
      results.onclick = event => {
        const choice = event.target.closest('[data-account]');
        if (choice && results.contains(choice)) preview(matches[Number(choice.dataset.account)]);
      };
      input.oninput = () => {
        searchNumber++;
        query = input.value;
        matches = null;
        hasMore = false;
        showMatches();
      };
      async function searchAccounts(append) {
        query = input.value.trim();
        if (!query) { input.focus(); return; }
        const search = ++searchNumber;
        if (!append) {
          matches = null;
          hasMore = false;
          showMatches();
        }
        more.disabled = true;
        status.textContent = '正在查询…';
        try {
          const data = await accountRequest('?' + new URLSearchParams({ q: query, offset: String(matches?.length || 0) }));
          if (requestNumber !== revision || search !== searchNumber) return;
          matches = [...(matches || []), ...data.items];
          hasMore = data.hasMore;
          showMatches();
        } catch (error) {
          if (requestNumber === revision && search === searchNumber) {
            more.disabled = false;
            status.textContent = error.message;
          }
        }
      }
      form.onsubmit = event => {
        event.preventDefault();
        void searchAccounts(false);
      };
      more.onclick = () => void searchAccounts(true);
      queueMicrotask(() => { if (input.isConnected) input.focus(); });
    }

    async function preview(account) {
      const requestNumber = ++revision;
      const path = '/' + encodeURIComponent(account.id);
      body.innerHTML = `<div class="account-reset-selected">${accountIdentity(account)}</div>
        <p role="status">正在读取重置范围…</p><button type="button" class="btn btn-secondary" data-back>重新选择</button>`;
      body.querySelector('[data-back]').onclick = searchView;
      let data;
      try {
        data = await accountRequest(path + '/preview');
      } catch (error) {
        if (requestNumber === revision) body.querySelector('[role=status]').textContent = error.message;
        return;
      }
      if (requestNumber !== revision) return;
      const target = data.account;
      let key = crypto.randomUUID();
      let lastSelectionKey = '';
      body.innerHTML = `<div class="account-reset-selected">${accountIdentity(target)}</div>
        <section aria-labelledby="account-reset-scope">
          <div class="account-reset-scope-head">
            <h3 id="account-reset-scope">本次重置范围</h3>
            <button type="button" class="account-reset-toggle-all" data-toggle-all>全选</button>
          </div>
          <div class="account-reset-sections" role="group" aria-labelledby="account-reset-scope">${data.sections.map(section =>
            `<label class="account-reset-section-row">
              <span class="account-reset-section-label">${e(section.label)}</span>
              <span class="account-reset-section-meta">
                <strong class="account-reset-section-count">${e(section.count)}</strong>
                <input type="checkbox" data-section="${e(section.key)}" value="${e(section.key)}" aria-label="重置${e(section.label)}">
              </span>
            </label>`).join('')}</div>
        </section>
        <p class="account-reset-hint">勾选需要重置的项目，未勾选的项目保留原数据不变。原手机号、飞书绑定和管理权限继续有效，已兑换的徽章及商城积分保留。</p>
        <label class="account-reset-confirm"><input type="checkbox" data-confirm>我已核对身份，确认重置「${e(target.name)}」已勾选的学习数据</label>
        <p class="account-reset-status" role="alert"></p>
        <div class="modal-actions"><button class="btn btn-secondary" type="button" data-back>返回选择</button>
          <button class="btn btn-secondary" type="button" data-reload hidden>重新预览</button>
          <button class="btn account-reset-submit" type="button" data-apply disabled>请先勾选重置项</button></div>`;
      const sectionBoxes = [...body.querySelectorAll('input[data-section]')];
      const toggleAll = body.querySelector('[data-toggle-all]');
      const checkbox = body.querySelector('input[data-confirm]');
      const apply = body.querySelector('[data-apply]');
      const back = body.querySelector('[data-back]');
      const reload = body.querySelector('[data-reload]');
      const status = body.querySelector('[role=alert]');
      const labelsByKey = new Map(data.sections.map(section => [section.key, section.label]));

      function selectedKeys() {
        return sectionBoxes.filter(box => box.checked).map(box => box.value);
      }

      function syncControls() {
        const chosen = selectedKeys();
        const selectionKey = chosen.join(',');
        if (selectionKey !== lastSelectionKey) {
          lastSelectionKey = selectionKey;
          key = crypto.randomUUID();
        }
        const allChecked = sectionBoxes.length > 0 && chosen.length === sectionBoxes.length;
        toggleAll.textContent = allChecked ? '取消全选' : '全选';
        apply.textContent = chosen.length ? `确认重置（已选 ${chosen.length} 项）` : '请先勾选重置项';
        apply.disabled = !(chosen.length > 0 && checkbox.checked);
      }

      back.onclick = searchView;
      reload.onclick = () => preview(account);
      toggleAll.onclick = () => {
        const shouldCheck = selectedKeys().length !== sectionBoxes.length;
        sectionBoxes.forEach(box => { box.checked = shouldCheck; });
        syncControls();
      };
      sectionBoxes.forEach(box => { box.onchange = syncControls; });
      checkbox.onchange = syncControls;
      syncControls();
      sectionBoxes[0]?.focus();

      apply.onclick = async () => {
        const chosen = selectedKeys();
        if (apply.disabled || !checkbox.checked || !chosen.length) return;
        modal.dataset.operationPending = 'true';
        const setDisabled = flag => {
          apply.disabled = checkbox.disabled = back.disabled = toggleAll.disabled = flag;
          sectionBoxes.forEach(box => { box.disabled = flag; });
        };
        setDisabled(true);
        apply.textContent = '重置中…';
        status.textContent = '';
        try {
          await accountRequest(path + '/reset', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'Idempotency-Key': key },
            body: JSON.stringify({
              confirmedAccountId: target.id,
              previewToken: data.previewToken,
              sections: chosen,
            }),
          });
          changed = true;
          modal.dataset.operationPending = 'false';
          const summary = chosen.length === sectionBoxes.length
            ? '全部学习板块已重置'
            : `已重置：${chosen.map(item => labelsByKey.get(item) || item).join('、')}；未勾选的数据已保留`;
          body.innerHTML = `<div role="status"><h3>账号数据已按勾选重置</h3>
            <p class="account-reset-hint">「${e(target.name)}」${e(summary)}。</p></div>
            <div class="modal-actions">
              <button class="btn btn-secondary" type="button" data-again>查看最新范围</button>
              <button class="btn btn-primary" type="button" data-done>完成</button>
            </div>`;
          const again = body.querySelector('[data-again]');
          const done = body.querySelector('[data-done]');
          again.onclick = () => preview(target);
          done.onclick = closeModal;
          done.focus();
        } catch (error) {
          modal.dataset.operationPending = 'false';
          back.disabled = false;
          status.textContent = error.message;
          if (error.status === 409 || error.status === 410) {
            syncControls();
            setDisabled(true);
            back.disabled = false;
            reload.hidden = false;
            reload.focus();
          } else {
            setDisabled(false);
            syncControls();
            apply.focus();
          }
        }
      };
    }
    searchView();
  });
}
