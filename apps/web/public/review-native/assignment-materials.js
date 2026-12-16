import { escapeHtml as e } from './core.js?v=20261030-member-action-spacing';

export const fileLimit = 4 * 1024 * 1024;
const linkKindsList = [['link', '学习链接'], ['form', '表单考试'], ['document', '云文档或文档链接']];
const linkKindBadge = kind => ({ link: '学习链接', form: '表单考试', document: '云文档' }[kind] || '云文档');

export function homeworkLink(raw) {
  const value = String(raw || '').trim();
  if (!/^https?:\/\//i.test(value) || /[\s\\\u0000-\u001f\u007f]/.test(value) || value.length > 4000) return '';
  try {
    const url = new URL(value);
    return url.hostname && !url.username && !url.password ? url.href : '';
  } catch { return ''; }
}

export function isAcademyFormLink(url, kind) {
  if (kind === 'form') return true;
  const safe = homeworkLink(url);
  if (!safe) return false;
  const {hostname, pathname} = new URL(safe);
  return /(?:^|\.)(?:feishu\.cn|larksuite\.com)\.*$/.test(hostname) &&
    /^\/share\/base\/form\/[^/]+\/*$/.test(pathname);
}

function* formTitles(work) {
  for (const [index, url] of (work.links || []).entries()) {
    if (!isAcademyFormLink(url, work.linkKinds?.[url])) continue;
    const title = (work.linkTitles?.[url] || '').trim();
    yield {title, selector:`[data-brief-item-title="${index}"]`};
  }
}

export function formTitleIssues(work, used = new Set()) {
  const issues = [];
  for (const {title, selector} of formTitles(work)) {
    if (!title) issues.push({selector, message:'请填写飞书表单的材料名称，须与飞书成绩表中的「套题」完全一致。'});
    else if (used.has(title)) issues.push({selector, message:`材料名称「${title}」重复，请使用不同的名称。`});
    else used.add(title);
  }
  return issues;
}

// The workspace proxy returns plain messages, including conflicts with other courses.
export function formTitleServerIssue(work, message) {
  const conflict = /^材料名称「(.+)」(?:已被其他作业使用|重复)/u.exec(message);
  if (!conflict) return;
  for (const {title, selector} of formTitles(work)) {
    if (title === conflict[1]) return {selector, message};
  }
}

export function assignmentMaterials(scope = 'academy') {
  const academy = scope === 'academy';
  return `<section class="assignment-materials" data-brief-tools aria-label="作业材料">
    <strong>作业材料</strong>
    <div class="brief-buttons">
      <button type="button" class="ac-btn ac-btn-secondary" data-brief-link aria-expanded="true">添加云文档链接</button>
      <button type="button" class="ac-btn ac-btn-secondary" data-brief-pick="image">上传图片</button>
      <button type="button" class="ac-btn ac-btn-secondary" data-brief-pick="file">上传文件</button>
      <input hidden multiple type="file" accept="image/*" data-brief-input="image" aria-label="选择作业图片">
      <input hidden multiple type="file" data-brief-input="file" aria-label="选择作业文件">
    </div>
    <details class="aw-series-links brief-link-details" open data-brief-link-editor>
      <summary>用链接添加作业材料</summary>
      <div class="aw-link-fields">
        <label class="ac-field"><span>链接类型</span><select data-brief-kind>${linkKindsList.map(([value, label]) => `<option value="${value}">${label}</option>`).join('')}</select></label>
        <label class="ac-field"><span>材料名称${academy ? ' <b class="required" data-brief-required hidden>必填</b>' : ''}</span><input type="text" maxlength="240" data-brief-title placeholder="例如：课后考试表单"></label>
        <label class="ac-field"><span>内部或外部地址</span><input type="text" inputmode="url" maxlength="4000" data-brief-url placeholder="粘贴飞书表单、云文档等链接"></label>
        <button type="button" class="ac-btn ac-btn-secondary" data-brief-add>添加链接</button>
      </div>
    </details>
    ${academy ? '<small class="ac-muted">飞书表单的材料名称必填，必须与飞书成绩表中的「套题」完全一致，且不能与其他表单重名。</small>' : ''}
    <small class="ac-muted">最多 8 条链接、8 个附件。附件支持任意格式，合计最多 4 MB。</small>
    <ul class="brief-items" data-brief-items aria-label="已添加的作业材料" aria-live="polite"></ul>
    <div class="ac-inline-error" role="alert" data-brief-error></div>
  </section>`;
}

// Each instance owns the materials for one assignment. The caller controls how files are persisted.
export function bindAssignmentMaterials(root, {links, linkTitles = {}, linkKinds = {}, files, draft, addFiles}) {
  const get = selector => root.querySelector(selector);
  const list = get('[data-brief-items]');
  const box = get('[data-brief-link-editor]');
  const kindSelect = get('[data-brief-kind]');
  const titleInput = get('[data-brief-title]');
  const input = get('[data-brief-url]');
  const linkButton = get('[data-brief-link]');
  const error = get('[data-brief-error]');
  const requiredLabel = get('[data-brief-required]');
  function updateTitleRequirement() {
    if (!requiredLabel) return;
    const required = isAcademyFormLink(input.value, kindSelect.value);
    requiredLabel.hidden = !required;
    // Drafts can be incomplete. Enforce required titles only on publication.
    titleInput.setAttribute('aria-required', String(required));
  }
  function draw() {
    const linkRows = links.map((url, i) => {
      const safe = homeworkLink(url);
      const customTitle = linkTitles[url] || '';
      const badge = linkKindBadge(linkKinds[url]);
      const required = requiredLabel && isAcademyFormLink(url, linkKinds[url]);
      const anchor = safe ? `<a href="${e(safe)}" target="_blank" rel="noopener noreferrer">${e(url)}</a>` : e(url);
      return `<li class="brief-item-link"><span class="brief-item-badge"><small>${e(badge)}</small></span>
        <label class="brief-link-meta">${required ? '<span>材料名称 <b class="required">必填</b></span>' : ''}<input type="text" class="brief-item-title" data-brief-item-title="${i}" maxlength="240" aria-label="链接 ${i + 1} 名称" ${required ? 'aria-required="true" placeholder="与飞书「套题」完全一致"' : 'placeholder="输入材料名称（如：课后考试表单）"'} value="${e(customTitle)}"><small>${anchor}</small></label>
        <button type="button" class="ac-btn ac-btn-ghost" data-brief-remove="link" data-index="${i}" aria-label="移除 ${e(customTitle.trim() || url)}">移除</button></li>`;
    }).join('');
    const fileRows = files.map((file, i) => `<li><span><small>附件</small> ${e(file.name)}</span>
      <button type="button" class="ac-btn ac-btn-ghost" data-brief-remove="file" data-index="${i}" aria-label="移除 ${e(file.name)}">移除</button></li>`).join('');
    list.innerHTML = linkRows + fileRows;
  }
  function setOpen(open) {
    draft.open = open;
    box.open = open;
    linkButton.setAttribute('aria-expanded', String(open));
  }
  function clearLinkDraft() {
    draft.url = input.value = '';
    draft.title = titleInput.value = '';
    error.textContent = '';
    updateTitleRequirement();
  }
  function addLink() {
    const url = homeworkLink(input.value);
    const title = titleInput.value.trim();
    const kind = kindSelect.value || 'link';
    if (!url || links.length >= 8 || links.some(link => homeworkLink(link) === url)) {
      error.textContent = !url ? '请粘贴完整的 http 或 https 分享链接。' : links.some(link => homeworkLink(link) === url) ? '已添加过这个链接。' : '每份作业最多可添加 8 条云文档链接。';
      input.focus();
      return false;
    }
    links.push(url);
    if (title) linkTitles[url] = title;
    linkKinds[url] = kind;
    draw();
    clearLinkDraft();
    return true;
  }
  kindSelect.value = draft.kind || 'link';
  titleInput.value = draft.title || '';
  input.value = draft.url || '';
  updateTitleRequirement();
  setOpen(draft.open !== false);
  box.addEventListener('toggle', () => {
    draft.open = box.open;
    linkButton.setAttribute('aria-expanded', String(box.open));
  });
  linkButton.onclick = () => { setOpen(true); (titleInput.value ? input : titleInput).focus(); };
  get('[data-brief-add]').onclick = addLink;
  kindSelect.onchange = () => { draft.kind = kindSelect.value; updateTitleRequirement(); };
  titleInput.oninput = () => { draft.title = titleInput.value; error.textContent = ''; };
  input.oninput = () => { draft.url = input.value; error.textContent = ''; updateTitleRequirement(); };
  const onEnter = event => {
    if (event.key === 'Enter' && !event.isComposing) { event.preventDefault(); addLink(); }
  };
  titleInput.onkeydown = onEnter;
  input.onkeydown = onEnter;
  list.oninput = event => {
    const field = event.target.closest('[data-brief-item-title]');
    if (!field) return;
    const url = links[Number(field.dataset.briefItemTitle)];
    if (!url) return;
    if (field.value.trim()) linkTitles[url] = field.value;
    else delete linkTitles[url];
  };
  list.onclick = event => {
    const button = event.target.closest('[data-brief-remove]');
    if (!button) return;
    const idx = Number(button.dataset.index);
    if (button.dataset.briefRemove === 'link') {
      const [removed] = links.splice(idx, 1);
      if (removed) {
        delete linkTitles[removed];
        delete linkKinds[removed];
      }
    } else {
      files.splice(idx, 1);
    }
    error.textContent = '';
    draw();
  };
  root.querySelectorAll('[data-brief-pick]').forEach(button => {
    const picker = get(`[data-brief-input="${button.dataset.briefPick}"]`);
    button.onclick = () => picker.click();
    picker.onchange = async () => {
      const incoming = Array.from(picker.files);
      picker.value = '';
      if (!incoming.length) return;
      const total = [...files,...incoming];
      if (total.length > 8 || total.reduce((sum,f) => sum + f.size,0) > fileLimit || incoming.some(f => !f.size)) {
        error.textContent = '请选择非空文件。每份作业最多 8 个附件，合计不超过 4 MB。';
        return;
      }
      error.textContent = '';
      try { await addFiles(incoming); draw(); }
      catch (cause) { error.textContent = cause.message || '添加附件失败，请重新选择文件。'; }
    };
  });
  draw();
  return {commitLink: () => !input.value.trim() || addLink()};
}
