import { escapeHtml as e } from './core.js?v=20261030-member-action-spacing';

import {assignmentMaterials, fileLimit, formTitleIssues, homeworkLink} from './assignment-materials.js?v=20261216-form-titles';
import {reviewerField, reviewerIssue} from './assignment-reviewer.js';
export {fileLimit, homeworkLink};
import {reviewCourses, reviewPublishers, reviewRows, reviewAction, stages, typeLabel} from './academy-homework-reviews.js?v=20261210-feishu-results';
const reviewLabel = () => '整门课程完成审核通过后统一发放经验';
const courseLabel = work => [work.courseTitle,work.chapterTitle || '整门课程'].filter(Boolean).map(e).join(' · ');
const stageLabel = recipient => stages[recipient.submission?.status || recipient.submissionStatus] || '待提交';
const sizeLabel = size => size>=1024*1024 ? (size/1024/1024).toFixed(1)+' MB' : size>=1024 ? Math.ceil(size/1024)+' KB' : Number(size||0)+' B';
const option = (id,label,selected) => `<option value="${e(id)}"${id===selected?' selected':''}>${e(label)}</option>`;
const table = (heads,rows) => `<div class="ac-table-wrap"><table class="ac-table aw-table"><thead><tr>${heads.map(t=>`<th scope="col">${t}</th>`).join('')}</tr></thead><tbody>${rows}</tbody></table></div>`;
const notEmpty = text => `<div class="ac-empty">${text}</div>`;

export function homeworkResources(text,links,files,filePath='homework-files',linkTitles={}) {
  const anchors=links.map(homeworkLink).filter(Boolean).map(link=>{
    const label=(linkTitles?.[link]||'').trim() || link;
    return `<li><a href="${e(link)}" target="_blank" rel="noopener noreferrer">${e(label)}</a></li>`;
  }).join('');
  const downloads=files.map(file=>`<li>${file.id?`<a href="/api/review-native/${filePath}/${encodeURIComponent(file.id)}" download>${e(file.name)}</a>`:e(file.name)} <small class="ac-muted">${sizeLabel(file.size)}</small></li>`).join('');
  return `<section class="hw-resources">${text?`<p class="aw-preserve">${e(text)}</p>`:''}${downloads?`<strong>附件</strong><ul>${downloads}</ul>`:''}${anchors?`<strong>云端链接</strong><ul>${anchors}</ul>`:''}</section>`;
}
export function homeworkIssue(work,intent,reviewers) {
  if (!work.courseId) return '请选择一门已上架课程。';
  if (!work.title.trim()) return '请填写作业名称。';
  if (!Number.isInteger(work.xp) || work.xp<0 || work.xp>1000000) return '奖励经验值应为 0 至 1000000 的整数。';
  if (work.links.length>8) return '每份作业最多可添加 8 条云端链接。';
  const bad=work.links.findIndex(link=>!homeworkLink(link));
  if (bad!==-1) return '第 '+(bad+1)+' 条云端链接无效，请粘贴完整的 https:// 或 http:// 地址。';
  if (work.files.length>8 || work.files.reduce((sum,f)=>sum+f.size,0)>fileLimit) return '最多可添加 8 个附件，合计不超过 4 MB。';
  if (intent==='publish' && !work.text.trim() && !work.links.length && !work.files.length) return '请写下作业要求、上传本地文件或添加云端链接，至少填写一项。';
  if (intent==='publish' && work.scope==='selected' && !work.learnerIds.length) return '请至少选择一位接收作业的学员。';
  if (intent==='publish') return formTitleIssues(work)[0]?.message || reviewerIssue(work.reviewerId,reviewers);
  return '';
}
function filterOptions(choices,selected) {
  const entries=[...choices].sort((a,b)=>a[1].localeCompare(b[1],'zh-CN') || a[0].localeCompare(b[0]));
  const names=new Map();
  for(const [,name] of entries)names.set(name,(names.get(name)||0)+1);
  return entries.map(([id,name])=>{
    if(names.get(name)===1)return option(id,name,selected);
    const suffix=id.slice(-8);
    const ambiguous=entries.some(([other,title])=>title===name && other!==id && other.endsWith(suffix));
    return option(id,`${name}（${ambiguous?id:suffix}）`,selected);
  }).join('');
}
export function homeworkList(data,filter,error,courseId='',publisherId='') {
  const notice=error?`<div class="ac-notice ac-notice-warning" role="alert">${e(error)} <button class="ac-btn ac-btn-secondary" type="button" data-hw-reload>重试</button></div>`:'';
  if (!data) return notice || '<div class="ac-empty" role="status">正在读取课后作业…</div>';
  const history=filter==='history';
  const pending=reviewRows(data,false,courseId,publisherId);
  const filters=[['submitted','作业审核（'+pending.length+'）'],['history','审核记录']];
  filter=history?'history':'submitted';
  const toolbar=`<div class="ac-toolbar aw-filters"><div class="ac-type-tabs" aria-label="作业筛选">${filters.map(([key,title])=>
    `<button type="button" class="ac-tab ${key===filter?'active':''}" aria-pressed="${key===filter}" data-hw-filter="${key}">${title}</button>`
    ).join('')}</div><select data-hw-course aria-label="按课程筛选作业">${option('','全部课程',courseId)}${filterOptions(reviewCourses(data),courseId)}</select>
    <select data-hw-publisher aria-label="按发布人筛选作业">${option('','全部发布人',publisherId)}${filterOptions(reviewPublishers(data),publisherId)}</select>
    <button type="button" class="ac-btn ac-btn-secondary" data-hw-reload>刷新</button></div>`;
  const rows=history?reviewRows(data,true,courseId,publisherId):pending;
  const groups=new Map();
  for(const row of rows) {if(!groups.has(row.courseId))groups.set(row.courseId,[]);groups.get(row.courseId).push(row);}
  const html=[...groups.values()].map(entries=>`<details class="hw-course-group" open><summary><strong>${e(entries[0].courseTitle)}</strong> · ${entries.length} 份${history?'记录':'待审核作业'}</summary>${table(['学员','作业','指定审核人','飞书结果','审核状态','操作'],entries.map(row=>`<tr><td>${e(row.learnerName)}</td><td>${e(row.title)}<small class="ac-row-summary">${e(row.chapterTitle || '整门课程')} · ${typeLabel(row.type)}</small></td>
    <td>${e(row.reviewerName || '课程负责人')}</td><td class="aw-preserve">${e(row.submission.feishuResult?.result || '—')}</td><td>${row.submission.feishuResult && row.submission.status === 'returned' ? '未合格' : (stages[row.submission.status] || '—')}</td>
    <td><button type="button" class="ac-btn ac-btn-ghost" data-hw-entry="${e(row.key)}">${history?'查看记录':reviewAction(row.submission.status)}</button></td></tr>`).join(''))}</details>`).join('');
  const emptyScope=publisherId?'当前筛选条件下':courseId?'这门课程':'';
  const sync=data.resultsSync;
  const syncNotice=sync?.enabled?`<div class="ac-notice"><span>${e(sync.error || (sync.lastSuccessAt?'最近同步：'+new Date(sync.lastSuccessAt).toLocaleString('zh-CN'):'等待首次同步'))}</span> <button type="button" class="ac-btn ac-btn-secondary" data-hw-sync>同步飞书成绩</button></div>`:'';
  return notice+toolbar+syncNotice+'<p class="ac-muted">飞书表单及格自动计为该项作业合格（无需逐项审核）；学员学完材料且全部作业合格后，进入「课程完成审核」审核整套课程并统一发放经验。</p>'+(html || notEmpty(emptyScope+(history?'暂无审核记录':'暂无待审核的作业')));
}
export function homeworkManager(data) {
  const rows=data.works.map(work=>{
    const isDraft=work.status==='draft';
    const progress=work.recipients.filter(r=>r.submission || r.submissionStatus).length+' / '+work.recipients.length+' 人已提交';
    return `<tr><td><button type="button" class="ac-row-title" data-hw-open="${e(work.id)}">${e(work.title)}</button><span class="ac-row-summary">${courseLabel(work)} · ${typeLabel(work.type)}</span></td><td>${isDraft?'草稿':'已布置'}</td><td>${isDraft?'—':progress}</td><td>${Number(work.xp)} 经验</td><td><button class="ac-btn ac-btn-ghost" type="button" data-hw-open="${e(work.id)}">${isDraft?'编辑草稿':'查看详情'}</button></td></tr>`;
  }).join('');
  return `<h2>布置作业</h2><div class="ac-modal-body"><div class="ac-toolbar"><button type="button" class="ac-btn ac-btn-primary" data-hw-create ${data.courses.length?'':'disabled'}>新建作业</button></div>
    ${data.courses.length?'':'<p class="ac-muted">课程上架后即可布置作业。</p>'}
    ${rows?table(['作业名称','状态','提交进度','奖励经验','操作'],rows):notEmpty('暂无独立布置的作业')}</div>
    <footer class="ac-modal-footer"><button type="button" class="ac-btn ac-btn-secondary" data-aw-close>关闭</button></footer>`;
}
export function homeworkEditor(work,data) {
  const people=new Set(work.learnerIds);
  const checks=data.learners.map(p=>`<label><input type="checkbox" name="learner" value="${e(p.id)}"${people.has(p.id)?' checked':''}> ${e(p.name)}</label>`).join('');
  const missingCourse=work.courseId && !data.courses.some(course=>course.id===work.courseId);
  const coursePlaceholder=missingCourse?'<option value="" selected disabled>原课程已不可用，请重新选择</option>':'';
  return `<h2>布置课后作业</h2><form data-hw-editor>
    <div class="ac-modal-body ac-form-fields">
      <div class="hw-columns"><label class="ac-field">所属课程<select name="courseId" required>${coursePlaceholder}${data.courses.map(c=>option(c.id,c.title,work.courseId)).join('')}</select>${missingCourse?`<small>草稿原属「${e(work.courseTitle||'原课程')}」。请从可管理的已上架课程中重新选择后，再保存或布置。</small>`:''}</label>
      <label class="ac-field">关联章节<select name="chapterId"></select></label></div>
      <label class="ac-field">作业名称<input name="title" maxlength="150" required value="${e(work.title)}" placeholder="例如：提交一页项目简报"></label>
      <fieldset class="hw-brief"><legend>布置内容</legend><p class="ac-muted">文字、附件和云端链接可单独使用，也可组合布置。</p>
      <label class="ac-field">作业要求（文字）<textarea name="text" maxlength="8000" rows="3" placeholder="写下题目、操作步骤或交付要求">${e(work.text)}</textarea></label>
      ${assignmentMaterials()}</fieldset>
      ${reviewerField(work,data.reviewers)}
      <small class="ac-muted">指定审核人批阅本作业，课程经验在整课完成审核后统一发放。</small>
      <fieldset class="hw-brief"><legend>接收学员</legend><div class="hw-options">
      <label><input name="scope" type="radio" value="all" ${work.scope==='all'?'checked':''}> 全部课程学员</label>
      <label><input name="scope" type="radio" value="selected" ${work.scope==='selected'?'checked':''}> 指定学员</label></div>
      <div data-hw-people><label class="ac-field"><span>查询学员</span><input type="search" placeholder="输入姓名" data-hw-find></label><div class="hw-roster">${checks || '暂无可选学员'}</div></div><small class="ac-muted" data-hw-count></small></fieldset>
    </div><p class="ac-inline-error" role="alert" data-hw-error></p><footer class="ac-modal-footer">
      <button type="button" class="ac-btn ac-btn-secondary" data-aw-close>取消</button>
      <button type="submit" class="ac-btn ac-btn-secondary" value="draft">保存草稿</button><button type="submit" class="ac-btn ac-btn-primary" value="publish">下一步，确认布置</button></footer></form>`;
}
export function chapterOptions(course,id) {
  return option('','整门课程',id)+(course?.chapters||[]).map(c=>option(c.id,c.title,id)).join('');
}
export function homeworkDetail(work) {
  const rows=work.recipients.map(p=>`<tr><td>${e(p.name)}</td><td>${e(stageLabel(p))}</td><td>${work.canReview!==false && p.submission?`<button type="button" class="ac-btn ac-btn-ghost" data-hw-review="${e(p.id)}">${reviewAction(p.submission.status)}</button>`:'—'}</td></tr>`).join('');
  return `<h2>${e(work.title)}</h2><p class="ac-muted">${courseLabel(work)} · ${typeLabel(work.type)} · ${Number(work.xp)} 经验 · ${reviewLabel(work)}</p><div class="ac-modal-body">
    <p>作业审核人 · ${e(work.reviewerName || '沿用原审核流程')}</p>
    ${homeworkResources(work.text,work.links,work.files,'homework-files',work.linkTitles)}<h3>接收名单与提交进度</h3>${rows?table(['学员','作业状态','操作'],rows):notEmpty('暂无接收记录')}</div>
    <footer class="ac-modal-footer"><button type="button" class="ac-btn ac-btn-secondary" data-aw-close>关闭</button></footer>`;
}
