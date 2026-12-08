import { escapeHtml as esc, icon } from './core.js?v=20261030-member-action-spacing';
import { filterRecipients } from './pinyin-search.js?v=20261208-xp-upgrade';

const MAX_DROPDOWN_ITEMS = 80;

export function recipientKey(person) {
  if (!person) return '';
  if (person.key) return person.key;
  if (person.openId) return 'feishu:' + person.openId;
  if (person.id) return 'user:' + person.id;
  return '';
}

export function formatPersonMeta(person) {
  const emp = (person.employeeNo || person.detail || '').trim();
  const dept = (person.department || '').trim();
  return [emp ? `工号 ${emp}` : '', dept].filter(Boolean).join(' · ');
}

export function grantModes(mode) {
  return `<fieldset class="xp-mode"><legend class="xp-sr">发放方式</legend>
    <label><input type="radio" name="mode" value="single" ${mode === 'single' ? 'checked' : ''}><span>${icon('award', 16)}单人发放</span></label>
    <label><input type="radio" name="mode" value="list" ${mode === 'list' ? 'checked' : ''}><span>${icon('upload', 16)}批量导表发放</span></label>
  </fieldset>`;
}

export function singleFields(_learners = [], directory = null) {
  const syncBtn = directory?.enabled
    ? `<button type="button" class="xp-sync-directory-btn" data-xp-sync-dir title="从飞书通讯录同步最新人员名单">同步飞书通讯录</button>`
    : '';
  return `<div data-xp-single>
        <div class="xp-fields xp-single-fields">
          <div class="xp-field xp-recipient-field">
            <div class="xp-field-label-row">
              <label for="xp-recipient-search">发放对象</label>
              ${syncBtn}
            </div>
            <div class="xp-combobox" data-xp-combobox>
              <input id="xp-recipient-search" name="learnerSearch" type="text" autocomplete="off"
                placeholder="输入姓名、工号或拼音首字母（如 lzx）"
                role="combobox" aria-expanded="false" aria-autocomplete="list" aria-controls="xp-recipient-listbox">
              <button type="button" class="xp-combobox-clear" data-xp-clear-recipient aria-label="清除已选发放对象" hidden>×</button>
              <input type="hidden" name="learnerKey" value="">
              <div id="xp-recipient-listbox" class="xp-combobox-dropdown" role="listbox" data-xp-dropdown hidden></div>
            </div>
            <small class="xp-recipient-picked" data-xp-picked-meta></small>
          </div>
          <label class="xp-field">发放单位<select name="unit"><option value="xp">经验值</option><option value="points">线下积分</option></select></label>
          <label class="xp-field">发放数量<input name="amount" type="number" min="1" step="1" required placeholder="输入正整数"></label>
        </div><p class="xp-single-total" role="status"></p>
      </div>`;
}

export function bindSingleRecipientPicker(form, initialLearners = [], { onChange = () => {}, onSyncDirectory = null } = {}) {
  const box = form.querySelector('[data-xp-combobox]');
  if (!box) return { setLearners() {}, getSelected: () => null };
  const searchInput = box.querySelector('input[name="learnerSearch"]');
  const hiddenKey = box.querySelector('input[name="learnerKey"]');
  const clearBtn = box.querySelector('[data-xp-clear-recipient]');
  const dropdown = box.querySelector('[data-xp-dropdown]');
  const pickedMeta = form.querySelector('[data-xp-picked-meta]');
  const syncBtn = form.querySelector('[data-xp-sync-dir]');

  let learners = [];
  let byKey = new Map();
  let selected = null;
  let visibleMatches = [];
  let activeIndex = -1;
  let open = false;

  function indexLearners(list) {
    const labelCounts = new Map();
    for (const p of list) {
      const sig = [p.name, p.employeeNo || p.detail, p.department].filter(Boolean).join('|');
      labelCounts.set(sig, (labelCounts.get(sig) || 0) + 1);
    }
    learners = list.map(person => {
      const key = recipientKey(person);
      const sig = [person.name, person.employeeNo || person.detail, person.department].filter(Boolean).join('|');
      return { ...person, _key: key, _ambiguous: !person.openId && !person.employeeNo && (labelCounts.get(sig) || 0) > 1 };
    });
    byKey = new Map(learners.map(p => [p._key, p]));
    form._xpSelectedRecipient = selected ? byKey.get(selected._key) || null : null;
    selected = form._xpSelectedRecipient;
    if (!selected) hiddenKey.value = '';
    syncSelectedDisplay(false);
  }

  function syncSelectedDisplay(overwriteInput = true) {
    if (selected) {
      hiddenKey.value = selected._key;
      if (overwriteInput) {
        const emp = (selected.employeeNo || selected.detail || '').trim();
        searchInput.value = emp ? `${selected.name}（${emp}）` : selected.name;
      }
      clearBtn.hidden = false;
      const tags = [
        selected.isFeishu ? '飞书通讯录' : '本系统学员',
        formatPersonMeta(selected),
      ].filter(Boolean);
      pickedMeta.textContent = `已选：${selected.name}${tags.length ? ' · ' + tags.join(' · ') : ''}`;
    } else {
      hiddenKey.value = '';
      clearBtn.hidden = !searchInput.value;
      pickedMeta.textContent = learners.length
        ? `共 ${learners.length.toLocaleString('zh-CN')} 位可选成员（支持姓名、工号、拼音首字母过滤）`
        : '暂无可选人员，请先同步飞书通讯录';
    }
  }

  function closeDropdown() {
    open = false;
    activeIndex = -1;
    dropdown.hidden = true;
    searchInput.setAttribute('aria-expanded', 'false');
  }

  function choosePerson(person) {
    if (!person || person._ambiguous) return;
    selected = person;
    form._xpSelectedRecipient = person;
    syncSelectedDisplay(true);
    closeDropdown();
    onChange();
  }

  function renderDropdown() {
    const query = selected ? '' : searchInput.value;
    const filtered = filterRecipients(learners, query);
    visibleMatches = filtered.slice(0, MAX_DROPDOWN_ITEMS);
    if (activeIndex >= visibleMatches.length) activeIndex = visibleMatches.length - 1;

    if (!visibleMatches.length) {
      dropdown.innerHTML = `<div class="xp-combobox-empty">未找到匹配「${esc(searchInput.value.trim())}」的成员，请核对姓名、工号或同步飞书通讯录。</div>`;
    } else {
      const itemsHtml = visibleMatches.map((person, idx) => {
        const meta = formatPersonMeta(person);
        const badge = person.isFeishu
          ? '<span class="xp-person-tag xp-person-tag-feishu">飞书</span>'
          : '<span class="xp-person-tag">本地</span>';
        const disabledAttr = person._ambiguous ? 'data-disabled="true"' : '';
        const activeClass = idx === activeIndex ? ' is-active' : '';
        const selectedClass = selected && selected._key === person._key ? ' is-selected' : '';
        return `<div class="xp-combobox-option${activeClass}${selectedClass}" role="option"
          aria-selected="${Boolean(selected && selected._key === person._key)}"
          data-xp-option="${idx}" ${disabledAttr}>
          <div class="xp-combobox-option-main">
            <strong>${esc(person.name)}</strong>${badge}
            ${person._ambiguous ? '<span class="xp-person-warn">同名无工号待核对</span>' : ''}
          </div>
          ${meta ? `<small>${esc(meta)}</small>` : ''}
        </div>`;
      }).join('');
      const moreNote = filtered.length > MAX_DROPDOWN_ITEMS
        ? `<div class="xp-combobox-more">共匹配 ${filtered.length.toLocaleString('zh-CN')} 人，继续输入姓名、工号或拼音首字母可缩小范围</div>`
        : '';
      dropdown.innerHTML = itemsHtml + moreNote;
    }
    dropdown.hidden = false;
    open = true;
    searchInput.setAttribute('aria-expanded', 'true');
  }

  searchInput.addEventListener('focus', () => {
    if (searchInput.disabled) return;
    renderDropdown();
  });

  searchInput.addEventListener('click', () => {
    if (!open && !searchInput.disabled) renderDropdown();
  });

  searchInput.addEventListener('input', () => {
    if (selected) {
      selected = null;
      form._xpSelectedRecipient = null;
      hiddenKey.value = '';
    }
    activeIndex = 0;
    syncSelectedDisplay(false);
    renderDropdown();
    onChange();
  });

  searchInput.addEventListener('keydown', event => {
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      if (!open) renderDropdown();
      if (visibleMatches.length) {
        activeIndex = (activeIndex + 1) % visibleMatches.length;
        renderDropdown();
        dropdown.querySelector(`[data-xp-option="${activeIndex}"]`)?.scrollIntoView({ block: 'nearest' });
      }
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      if (!open) renderDropdown();
      if (visibleMatches.length) {
        activeIndex = activeIndex <= 0 ? visibleMatches.length - 1 : activeIndex - 1;
        renderDropdown();
        dropdown.querySelector(`[data-xp-option="${activeIndex}"]`)?.scrollIntoView({ block: 'nearest' });
      }
    } else if (event.key === 'Enter') {
      if (open) {
        event.preventDefault();
        const candidate = visibleMatches[activeIndex >= 0 ? activeIndex : 0];
        if (candidate && !candidate._ambiguous) choosePerson(candidate);
      }
    } else if (event.key === 'Escape') {
      if (open) {
        event.preventDefault();
        event.stopPropagation();
        closeDropdown();
      }
    }
  });

  dropdown.addEventListener('mousedown', event => {
    // Prevent input blur before selection click completes.
    event.preventDefault();
  });

  dropdown.addEventListener('click', event => {
    const option = event.target.closest('[data-xp-option]');
    if (!option || option.dataset.disabled === 'true') return;
    const person = visibleMatches[Number(option.dataset.xpOption)];
    if (person) choosePerson(person);
  });

  clearBtn.addEventListener('click', () => {
    if (searchInput.disabled) return;
    selected = null;
    form._xpSelectedRecipient = null;
    searchInput.value = '';
    syncSelectedDisplay(false);
    renderDropdown();
    searchInput.focus();
    onChange();
  });

  document.addEventListener('click', event => {
    if (!box.isConnected) return;
    if (!box.contains(event.target)) {
      closeDropdown();
      if (selected) syncSelectedDisplay(true);
    }
  });

  if (syncBtn && onSyncDirectory) {
    syncBtn.onclick = async () => {
      if (syncBtn.disabled) return;
      syncBtn.disabled = true;
      const originalText = syncBtn.textContent;
      syncBtn.textContent = '同步中…';
      try {
        const nextLearners = await onSyncDirectory();
        if (Array.isArray(nextLearners)) indexLearners(nextLearners);
      } finally {
        if (syncBtn.isConnected) {
          syncBtn.disabled = false;
          syncBtn.textContent = originalText;
        }
      }
    };
  }

  indexLearners(initialLearners);

  return {
    setLearners(nextLearners) {
      indexLearners(nextLearners);
      if (open) renderDropdown();
    },
    getSelected: () => selected,
  };
}

export function singleGrant(form) {
  const { unit, amount } = form.elements;
  const person = form._xpSelectedRecipient;
  const quantity = Number(amount?.value);
  const xp = unit?.value === 'xp' ? quantity : quantity * 10;
  if (!person || (!person.openId && !person.id) || !Number.isSafeInteger(quantity) || quantity <= 0 || !Number.isSafeInteger(xp)) {
    return null;
  }
  const row = { [unit.value]: quantity, name: person.name };
  if (person.openId) row.openId = person.openId;
  if (person.id) row.learnerId = person.id;
  if (person.employeeNo) row.employeeNo = person.employeeNo;
  return row;
}

export function showGrantMode(form) {
  const single = form.elements.mode.value === 'single';
  const list = form.querySelector('[data-xp-list]');
  list.hidden = single;
  list.disabled = single;
  const panel = form.querySelector('[data-xp-single]');
  panel.hidden = !single;
  for (const control of panel.querySelectorAll('select,input,button')) {
    if (control.hasAttribute('data-xp-clear-recipient')) continue;
    control.disabled = !single;
  }
  const row = singleGrant(form);
  panel.querySelector('[role=status]').textContent = row
    ? `将向「${row.name}」发放 ${(row.xp ?? row.points * 10).toLocaleString('zh-CN')} 经验`
    : '';
}
