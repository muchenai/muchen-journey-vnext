import {isMaterialLink} from './material-validation.js';
import {issueMessage} from './task-field-limits.js';

export const EXPLORATION_COMPLETION_MODES = [
  {id:'learning',label:'阅读学习',description:'可上传任务文件供学员查看，学员无需提交答案。'},
  {id:'assessment',label:'学习并做任务',description:'学员进入培训测试，提交成果后由导师审核。'},
  {id:'checkin',label:'培训签退',description:'学员确认已进入项目群后完成签退，无需作文或审核。'},
];
export const NOVICE_COMPLETION_MODES = [
  {id:'form',label:'写表单',description:'配置飞书表单链接，学员填写表单及格后自动完成并发放奖励。'},
  {id:'learning',label:'只完成材料阅读',description:'学员逐份打开或观看全部学习材料后，直接完成任务并发放奖励。'},
];
export function noviceCompletionMode(task={}) {
  return task.camp!=='exploration'&&NOVICE_COMPLETION_MODES.some(mode=>mode.id===task.completionMode)?task.completionMode:null;
}
export function explorationCompletionMode(task={}) {
  if (task.camp === 'exploration' && task.completionMode !== 'checkin' && task.taskFiles?.length) return 'learning';
  return task.camp==='exploration'&&EXPLORATION_COMPLETION_MODES.some(mode=>mode.id===task.completionMode)?task.completionMode:'assessment';
}
export function requiresTaskAssessment(task={}) {
  if(task.camp==='exploration')return explorationCompletionMode(task)==='assessment';
  return !noviceCompletionMode(task);
}
export function taskCompletionLabel(task={}) {
  if(task.camp!=='exploration'){
    const mode=noviceCompletionMode(task);
    if(mode)return NOVICE_COMPLETION_MODES.find(item=>item.id===mode).label;
    return task.reviewMode==='ai'?'AI 自测':'人工审核';
  }
  return EXPLORATION_COMPLETION_MODES.find(mode=>mode.id===explorationCompletionMode(task)).label;
}
export function validAssessmentUrl(value) {
  if(!String(value||'').trim())return true;
  if(String(value).trim().length>2048)return false;
  try {const url=new URL(String(value).trim());return url.protocol==='https:'&&!url.username&&!url.password;} catch {return false;}
}
export function supportsExplorationTaskFiles(task = {}) {
  return task.camp === 'exploration' && explorationCompletionMode(task) !== 'checkin';
}
export function explorationTaskFiles(task = {}) {
  return supportsExplorationTaskFiles(task) && Array.isArray(task.taskFiles) ? task.taskFiles : [];
}
export function noviceFormLink(task = {}) {
  if (noviceCompletionMode(task) !== 'form') return '';
  const value = String(task.assessmentUrl || '').trim();
  return value && validAssessmentUrl(value) ? value : '';
}
export function explorationTestLink(task = {}) {
  if (!supportsExplorationTaskFiles(task)) return '';
  const value = String(task.assessmentUrl || '').trim();
  return (requiresTaskAssessment(task) || explorationTaskFiles(task).length > 0) && validAssessmentUrl(value) ? value : '';
}
export function hasExplorationTaskResource(task = {}) {
  return explorationTaskFiles(task).length > 0 || (!!String(task.assessmentUrl || '').trim() && validAssessmentUrl(task.assessmentUrl));
}
export function explorationTaskResourceErrors(task = {}, issue = issueMessage) {
  if(!supportsExplorationTaskFiles(task))return [];
  const assessment = requiresTaskAssessment(task);
  const errors=[], files=explorationTaskFiles(task);
  if(assessment && !hasExplorationTaskResource(task))errors.push(issue('taskFiles', '请上传任务文件，或填写已有的测试链接'));
  if((assessment || files.length) && !validAssessmentUrl(task.assessmentUrl))errors.push(issue('assessmentUrl', '培训测试链接需为有效的 HTTPS 地址'));
  if(files.length>20)errors.push(issue('taskFiles', '每个任务最多添加 20 份任务文件'));
  files.forEach((file,index)=>{
    const name=String(file.name||'').trim(), nameLimit=file.type==='link'?160:240;
    if(!name)errors.push(issue('taskFiles', `请填写任务文件 ${index+1} 的名称`, index));
    if(name.length>nameLimit)errors.push(issue('taskFiles', `任务文件 ${index+1} 的名称不能超过 ${nameLimit} 字`, index));
    if(!['link','file','image','text'].includes(file.type))errors.push(issue('taskFiles', `任务文件 ${index+1} 的类型无效`, index));
    if(file.type==='link'&&!isMaterialLink(file.url))errors.push(issue('taskFiles', `任务文件 ${index+1} 需填写有效的 HTTPS 链接，不能包含账号或密码`, index));
    if(['file','image'].includes(file.type)&&(!Number.isSafeInteger(file.size)||file.size<1||file.size>(file.url?.startsWith('exploration-material:') && file.mime?.startsWith('video/') ? 2*1024**3 : 100*1024**2)))errors.push(issue('taskFiles', `任务文件 ${index+1} 需为非空文件，视频上限 2 GB，其他文件上限 100 MB`, index));
  });
  return errors;
}
// Publishing review confirms every external resource, including legacy test links.
export function taskResourceLinks(task = {}) {
  const testLink = explorationTestLink(task) || noviceFormLink(task);
  return [...new Set([
    ...(task.materials || []).filter(item => item.type === 'link').map(item => item.url),
    ...explorationTaskFiles(task).filter(item => item.type === 'link').map(item => item.url),
    ...(testLink ? [testLink] : []),
  ])];
}
