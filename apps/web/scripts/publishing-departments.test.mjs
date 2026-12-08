import test from 'node:test';
import assert from 'node:assert/strict';
import {departmentOptions,departmentLabel,taskCategoryOptions,PUBLISHING_DEPARTMENTS} from '../public/review-native/publishing-departments.js';
import {editableContent,copyAsNewTask,hasUnsavedChanges} from '../public/review-native/task-workflow.js';
import {validateTask,applyDifficultyPreset,rewardBreakdown} from '../public/review-native/core.js';
import {memberRows,editMemberDepartment} from '../public/review-native/member-access.js';
import {reviewView,detailView} from '../public/review-native/native-model.js';
import {renderReview,openSubmission} from '../public/review-native/review.js';
import {openTask} from '../public/review-native/library.js';
import {taskSummaryLabel} from '../public/review-native/task-field-limits.js';

test('departments are grouped and a legacy domain is not silently selected',()=>{
 assert.equal(PUBLISHING_DEPARTMENTS.length,19);
 assert.match(departmentOptions('开发部'),/<optgroup label="职能部门">/);
 assert.match(departmentOptions('开发部'),/<optgroup label="交付线部门">/);
 assert.match(departmentOptions('开发部'),/value="开发部" selected/);
 assert.equal(departmentLabel('产品开发'),'待补充部门');
 assert.match(departmentOptions('产品开发'),/value="" disabled selected/);
});
test('existing super and revoked members can edit department without identity or level inputs',()=>{
 for(const member of [{id:'super',name:'超级管理员',accessRole:'super_admin'},{id:'revoked',name:'已撤销成员',accessRole:'admin',status:'revoked'}]){
  assert.match(memberRows([member]),new RegExp(`data-member-department="${member.id}"`));
  let html='';
  editMemberDepartment({administrators:[member]},{isSuperAdmin:true,openModal:markup=>html=markup},member.id);
  assert.match(html,/保存部门/);
  assert.match(html,/name="department"/);
  assert.doesNotMatch(html,/name="(?:level|access_role)"/);
 }
 let opened=false;
 editMemberDepartment({administrators:[{id:'one'}]},{isSuperAdmin:false,toast:()=>{},openModal:()=>opened=true},'one');
 assert.equal(opened,false);
});
test('department-only changes are dirty and survive copying without rewriting the legacy domain',()=>{
 const task={domain:'数据交付',publishingDepartment:'IT部'};
 const changed={...task,publishingDepartment:'开发部'};
 assert.ok(hasUnsavedChanges(changed,task,{}));
 assert.equal(editableContent(changed).publishingDepartment,'开发部');
 assert.equal(copyAsNewTask(changed,{id:'new'}).domain,'数据交付');
 assert.equal(copyAsNewTask(changed,{id:'new'}).publishingDepartment,'开发部');
 assert.ok(validateTask(task).every(error=>!error.includes('请选择发布部门')));
 assert.ok(validateTask({...task,publishingDepartment:''}).includes('请选择发布部门'));
});
test('member list keeps real identity and actions while showing configured department separately',()=>{
 const html=memberRows([{id:'one',name:'成员',employee_no:'MCE01',departments:['飞书组织'],accessRole:'admin',certification:{domain:'产品开发',department:'IT部',level:'初级'}}]);
 assert.match(html,/<th>身份<\/th><th>部门<\/th><th>等级<\/th>/);
 assert.match(html,/<td>IT部<\/td>/);
 assert.match(html,/部门：飞书组织/);
 assert.match(html,/工号：MCE01/);
 assert.match(html,/data-member-edit="one"/);
});

test('ordinary tasks can publish without files, retain custom XP on copy and use general knowledge outside the staff directory',()=>{
 const task=applyDifficultyPreset({camp:'novice',difficulty:'入门',xp:73,rewardRulesVersion:4,publishingDepartment:'公司通用常识',title:'部门实践任务',summary:'依照任务说明完成实践并提交工作成果。',badges:[{id:'product',weight:100}],materials:[],reviewMode:'manual'});
 assert.deepEqual(validateTask(task),[]);
 assert.equal(task.difficulty,'进阶');
 assert.equal(rewardBreakdown(task).totalPoints,7);
 assert.equal(copyAsNewTask(task,{id:'new'}).xp,73);
 assert.equal(applyDifficultyPreset({...task,xp:0}).xp,0);
 assert.match(taskCategoryOptions('公司通用常识'),/value="公司通用常识" selected/);
 assert.doesNotMatch(departmentOptions(),/公司通用常识/);
});

test('novice review queue, review detail, and task library show exact selected publishingDepartment and unified summary-and-requirements section', async () => {
 assert.equal(taskSummaryLabel({ camp: 'novice' }), '任务简述与要求');
 assert.equal(taskSummaryLabel({ camp: 'exploration' }), '任务简述与要求');

 const taskA = {
  id: '4a18fdfb-4148-4a00-99b6-6ffa3025017b',
  camp: 'novice',
  title: '积分系统基础认知',
  summary: '阅读积分规则并提交核验链接。',
  domain: '产品开发',
  publishingDepartment: '人才发展部',
  difficulty: '入门',
  reviewMode: 'manual',
  badges: [{ id: 'talent-development', weight: 100 }],
  materials: [],
  status: 'published',
 };
 const taskB = {
  ...taskA,
  id: '1ed1a35a-5b61-424f-afbd-dcd69f3bd74',
  title: 'Checklist标注规范1',
  publishingDepartment: '高质量数据构建交付线',
  badges: [{ id: 'data', weight: 100 }],
 };

 const subA = reviewView({
  id: 'rev-a',
  task_id: taskA.id,
  learner_id: 'u1',
  learner_name: '屈新雅',
  learner_is_feishu: true,
  learner_employee_no: 'MCE00002644',
  camp: 'novice',
  task_title: taskA.title,
  domain: '产品开发',
  publishing_department: '人才发展部',
  status: 'ASSIGNED',
  allowed_commands: ['start'],
  decision: null,
  ai_statuses: [],
  submitted_at: '2026-12-08T08:35:00Z',
  submission_version_no: 1,
  revision: 1,
 }, taskA);

 const subB = reviewView({
  id: 'rev-b',
  task_id: taskB.id,
  learner_id: 'u2',
  learner_name: '宗思颖',
  learner_is_feishu: true,
  learner_employee_no: 'MCE00002563',
  camp: 'novice',
  task_title: taskB.title,
  domain: '产品开发',
  status: 'ASSIGNED',
  allowed_commands: ['start'],
  decision: null,
  ai_statuses: [],
  submitted_at: '2026-12-07T08:24:00Z',
  submission_version_no: 1,
  revision: 1,
 }, taskB);

 const store = {
  data: { tasks: [taskA, taskB], submissions: [subA, subB], claims: {}, learners: [] },
  getTask: id => [taskA, taskB].find(t => t.id === id),
  loadSubmission: async () => {},
 };
 const queueHtml = renderReview(store, { reviewCamp: 'novice' });
 assert.match(queueHtml, /人才发展部 · 人工审核/);
 assert.match(queueHtml, /高质量数据构建交付线 · 人工审核/);
 assert.doesNotMatch(queueHtml, /产品开发 · 人工审核/);

 const detailed = detailView(subB, {
  id: 'rev-b',
  revision: 2,
  status: 'FINALIZED',
  allowed_commands: [],
  submission_body: 'https://muchen.feishu.cn/docx/example',
  task_title: taskB.title,
  task_purpose: '先阅读《Checklist 标注规范》，再完成笔试题。',
  task_publishing_department: '高质量数据构建交付线',
  completion_criteria: ['按照学习材料完成任务，提交可核验的答案与依据。'],
  task_learning_materials: [],
  evaluation: { decision: 'PASS', overall_feedback: '通过' },
 }, taskB, 'http://localhost:3000');
 store.data.submissions = [detailed];
 let reviewModal = '';
 await openSubmission(store, { reviewCamp: 'novice', openModal(html) { reviewModal = html; }, toast() {} }, 'rev-b');
 assert.match(reviewModal, /高质量数据构建交付线/);
 assert.match(reviewModal, /<h4>任务简述与要求<\/h4>/);
 assert.match(reviewModal, /先阅读《Checklist 标注规范》，再完成笔试题。/);

 let libraryModal = '';
 openTask(taskB, store, { openModal(html) { libraryModal = html; }, toast() {} });
 assert.match(libraryModal, /<h3>任务简述与要求<\/h3>/);
 assert.doesNotMatch(libraryModal, /尚未添加任务要求/);
 assert.doesNotMatch(libraryModal, /<h3>任务要求<\/h3>/);

 let explorationModal = '';
 openTask({
  id: 'b622417e-7f7b-56a4-8cab-86190161e8d4',
  camp: 'exploration',
  title: '示例｜从一条记录中分清事实与推测',
  summary: '阅读两张材料卡，练习从交班记录中提取可核对的事实。',
  order: 1,
  completionMode: 'learning',
  materials: [],
  status: 'published',
 }, store, { openModal(html) { explorationModal = html; }, toast() {} });
 assert.match(explorationModal, /<h3>任务简述与要求<\/h3>/);
 assert.doesNotMatch(explorationModal, /<h3>任务要求<\/h3>/);
});
