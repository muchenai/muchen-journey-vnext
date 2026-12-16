import assert from 'node:assert/strict';
import test from 'node:test';
import { renderWorkspace } from '../public/review-native/academy-workspace-views.js';
import { statusForm, rewardMessage } from '../public/review-native/academy-learning-status.js';
import { createCourseCompletions } from '../public/review-native/academy-course-completions.js';

const detail = {
  courseId:'course-1', courseTitle:'课程 <1>', courseRevision:5, learnerName:'学员 <甲>', learnerId:'user-1',
  stage:{label:'待完成课后作业 2', chapter:'章节 A', detail:'表单 <2>'}, percent:66,
  manual:null, status:'learning', actual:'learning', studyStatus:'learning', rewardXp:30, creditedXp:null,
  steps:[
    {key:'material:m1', kind:'material', name:'录播课', label:'课程任务 1', chapter:'第一章', actual:'learning', manual:'completed', status:'completed'},
    {key:'duration:c1', kind:'duration', name:'已累计 3 秒', label:'课时', chapter:'第一章', actual:'learning', status:'learning'},
    {key:'assessment:c1:q', kind:'assessment', name:'试题 A', label:'课后作业 1', chapter:'第一章', actual:'returned', manual:'passed', status:'passed'},
    {key:'homework:h', kind:'homework', name:'表单 <2>', label:'课后作业 2', chapter:'整门课程', actual:'todo', status:'todo'},
  ],
  history:[{actor:'<管理员>',time:'2026-12-16T02:15:59Z',reason:'核对 <script>记录',awardedXp:30,
    changes:[{label:'整门课程',before:'learning',choice:'completed',after:'completed'}]}],
};

function report(superAdmin, scope='academy', row=detail) {
  const data={courses:[], learners:[], progressCourses:[{id:row.courseId,title:row.courseTitle}],
    progress:[row],isSuperAdmin:superAdmin,canPublish:true};
  return renderWorkspace(data,{tab:'progress',search:''},()=>'',scope);
}

test('only super administrators can change status and learner context is kept in the row',()=>{
  const html=report(true);
  assert.match(html,/当前学习阶段/);
  assert.match(html,/待完成课后作业 2/);
  assert.match(html,/章节 A · 表单 &lt;2&gt;/);
  assert.match(html,/data-aw-adjust="course-1" data-learner-id="user-1" data-course-revision="5" data-legacy="false"/);
  assert.doesNotMatch(html,/<甲>|<2>/);
  const limited=report(false);
  assert.match(limited,/当前学习阶段/);
  assert.doesNotMatch(limited,/data-aw-adjust/);
  assert.doesNotMatch(report(true,'village'),/当前学习阶段|data-aw-adjust/);
  const legacy=report(true,'academy',{...detail,legacy:true,manual:true});
  assert.match(legacy,/data-legacy="true"/);
  assert.match(legacy,/已调整/);
  assert.doesNotMatch(legacy,/data-aw-reflections/);
});

test('adjustment form distinguishes source from override, accepts all task types and escapes audit data',()=>{
  const html=statusForm(detail);
  for (const {key} of [...detail.steps,{key:'course'}]) assert.ok(html.includes('data-status-key="'+key+'"'));
  assert.match(html,/恢复自动 · 未及格/);
  assert.match(html,/value="passed" selected>已及格/);
  assert.match(html,/name="reason"[^>]*required[^>]*maxlength="300"/);
  assert.match(html,/学习中 → 已完成/);
  assert.match(html,/发放 30 经验/);
  assert.match(html,/核对 &lt;script&gt;记录/);
  assert.doesNotMatch(html,/<甲>|<script>|<管理员>|<2>/);
  assert.match(html,/type="submit"[^>]*disabled/);
  assert.doesNotMatch(statusForm({...detail,legacy:true,steps:[],history:[]}),/class="aw-status-steps"|调整记录/);
});

test('the reward confirmation describes payment only for first direct completion',()=>{
  assert.match(rewardMessage(detail,'completed'),/将发放 30 经验/);
  for (const amount of [0,20]) {
    const paid={...detail, creditedXp:amount};
    assert.match(rewardMessage(paid,'completed'),/本次不重复发放/);
    for (const status of ['not_started','learning']) assert.match(rewardMessage(paid,status),/保留已发放/);
  }
  assert.match(rewardMessage({...detail,legacy:true},'completed'),/不会发放经验/);
  assert.match(rewardMessage(detail,'auto'),/课程完成审核/);
});

test('manual completion shows actual task totals, retained credit and issuer in the review queue',async()=>{
  const base={...detail,materialCount:2,completedMaterialCount:1,assignmentCount:3,
    passedAssignmentCount:0,alreadyPaid:true,awardedXp:30};
  const queue=createCourseCompletions({refresh(){},request:async()=>({entries:[
    {...base,status:'pending'}, {...base,status:'approved',manual:true},
  ]})});
  await queue.load();
  assert.match(queue.render(),/已发 30 经验（不重复发放）/);
  const approved={dataset:{completionFilter:'approved'}};
  queue.bind({querySelector:()=>null,querySelectorAll:q=>q==='[data-completion-filter]'?[approved]:[]});
  approved.onclick();
  assert.match(queue.render(),/1 \/ 2 项已学完[\s\S]*0 \/ 3 项已通过[\s\S]*手动结课/);
});
