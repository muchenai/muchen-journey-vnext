import {canEditTask, taskAvailabilityError} from './task-publication-access.js?v=20261127-task-management';
import { taskView, taskWrite, reviewView, detailView, reasonNames, reviewFeedbackError } from './native-model.js?v=20261213-novice-completion';
import { applyDifficultyPreset, normalizeBadgeWeights } from './core.js?v=20261213-novice-completion';
import { createAcademyApi } from './academy-api.js?v=20261105-sources';
import { nextExplorationOrder, validExplorationOrder, isPinnedExplorationTask } from './exploration-order.js';
import {validateTaskFieldLimits} from './task-field-limits.js?v=20261208-dept-summary';
import {taskResourceLinks} from './exploration-completion.js?v=20261213-novice-completion';
let activeStore;
export async function request(body, reviewId) {
  const response = await fetch('/api/review-native' + (reviewId ? `?review=${encodeURIComponent(reviewId)}` : ''), {
    method: body ? 'POST' : 'GET', credentials: 'same-origin', cache: 'no-store',
    headers: body ? { 'Content-Type': 'application/json' } : { Accept: 'application/json' },
    ...(body ? { body: JSON.stringify(body) } : {}),
  });
  let result;
  try { result = await response.json(); } catch { throw new Error('登录或连接已失效，请刷新页面重新登录。'); }
  if (response.status === 401 || result.status === 401 || (!body && (response.status === 403 || result.status === 403))) {
    location.assign('/review/login?auth_error=' + (response.status === 403 || result.status === 403 ? 'FORBIDDEN' : 'SESSION_EXPIRED'));
    throw new Error('登录已失效，请重新使用飞书登录。');
  }
  if (!response.ok || !result.ok) throw new Error(result.error || '操作未完成，请稍后重试。');
  return result.data;
}
export const getCurrentInviteUser = () => activeStore ? { id: activeStore.actor.id, name: activeStore.actor.name, accessRole: activeStore.capabilities?.isSuperAdmin ? 'super_admin' : activeStore.operatorId ? 'admin' : 'reviewer' } : null;
export const isInviteLoggedIn = () => !!getCurrentInviteUser();
export const onInviteSessionChange = () => {};
export const renderInviteLogin = () => '';
export const bindInviteLogin = () => {};
export async function clearInviteSession() { await request({ command: 'logout' }); location.assign('/review/login'); }
const preferredCamp = () => new URLSearchParams(globalThis.location?.search || '').get('camp') === 'exploration' ? 'exploration' : 'novice';
export function newDraft(requestedCamp) {
  const camp = requestedCamp === 'novice' || requestedCamp === 'exploration' ? requestedCamp : preferredCamp();
  return applyDifficultyPreset({ id: crypto.randomUUID(), revision: 0, title: '', summary: '', camp, ...(camp==='exploration'?{order:nextExplorationOrder(activeStore?.data.tasks),completionMode:'learning',assessmentUrl:'',taskFiles:[]}:{completionMode:'form',assessmentTitle:'',assessmentUrl:''}), domain: '产品开发', publishingDepartment: '', difficulty: '入门', badges: [{ id: 'product', weight: 100 }], materials: [], questions: [], rubric: [], rubricAttachments: [], reviewMode: 'manual', passScore: 60, status: 'draft', author: activeStore?.actor.name || '', participants: 0, completions: 0 });
}
export class ApiStore {
  reviewLeases = new Map();
  async updateReviewClaim(id, action, expectedClaimVersion) {
    const base = this.data.submissions.find(s => s.id === id);
    if (!base) throw new Error('记录已更新，请刷新列表。');
    const token = this.reviewLeases.get(id)?.token;
    const result = await request({ command: 'reviewClaim', id, payload: { action, expected_revision: base.revision, expected_claim_version: expectedClaimVersion ?? base.claim?.version, ...(token ? {token} : {}) } });
    base.revision = result.revision; base.claim = result.claim;
    if (result.token) this.reviewLeases.set(id, result); else this.reviewLeases.delete(id);
    return result;
  }
  static async create() {
    const store = new ApiStore();
    store.data = { tasks: [], submissions: [], learners: [], claims: {}, certifications: [] };
    await store.refresh(); activeStore = store;
    store.storageKey = `journey-review-native-draft:${store.actor.id}:${store.operatorId || 'reviewer'}`;
    let draft;
    try { draft = JSON.parse(localStorage.getItem(store.storageKey)); } catch { /* No actor draft. */ }
    store.data.draft = draft && typeof draft.id === 'string' && Array.isArray(draft.badges) && Array.isArray(draft.materials) ? draft : newDraft();
    store.data.draft = normalizeBadgeWeights(store.data.draft);
    if(store.data.draft.camp==='exploration'){
      const saved=store.getTask(store.data.draft.id);
      if(saved){
        store.data.draft.stableKey=saved.stableKey;
        store.data.draft.pinnedLast=isPinnedExplorationTask(saved);
        if(store.data.draft.pinnedLast)store.data.draft.order=saved.order;
      }
      store.data.draft.completionMode ??= saved?.completionMode ?? 'assessment';
      store.data.draft.assessmentUrl ??= saved?.assessmentUrl ?? '';
      store.data.draft.taskFiles ??= saved?.taskFiles ?? [];
      if(!validExplorationOrder(store.data.draft.order))store.data.draft.order=saved?.order ?? nextExplorationOrder(store.data.tasks);
    } else {
      const saved=store.getTask(store.data.draft.id);
      if(!saved && !store.data.draft.publication && !['form','learning'].includes(store.data.draft.completionMode)){
        store.data.draft.completionMode='form';
      }
      store.data.draft.assessmentTitle ??= saved?.assessmentTitle ?? '';
      store.data.draft.assessmentUrl ??= saved?.assessmentUrl ?? '';
    }
    return store;
  }
  async refresh() {
    const snapshot = await request();
    if (this.actor && this.actor.id !== snapshot.actor.id) { location.reload(); throw new Error('登录身份已变更，请刷新。'); }
    this.actor = snapshot.actor; this.operatorId = snapshot.operatorId; this.members = snapshot.members;
    this.capabilities = snapshot.capabilities;
    this.data.publicationRequests = (snapshot.publicationRequests || []).map(r=>({...r,task:taskView(applyDifficultyPreset(r.task))}));
    this.administrators = snapshot.administrators || [];
    this.data.tasks = snapshot.tasks.map(taskView);
    const tasksById = new Map(this.data.tasks.map(task => [task.id, task]));
    this.data.submissions = snapshot.reviews.map(item => reviewView(item, tasksById.get(item.task_id)));
    this.data.certifications = snapshot.members.filter(m => m.certification).map(m => ({ id: m.id, name: m.name,
      role: m.roles.includes('OPERATOR') ? '管理系统的管理员' : 'NPC', domain: m.certification.domain,
      level: ({ 初级: 1, 中级: 2, 高级: 3 })[m.certification.level] || 1, levelName: m.certification.level, method: 'admin', status: 'verified' }));
  }
  getTask(id) { return this.data.tasks.find(t => t.id === id); }
  save() { localStorage.setItem(this.storageKey, JSON.stringify(this.data.draft)); }
  async saveTask(task) {
    if (!this.operatorId) throw new Error('当前账号没有任务配置权限。');
    const existing = this.getTask(task.id);
    if (existing && !canEditTask(existing, this)) throw new Error('当前账号没有编辑此任务的权限。');
    const errors = validateTaskFieldLimits(task);
    if (errors.length) throw new Error(errors.join('；'));
    const saved = taskView(await request({ command: 'saveTask', task: taskWrite(task) }));
    this.data.draft = structuredClone(saved);
    this.data.tasks = [saved, ...this.data.tasks.filter(t => t.id !== saved.id)];
    try { this.save(); } catch { /* Server save succeeded; local draft storage is optional. */ }
    try { await this.refresh(); } catch { /* Keep the acknowledged saved task; poll retries. */ }
    return saved;
  }
  async archiveTask(task) {
    const denied = taskAvailabilityError(this.getTask(task?.id), this);
    if (denied) throw new Error(denied);
    await request({ command: 'archiveTask', task: taskWrite(task) });
    await this.refresh();
  }
  async deleteTask(task) {
    const saved = this.getTask(task?.id);
    const denied = taskAvailabilityError(saved, this);
    if (denied) throw new Error(denied);
    if (saved.camp !== 'exploration') throw new Error('仅探索营任务支持此删除操作。');
    const result = await request({ command: 'deleteTask', task: taskWrite(task), key: crypto.randomUUID() });
    this.data.tasks = this.data.tasks.filter(row => row.id !== task.id && row.sourceTaskId !== task.id);
    if (this.data.draft?.id === task.id || this.data.draft?.sourceTaskId === task.id) {
      this.data.draft = newDraft();
      try { await this.save(); } catch { /* The deleted task stays removed even if the empty editor draft cannot be cached. */ }
    }
    try { await this.refresh(); } catch { /* Keep the acknowledged deletion; background polling retries. */ }
    return result;
  }
  async loadSubmission(id) {
    const base = this.data.submissions.find(s => s.id === id);
    if (!base) throw new Error('未找到该提交，请刷新列表。');
    if (base.historical) {
      if (base.realReviewId) {
        const historyDetail = await request(null, base.realReviewId);
        Object.assign(base, detailView(base, historyDetail, this.getTask(base.taskId), location.origin), { canReview: false });
      }
      return base;
    }
    const detail = await request(null, id);
    const value = detailView(base, detail, this.getTask(base.taskId), location.origin);
    this.data.submissions = this.data.submissions.filter(s => !s.historical || s.currentReviewId !== id);
    const older = (detail.submission_history || []).filter(h => h.id !== detail.submission_version_id).sort((a, b) => a.version_no - b.version_no);
    let previous;
    for (const h of older) {
      const historyId = `history:${id}:${h.id}`;
      this.data.submissions.push({ ...value, id: historyId, currentReviewId: id, historical: true, canReview: false,
        realReviewId: h.review_id, status: h.decision === 'PASS' ? 'passed' : h.decision === 'REVISION_REQUIRED' ? 'returned' : 'historical',
        reviewComment: h.feedback || '历史提交，仅供查看。', finalScore: null, answer: h.body, hasAi: false, ai: null,
        actualReviewer: h.actual_reviewer ?? null, reviewedAt: h.reviewed_at ?? null, claim: null,
        attachments: (h.attachments || []).map(a => ({ name: a.original_filename, url: h.review_id && a.status === 'READY' && a.scan_status === 'CLEAN' ? `${location.origin}/review/${h.review_id}/attachments/${a.id}` : '' })),
        attempt: h.version_no, submittedAt: h.created_at, supersededBy: id, previousSubmissionId: previous });
      previous = historyId;
    }
    value.previousSubmissionId = previous;
    Object.assign(base, value); return base;
  }
}
export function createJourneyService({ store }) {
  const decisionKeys = new Map();
  return {
    tasks: {
    submitPublication: async (task, verified) => {
      if (store.capabilities?.isSuperAdmin) throw new Error('超级管理员可直接发布，无需提交发布审核。');
      const saved=taskView(await request({command:'submitPublication',id:task.id,payload:{expected_revision:task.revision,verified_material_urls:verified}}));
      store.data.draft=structuredClone(saved);store.save();await store.refresh();return saved;
    },
    reviewPublication: async (id, {decision,comment}) => {
      const row=store.data.publicationRequests.find(r=>r.id===id);
      if(!row)throw new Error('申请已更新，请刷新。');
      if(!store.capabilities?.isSuperAdmin)throw new Error('仅超级管理员可审核此申请。');
      const result=await request({command:'reviewPublication',id,payload:{expected_revision:row.revision,decision,comment}});
      await store.refresh();return result;
    },
    publish: async (task, verified, key) => {
      if (!store.capabilities?.isSuperAdmin) throw new Error('直接发布仅限超级管理员，普通管理员请提交审核。');
      const links = taskResourceLinks(task);
      if (links.some(url => !verified.includes(url))) throw new Error('请确认全部学习材料与任务链接可供学员访问。');
      const saved = taskView(await request({ command: 'publishTask', task: taskWrite(task), payload: { verified: links }, key }));
      store.data.draft = structuredClone(saved);
      store.data.tasks = [saved, ...store.data.tasks.filter(t => t.id !== saved.id)];
      try { store.save(); } catch { /* Published record is durable on server. */ }
      try { await store.refresh(); } catch { /* Background refresh retries. */ }
      return saved;
    } },
    submissions: { review: async (id, input) => {
      const submission = store.data.submissions.find(s => s.id === id);
      if (!submission?.canReview || submission.historical) throw new Error('这份记录当前不可审核，请刷新。');
      const hasReturnReason = Array.isArray(input.reasonCodes) ? input.reasonCodes.some(code => String(code ?? '').trim()) : String(input.reasonCodes ?? '').trim();
      if (input.decision === 'passed' && hasReturnReason) throw new Error('已选择退回原因，请取消勾选后再确认通过。');
      const feedbackError = reviewFeedbackError(input.decision, input.comment);
      if (feedbackError) throw new Error(feedbackError);
      if (submission.detail?.rubric?.dimensions?.some(d => d.max_points)) throw new Error('这份历史任务要求逐项评分，资源包目前没有对应输入项，暂不能在此完成审核。');
      const payload = { expected_revision: submission.revision, claim_token: store.reviewLeases?.get(id)?.token, decision: input.decision === 'passed' ? 'APPROVE' : 'REQUEST_REVISION', feedback: input.comment,
        score: input.score, reasons: (input.reasonCodes || []).map(key => reasonNames[key]).filter(Boolean) };
      const signature = JSON.stringify({ id, payload });
      if (!decisionKeys.has(signature)) decisionKeys.set(signature, crypto.randomUUID());
      const result = await request({ command: 'decide', id, payload, key: decisionKeys.get(signature) });
      // A read failure after a committed decision must not invite duplicate writes.
      submission.status = input.decision === 'passed' ? 'passed' : 'returned'; submission.canReview = false;
      submission.reviewComment = input.comment; submission.finalScore = input.score;
      submission.failureReasons = input.reasonCodes || [];
      store.reviewLeases?.delete(id); submission.claim = null;
      try { await store.refresh(); } catch { /* Polling will retry the read. */ }
      return result;
    } },
    certifications: {
      directoryStatus: () => request({ command: 'directoryStatus' }),
      refreshDirectory: () => request({ command: 'refreshDirectory' }),
      departments: () => request({ command: 'bulkDepartments' }),
      previewBulk: payload => request({ command: 'bulkPreview', payload }),
      applyBulk: payload => request({ command: 'bulkApply', payload }),
      search: query => request({ command: 'searchMembers', payload: {query} }),
      grant: async input => {
        const result = await request({ command: 'grantAdmin', payload: input });
        await store.refresh(); return result;
      },
      update: async (member, department, level) => {
        const result = await request({command:'certify',payload:{member,domain:member.certification?.domain || '产品开发',department,level}});
        await store.refresh(); return result;
      },
      updateDepartment: async (member, department) => {
        const result = await request({command:'updateMemberDepartment',payload:{member,department}});
        await store.refresh(); return result;
      },
      revoke: async member => {
        const result = await request({command:'revokeAdmin',id:member.id,payload:{revision:member.revision,confirmed:true}});
        await store.refresh(); return result;
      },
      demote: async (member, level) => {
        const result = await request({command:'demoteAdmin',id:member.id,payload:{revision:member.revision,level,confirmed:true}});
        await store.refresh(); return result;
      },
    },
    evaluations: { run: async (task, answer) => {
      if (task.camp === 'exploration') throw new Error('探索营任务采用人工审核。');
      const result = await request({ command: 'sandbox', task: taskWrite(task), payload: { answer } });
      if (result.validated === true && typeof result.score === 'number') {
        return {advisory: false, score: result.score, passed: result.passed,
          dimensions: (result.dimensions || []).map(item => ({name: item.name, score: item.score, max: item.maxScore, comment: item.feedback || ''})),
          comment: result.feedback, source: result.model};
      }
      return { advisory: true, score: null, dimensions: [], comment: result.result, source: result.model };
    } },
  };
}
export function createAcademyStore() {
  return createAcademyApi({ getCurrentUser: getCurrentInviteUser });
}
