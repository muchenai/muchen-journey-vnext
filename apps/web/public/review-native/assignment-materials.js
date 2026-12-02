import { escapeHtml as e } from './core.js?v=20261030-member-action-spacing';

export const fileLimit = 4 * 1024 * 1024;

export function homeworkLink(raw) {
  const value = String(raw || '').trim();
  if (!/^https?:\/\//i.test(value) || /[\s\\\u0000-\u001f\u007f]/.test(value) || value.length > 4000) return '';
  try {
    const url = new URL(value);
    return url.hostname && !url.username && !url.password ? url.href : '';
  } catch { return ''; }
}

export function assignmentMaterials() {
  return `<section class="assignment-materials" data-brief-tools aria-label="作业材料">
    <strong>作业材料</strong>
    <div class="brief-buttons">
      <button type="button" class="ac-btn ac-btn-secondary" data-brief-link aria-expanded="false">添加云文档链接</button>
      <button type="button" class="ac-btn ac-btn-secondary" data-brief-pick="image">上传图片</button>
      <button type="button" class="ac-btn ac-btn-secondary" data-brief-pick="file">上传文件</button>
      <input hidden multiple type="file" accept="image/*" data-brief-input="image" aria-label="选择作业图片">
      <input hidden multiple type="file" data-brief-input="file" aria-label="选择作业文件">
    </div>
    <div class="brief-link-editor" data-brief-link-editor hidden>
      <label class="ac-field">云文档地址<input type="text" inputmode="url" maxlength="4000" data-brief-url placeholder="粘贴飞书文档、网盘等分享链接"></label>
      <div class="brief-buttons"><button type="button" class="ac-btn ac-btn-primary" data-brief-add>添加链接</button>
      <button type="button" class="ac-btn ac-btn-ghost" data-brief-cancel>取消</button></div>
    </div>
    <small class="ac-muted">最多 8 条链接、8 个附件。附件支持任意格式，合计最多 4 MB。</small>
    <ul class="brief-items" data-brief-items aria-label="已添加的作业材料" aria-live="polite"></ul>
    <div class="ac-inline-error" role="alert" data-brief-error></div>
  </section>`;
}

// Each instance owns the materials for one assignment. The caller controls how files are persisted.
export function bindAssignmentMaterials(root, {links, files, draft, addFiles}) {
  const get = selector => root.querySelector(selector);
  const list = get('[data-brief-items]');
  const box = get('[data-brief-link-editor]');
  const input = get('[data-brief-url]');
  const linkButton = get('[data-brief-link]');
  const error = get('[data-brief-error]');
  function draw() {
    const row = (kind, index, value, title) => `<li><span><small>${kind === 'link' ? '云文档' : '附件'}</small> ${value}</span>
      <button type="button" class="ac-btn ac-btn-ghost" data-brief-remove="${kind}" data-index="${index}" aria-label="移除 ${e(title)}">移除</button></li>`;
    list.innerHTML = links.map((url,i) => row('link',i,homeworkLink(url)
      ? `<a href="${e(homeworkLink(url))}" target="_blank" rel="noopener noreferrer">${e(url)}</a>` : e(url),url)).join('')
      + files.map((file,i) => row('file',i,e(file.name),file.name)).join('');
  }
  function toggle(open) {
    draft.open = open;
    box.hidden = !open;
    linkButton.setAttribute('aria-expanded', String(open));
  }
  function closeLink() {
    draft.url = input.value = '';
    toggle(false);
    error.textContent = '';
    linkButton.focus();
  }
  function addLink() {
    const url = homeworkLink(input.value);
    if (!url || links.length >= 8 || links.some(link => homeworkLink(link) === url)) {
      error.textContent = !url ? '请粘贴完整的 http 或 https 分享链接。' : links.some(link => homeworkLink(link) === url) ? '已添加过这个链接。' : '每份作业最多可添加 8 条云文档链接。';
      input.focus();
      return false;
    }
    links.push(url);
    draw();
    closeLink();
    return true;
  }
  input.value = draft.url || '';
  toggle(!!draft.open || !!draft.url);
  linkButton.onclick = () => { toggle(true); input.focus(); };
  get('[data-brief-add]').onclick = addLink;
  get('[data-brief-cancel]').onclick = closeLink;
  input.oninput = () => { draft.url = input.value; error.textContent = ''; };
  input.onkeydown = event => {
    if (event.key === 'Enter' && !event.isComposing) { event.preventDefault(); addLink(); }
  };
  list.onclick = event => {
    const button = event.target.closest('[data-brief-remove]');
    if (!button) return;
    (button.dataset.briefRemove === 'link' ? links : files).splice(Number(button.dataset.index),1);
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
