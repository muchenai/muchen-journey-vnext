import {escapeHtml as e} from './core.js?v=20261030-member-action-spacing';

export function reviewerField(task, reviewers = []) {
  const names = new Set(), duplicates = new Set();
  for (const person of reviewers) {
    if (names.has(person.name)) duplicates.add(person.name);
    names.add(person.name);
  }
  const options = reviewers.map(person => {
    const label = duplicates.has(person.name) ? `${person.name}（${person.employeeNo || person.id.slice(-8)}）` : person.name;
    return `<option value="${e(person.id)}"${person.id===task.reviewerId?' selected':''}>${e(label)}</option>`;
  }).join('');
  const unavailable = task.reviewerId && !reviewers.some(person => person.id===task.reviewerId);
  const hint = !reviewers.length ? '暂无可选审核人，请联系超级管理员配置审核权限。'
    : unavailable ? `原审核人「${task.reviewerName || '已选人员'}」已不可选，请重新选择。` : '';
  return `<div><label class="ac-field"><span>作业审核人</span><select name="reviewerId" aria-required="true">
    <option value="">请选择审核人</option>${options}</select></label>${hint?`<small class="ac-muted">${e(hint)}</small>`:''}</div>`;
}

export function reviewerIssue(id, reviewers = []) {
  if (!reviewers.length) return '暂无可选审核人，请联系超级管理员配置审核权限。';
  return reviewers.some(person => person.id===id) ? '' : '请为这份作业选择审核人。';
}
