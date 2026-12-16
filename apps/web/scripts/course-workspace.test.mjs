import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import { createAcademyWorkspace } from '../public/review-native/academy-workspace.js';
import {createCourseCompletions} from '../public/review-native/academy-course-completions.js';
import { bindLearnerRoster, permissions, chapterReflections, courseDetail, learnerRoster, renderWorkspace } from '../public/review-native/academy-workspace-views.js';
import { buildRosterCsv, normalizeRosterLearners } from '../public/review-native/learner-roster.js';
import { createEditor, renderEditor } from '../public/review-native/academy-workspace-editor.js';
import { courseIssues, materialControl } from '../public/review-native/academy-course-validation.js';
import { renderVillagePublishType } from '../public/review-native/publish-content-type.js';
import { REVIEW_CAMPS } from '../public/review-native/core.js';
import { learnerPortalHref } from '../public/review-native/learner-links.js';

const ui = {refresh() {}, icon: () => ''};
const catalog = {actorId:'owner',actorName:'成员张三',isSuperAdmin:true,canPublish:true,learners:[],tags:[],courses:[],progress:[],canManageLegacy:true};

test('admin opens the learner portal for the active module and camp',()=>{
  for (const page of ['publish','review','library']) {
    assert.equal(learnerPortalHref(page,'novice'),'/app?view=village');
    assert.equal(learnerPortalHref(page,'exploration'),'/app?view=tasks');
  }
  assert.equal(learnerPortalHref('academy','novice'),'/app?view=academy');
  assert.equal(learnerPortalHref('publish/village-courses','exploration'),'/app?view=village');
  assert.equal(learnerPortalHref('library','all'),'/app?view=dashboard');
  assert.equal(learnerPortalHref('publications','exploration'),'/app?view=dashboard');
});

test('only courses with a live edition link to their learner detail in the same catalog',()=>{
  for (const scope of ['academy','village']) {
    const courses=[
      {id:'live 1',status:'published',revision:1},
      {id:'updated',status:'pending',revision:3,liveRevision:2},
      {id:'draft',status:'draft',revision:1},
      {id:'removed',status:'unpublished',revision:1},
    ];
    const html=renderWorkspace({...catalog,courses},{tab:'courses',search:''},ui.icon,scope);
    assert.ok(html.includes('href="/app?view=' + scope + '&amp;course=live%201"'));
    assert.ok(html.includes('href="/app?view=' + scope + '&amp;course=updated"'));
    assert.equal((html.match(/在学员端查看/g)||[]).length,2);
  }
});

test('only the academy progress toolbar opens the read-only learner roster',()=>{
  const data={...catalog,learners:[{id:'current',name:'示例学员',code:'AC-OLD'}]};
  const html=learnerRoster(data);
  assert.match(html,/学员名单/);
  assert.match(html,/示例学员/);
  assert.doesNotMatch(html,/AC-OLD|学习码|<button/);
  const state={tab:'progress',search:''};
  const academy=renderWorkspace(data,state,ui.icon,'academy');
  assert.match(academy,/data-aw-learners="">学员名单</);
  assert.doesNotMatch(academy,/学习码/);
  const village=renderWorkspace(data,state,ui.icon,'village');
  assert.doesNotMatch(village,/data-aw-learners|学员名单|学习码/);
  assert.match(village,/data-aw-filter="progressCourse"/);
  assert.match(village,/data-aw-reload="">刷新</);
});

test('only publishers see copy for visible courses in the academy course list',()=>{
  const courses=[
    {id:'mine',status:'pending',author:{id:'owner'}},
    {id:'public',status:'published',author:{id:'another'}},
  ];
  const page=(scope,tab,canPublish)=>renderWorkspace({...catalog,courses,isSuperAdmin:false,canPublish},{tab},ui.icon,scope);
  const html=page('academy','courses',true);
  assert.match(html,/data-aw-duplicate="mine">复制</);
  assert.match(html,/data-aw-duplicate="public">复制</);
  assert.doesNotMatch(html,/data-aw-edit="public"/);
  assert.doesNotMatch(page('academy','courses',false),/data-aw-duplicate/);
  assert.doesNotMatch(page('academy','reviews',true),/data-aw-duplicate/);
  assert.doesNotMatch(page('village','courses',true),/data-aw-duplicate/);
});

test('copy opens the returned draft and retries an interrupted copy without creating a second one',async t=>{
  const source={id:'source',title:'原课程',revision:3,status:'published',tags:[],materials:[]};
  const saved={id:'copy',title:'原课程（副本）',revision:1,status:'draft',tags:[],materials:[]};
  const base={...catalog,courses:[source]}, requests=[], messages=[];
  let disconnect;
  t.mock.method(globalThis,'fetch',async(path,options)=>{
    assert.equal(path,'/api/review-native/course-workspace');
    if(!options.body)return Response.json({ok:true,data:base});
    requests.push(JSON.parse(options.body));
    if(requests.length===1)return new Promise((_resolve,reject)=>{disconnect=reject;});
    return Response.json({ok:true,data:{...base,courses:[source,saved],duplicatedCourseId:saved.id}});
  });
  const prevWindow=globalThis.window;
  globalThis.window={scrollTo(){}};
  t.after(()=>{if(prevWindow===undefined)delete globalThis.window;else globalThis.window=prevWindow;});
  const workspace=createAcademyWorkspace({ui:{...ui,toast:message=>messages.push(message)},legacy:{}});
  await workspace.activate();
  const copy={dataset:{awDuplicate:source.id}};
  workspace.bind({querySelectorAll:selector=>selector==='[data-aw-duplicate]'?[copy]:[],querySelector:()=>null});
  const pending=copy.onclick();
  assert.ok(copy.disabled);
  await copy.onclick();
  assert.equal(requests.length,1);
  disconnect(new Error('连接中断'));
  await pending;
  assert.equal(copy.disabled,false);
  assert.deepEqual(messages,['连接中断']);
  await copy.onclick();
  const [first,retry]=requests;
  assert.deepEqual(retry,first);
  assert.match(first.creationId,/^[0-9a-f-]{36}$/);
  assert.deepEqual(first,{action:'duplicateCourse',id:source.id,revision:3,creationId:first.creationId});
  assert.equal(workspace.publicationCourse().id,saved.id);
  assert.equal(workspace.publicationCourse().status,'draft');
  assert.match(workspace.render(),/编辑课程/);
  assert.equal(messages.at(-1),'已复制为课程草稿');
  workspace.publicationCourse().title='独立修改';
  assert.equal(source.title,'原课程');
});

test('village progress shows the current directory identity on its own learner row',()=>{
  const progress = {learnerName:'同名学员',courseId:'course',courseTitle:'测试',courseRevision:2,watchedSeconds:72.55,
    percent:1,status:'learning',completedChapters:0,chapterCount:1};
  const data = {...catalog, progressCourses:[{id:'course',title:'测试'}], learners:[
    {id:'current',memberProfile:{name:'飞书名',avatar:'https://example.com/photo.jpg',employeeNo:'M123',
      jobTitle:'讲师<高级>',departmentPaths:['研发中心 / 开发部','研发中心 / 培训部'],departments:['开发部']}},
    {id:'namesake',memberProfile:null},
  ],progress:[{...progress,learnerId:'current'},{...progress,learnerId:'namesake'}]};
  const render = scope=>renderWorkspace(data,{tab:'progress',search:''},ui.icon,scope);
  const rows = render('village').match(/<tr data-aw-searchable=.*?<\/tr>/gs);
  assert.equal(rows.length,2);
  assert.match(rows[0],/src="https:\/\/example\.com\/photo\.jpg"[^>]+referrerpolicy="no-referrer"/);
  assert.match(rows[0],/<strong>飞书名<\/strong><small>工号：M123<\/small><small>职务：讲师&lt;高级&gt;<\/small><small>部门：研发中心 \/ 开发部；研发中心 \/ 培训部/);
  assert.match(rows[0],/1 分 12 秒/);
  assert.match(rows[0],/data-aw-reflections="course" data-learner-id="current" data-course-revision="2">查看提交</);
  assert.match(rows[1],/data-aw-reflections="course" data-learner-id="namesake"/);
  assert.match(rows[1],/<td>同名学员<\/td>/);
  assert.doesNotMatch(rows[1],/飞书名|M123|aw-progress-person/);
  assert.doesNotMatch(render('academy'),/aw-progress-person|飞书名|M123|查看心得/);
});

test('published course reports list learners in their own state and show both sources of elapsed time',()=>{
  const names = {completed:'学员甲',learning:'学员乙',not_started:'学员丙'};
  const data = {...catalog,progressCourses:[{id:'c1',title:'学习材料'}],
    progress:Object.entries(names).map(([stage,name])=>({courseId:'c1',learnerId:stage,learnerName:name,
      studyStatus:stage,studySeconds:stage==='not_started'?0:62,linkStudySeconds:stage==='not_started'?0:32,
      watchedSeconds:stage==='not_started'?0:30,percent:stage==='completed'?100:0}))};
  for (const scope of ['academy','village']) {
    const html = renderWorkspace(data,{tab:'progress',search:''},ui.icon,scope);
    for (const [label,name] of [['已完成','学员甲'],['学习中','学员乙'],['未学习','学员丙']]) {
      const section = html.split('<section aria-label="' + label + '">')[1].split('</section>')[0];
      assert.ok(section.includes('<h3>' + label + '（1）</h3>'));
      assert.ok(section.includes(name));
      if (label !== '未学习') assert.match(section,/1 分 2 秒<small [^>]*>视频 0 分 30 秒 · 外链 0 分 32 秒/);
    }
  }
});

test('chapter reflections preserve submission order, line breaks and literal markup',()=>{
  const html=chapterReflections({learnerName:'学员甲',courseTitle:'必修课程',chapters:[
    {title:'起步',text:'  一句话\n<b>学员的原文</b>  ',submittedAt:'2026-11-26T02:03:04Z'},
    {title:'练习<script>',text:null,submittedAt:null},
  ]});
  assert.match(html,/学员甲 · 必修课程/);
  assert.match(html,/<h3>第 1 章 · 起步<\/h3>[\s\S]*提交于 [\s\S]*<p class="aw-preserve">  一句话\n&lt;b&gt;学员的原文&lt;\/b&gt;  <\/p>[\s\S]*第 2 章 · 练习&lt;script&gt;[\s\S]*未提交心得/);
});

test('only a reflection click loads its row and a closed dialog ignores the response',async t=>{
  let finish;
  const calls=[];
  t.mock.method(globalThis,'fetch',async (url,init)=>{
    calls.push({url,init});
    if (url.endsWith('?camp=village')) return Response.json({ok:true,data:catalog});
    return new Promise(resolve=>{finish=resolve;});
  });
  const body={innerHTML:''};
  const modal=Object.assign(new EventTarget(),{
    classList:{add(){}},setAttribute(){},
    querySelector:selector=>selector==='[data-aw-reflection-body]'?body:null,
  });
  const workspace=createAcademyWorkspace({ui:{...ui,openModal(html,ready){ready(modal);}},legacy:{},scope:'village'});
  const button={dataset:{awReflections:'course',learnerId:'current',courseRevision:'3'}};
  await workspace.activate();
  workspace.bind({querySelectorAll:selector=>selector==='[data-aw-reflections]'?[button]:[],querySelector:()=>null});
  assert.equal(calls.length,1);
  button.onclick();
  assert.equal(calls[1].url,'/api/review-native/course-workspace/village-reflections?courseId=course&learnerId=current&camp=village&courseRevision=3');
  assert.equal(calls[1].init.signal.aborted,false);
  modal.dispatchEvent(new Event('review-close'));
  assert.equal(calls[1].init.signal.aborted,true);
  finish(Response.json({ok:true,data:{courseTitle:'旧课程',learnerName:'学员',chapters:[]}}));
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(body.innerHTML,'');
});

test('progress filters use report access, including courses without learners and a revoked selection',()=>{
  const courses = [
    {id:'own',title:'我的草稿标题',status:'published'},
    {id:'review',title:'仅可审核课程',status:'published'},
  ];
  const data = {...catalog,courses,progressCourses:[{id:'own',title:'我的在架标题'},{id:'empty',title:'暂无学员的课程'}],
    progress:[
      {courseId:'own',courseTitle:'我的在架标题',learnerName:'本课学员'},
      {courseId:'review',courseTitle:'仅可审核课程',learnerName:'其他学员'},
    ]};
  for(const scope of ['academy','village']){
    const state={tab:'progress',search:'',progressCourse:'review'};
    const html=renderWorkspace(data,state,ui.icon,scope);
    assert.match(html,/value="" selected>全部课程/);
    assert.match(html,/我的在架标题/);
    assert.match(html,/暂无学员的课程/);
    assert.match(html,/本课学员/);
    assert.doesNotMatch(html,/仅可审核课程|其他学员|我的草稿标题/);
    assert.doesNotMatch(renderWorkspace({...data,progressCourses:[]},state,ui.icon,scope),/我的在架标题|本课学员/);
  }
});

test('denied workspace refresh clears the last successful report',async t=>{
  const data = {...catalog,courses:[{id:'c1',title:'先前可见课程',tags:[],author:{id:'owner'}}]};
  const fetch = t.mock.method(globalThis,'fetch',async()=>Response.json({ok:true,data}));
  const workspace=createAcademyWorkspace({ui,legacy:{}});
  await workspace.activate();
  assert.match(workspace.render(),/先前可见课程/);
  fetch.mock.mockImplementation(async()=>Response.json({ok:false,error:'权限已撤销'},{status:403}));
  await workspace.activate();
  assert.match(workspace.render(),/权限已撤销/);
  assert.doesNotMatch(workspace.render(),/先前可见课程|学习情况/);
});

test('course validation orders fields and preserves the different draft and publication requirements',()=>{
  const editor=createEditor(null,'village');
  editor.course.minutes=0;
  editor.course.rewardXp=-1;
  assert.deepEqual(courseIssues(editor,false).map(i=>i.selector),['[name=title]','[name=hours]','[name=rewardXp]']);
  editor.course.minutes=10;
  editor.course.rewardXp=20;
  editor.course.title='已有标题';
  assert.equal(courseIssues(editor,false).length,0);
  assert.deepEqual(courseIssues(editor,true).map(i=>i.selector),[materialControl]);
  editor.scope='academy';
  assert.deepEqual(courseIssues(editor,true).map(i=>i.selector),[materialControl]);
});

test('courses with existing reflection review settings can be published with just their learning material',()=>{
  for (const scope of ['academy','village']) {
    const course=createEditor(null,scope).course;
    course.title='入职学习';
    course.materials=[{id:'m',title:'入职手册',kind:'link',url:'https://example.com/guide'}];
    course.chapters[0].sections[0].materialIds=['m'];
    course.contentText='旧课程讲义';
    course.rubric='旧心得标准';
    const editor=createEditor(course,scope);
    assert.deepEqual(courseIssues(editor,true),[]);
    assert.ok(!('contentText' in editor.course) && !('rubric' in editor.course));
    const form=renderEditor(editor,[],true,ui.icon);
    assert.match(form,/上传学习任务材料/);
    assert.doesNotMatch(form,/章节心得评审|data-aw-transcript|name="(?:contentText|rubric)"/);
    const detail=courseDetail(course,scope);
    assert.match(detail,/入职手册/);
    assert.doesNotMatch(detail,/课程正文或讲义|心得评审标准|旧课程讲义|旧心得标准/);
  }
});

test('incomplete section in another chapter is identified by its stable IDs for focus after navigation',()=>{
  const editor=createEditor(null,'village');
  editor.course.title='必修课程';
  const chapter=editor.course.chapters[0], assigned=chapter.sections[0];
  assigned.materialIds=['m1'];
  editor.course.materials.push({id:'m1',kind:'link'});
  const empty={id:'new-sec',title:'',materialIds:[]};
  editor.course.chapters.push({id:'new-ch',title:'第二章',sections:[empty],homework:'',exam:''});
  assert.deepEqual(courseIssues(editor,true).map(({selector,chapter,section})=>[selector,chapter,section]),[
    ['[name=sectionTitle]','new-ch','new-sec'],[materialControl,'new-ch','new-sec'],
  ]);
  empty.title='第二小节';
  editor.linkDrafts.set(empty,{linkUrl:'https://example.com'});
  assert.deepEqual(courseIssues(editor,false).map(i=>i.selector),['[name=linkUrl]']);
});

test('authenticated workspace renders the catalog, registered account and retained legacy entry',async t=>{
  const calls=[];
  t.mock.method(globalThis,'fetch',async(path,options)=>{
    calls.push({path,options});
    return Response.json({ok:true,data:catalog});
  });
  const workspace=createAcademyWorkspace({ui,legacy:{}});
  await workspace.activate();
  assert.equal(calls[0].path,'/api/review-native/course-workspace');
  assert.equal(calls[0].options.credentials,'same-origin');
  const html=workspace.render();
  assert.match(html,/成员张三/);
  assert.match(html,/超级管理员/);
  assert.match(html,/发布审核/);
  assert.match(html,/学习情况/);
  assert.match(html,/原有课程与员工分享记录/);
  assert.doesNotMatch(html,/data-aw-actor/);
});

test('village entry opens its chapter editor with an independent draft and a 2 GB video upload',async t=>{
  t.mock.method(globalThis,'fetch',async path=>{
    assert.equal(path,'/api/review-native/course-workspace?camp=village');
    return Response.json({ok:true,data:catalog});
  });
  const workspace=createAcademyWorkspace({ui,legacy:{},scope:'village'});
  await workspace.startPublishing(true);
  const html=workspace.render();
  assert.match(html,/新增必修课程/);
  assert.match(html,/上传学习任务材料/);
  assert.match(html,/每个视频最大 2 GB/);
  assert.equal(workspace.publicationCourse().required,true);
  assert.ok(workspace.publicationCourse().creationId);
  assert.equal(workspace.publicationCourse().chapters.length,1);
});

test('village management keeps the publishing controls behind the new publication button',async t=>{
  t.mock.method(globalThis,'fetch',async()=>Response.json({ok:true,data:catalog}));
  const source=readFileSync(new URL('../public/review-native/app.js',import.meta.url),'utf8');
  function appFunction(name) {
    const match=source.match(new RegExp('^function '+name+'\\([\\s\\S]*?^\\}', 'm'));
    assert.ok(match,`Missing application function ${name}`);
    return match[0];
  }
  const context=vm.createContext({ui:{...ui,isSuperAdmin:true},REVIEW_CAMPS,renderVillagePublishType});
  for(const name of ['renderVillageCoursePublication','renderCampField','openVillagePublicationChooser']){
    vm.runInContext(appFunction(name),context);
  }
  const workspace=createAcademyWorkspace({ui,legacy:{},scope:'village',onNewPublication:context.openVillagePublicationChooser});
  context.villageCourses=workspace;
  await workspace.showCourseList();
  const list=context.renderVillageCoursePublication();
  assert.match(list,/新手村任务管理/);
  assert.match(list,/data-aw-new/);
  assert.doesNotMatch(list,/data-course-camp|data-publish-kind/);
  assert.equal(workspace.publicationCourse(),undefined);

  const button={};
  workspace.bind({querySelectorAll:selector=>selector==='[data-aw-new]'?[button]:[],querySelector:()=>null});
  const types=['required','elective'].map(value=>({value}));
  let html, opened=false;
  const actions=[];
  Object.assign(context,{
    villagePublishPage:'publish/village-courses',
    openModal(contents,ready) {
      html=contents;
      opened=true;
      ready({setAttribute(){},querySelectorAll:()=>types,querySelector:()=>({})});
    },
    closeModal(){opened=false;},
    navigate:(...args)=>actions.push(['navigate',...args]),
    taskWorkflow:{start:(...args)=>actions.push(['start',...args])},
  });
  for(const type of types){
    button.onclick();
    assert.equal(opened,true);
    assert.match(html,/<input[^>]+value="novice"[^>]+\bchecked\b/);
    assert.doesNotMatch(html,/<input[^>]+value="exploration"[^>]+\bchecked\b/);
    assert.deepEqual([...html.matchAll(/data-publish-kind="([^"]+)"[^>]*>/g)].map(match=>match[1]),['required','elective']);
    assert.doesNotMatch(html,/data-publish-kind="[^"]+"[^>]*\bchecked\b/);
    assert.deepEqual(actions,[]);
    type.checked=true;
    type.onchange();
    assert.equal(opened,false);
    assert.deepEqual(actions.pop(),type.value==='required' ? ['navigate','publish/village-courses','required'] : ['start',null,'novice']);
  }
});


test('member certification controls publishing and approval in academy and village',()=>{
  const pending = {id:'p',title:'普通管理员提交',tags:[],author:{id:'author'}, status:'pending'};
  const list = {...catalog, courses:[pending]};
  const ordinary = {...list, isSuperAdmin:false, actorId:'author', canManageLegacy:false};
  for(const camp of ['academy','village']) {
    const state={tab:'reviews',tag:'',status:'',search:''};
    const superPage=renderWorkspace(list,state,ui.icon,camp);
    const ordinaryPage=renderWorkspace(ordinary,state,ui.icon,camp);
    assert.match(superPage,/超级管理员/);
    assert.match(superPage,/data-aw-decide="p"/);
    assert.match(ordinaryPage,/普通管理员/);
    assert.match(ordinaryPage,/我的提交/);
    assert.match(ordinaryPage,/data-aw-new/);
    assert.doesNotMatch(ordinaryPage,/data-aw-decide|data-aw-legacy/);
    const promoted={...list,actorId:'author'};
    assert.match(renderWorkspace(promoted,state,ui.icon,camp),/data-aw-decide="p"/);
    assert.equal(permissions(ordinary).canReview(pending),false);
    assert.equal(permissions(promoted).canReview({...pending,status:'published'}),false);
  }
});
test('only academy super admins see the completion queue and its approval sends the displayed learning round', async()=>{
  const page=(scope,superAdmin)=>renderWorkspace({...catalog,isSuperAdmin:superAdmin},{tab:'completions'},ui.icon,scope,'待审队列');
  assert.match(page('academy',true),/学习情况[\s\S]+课程完成审核[\s\S]+待审队列/);
  assert.doesNotMatch(page('village',true),/课程完成审核|待审队列/);
  assert.doesNotMatch(page('academy',false),/课程完成审核|待审队列/);
  const row={courseId:'c',learnerId:'u',revision:3,reviewKey:'round-a',courseTitle:'入门',learnerName:'学员甲',
    status:'pending',materialCount:1,assignmentCount:2,rewardXp:10};
  const expected={courseId:'c',learnerId:'u',revision:3,reviewKey:'round-a'};
  const post=[],views=[];
  const queue=createCourseCompletions({refresh(){},isActive:()=>true,reloadWorkspace:()=>views.push('学情'),toast(){},
    request:async(path,body)=>{
      assert.equal(path,'/api/review-native/course-completions');
      if(body) {post.push(body);return {entries:[{...row,status:'approved',awardedXp:10}]};}
      return {entries:[row]};
    }});
  await queue.load();
  assert.match(queue.render(),/学员甲[\s\S]+2 \/ 2 项已通过/);
  const approve={dataset:{completionApprove:JSON.stringify(['c','u',3,'round-a'])}}, approved={dataset:{completionFilter:'approved'}};
  queue.bind({querySelector:()=>null,querySelectorAll:selector=>selector==='[data-completion-approve]'?[approve]:[approved]});
  await Promise.all([approve.onclick(),approve.onclick()]);
  assert.deepEqual(post,[expected]);
  assert.deepEqual(views,['学情']);
  assert.match(queue.render(),/暂无待审核/);
  approved.onclick();
  assert.match(queue.render(),/已发 10 经验/);
  queue.reset();
  assert.doesNotMatch(queue.render(),/学员甲/);
});

test('detailed learner roster supports multi-select courses and study stages, deduplicates rows without quiz content, and exports CSV', () => {
  const details = [
    {
      id: 'u1', name: '李忠旭', accountName: 'lzx', employeeNo: 'MCE001', feishuId: 'ou_001', jobTitle: '算法工程师',
      departments: ['开发部'], departmentPaths: ['研发中心 / 开发部'], avatar: '', accountType: 'feishu',
      totalCourses: 2, completedCourses: 1, startedCourses: 2, totalStudySeconds: 1200, totalEarnedXp: 20,
      items: [
        {
          courseId: 'c1', courseTitle: 'AI 导论', percent: 100, studyStage: 'completed', studySeconds: 900,
          completedChapters: 1, chapterCount: 1, courseEarnedXp: 20, studyUpdatedAt: '2026-12-13T10:00:00Z',
          workKey: 'ch:c1:ch1:q1', workKind: 'chapter', chapterTitle: '第一章', workTitle: '初步认识AI表单考试',
          prompt: '完成表单测验', gradeStatus: 'passed', resultLabel: '及格', score: 95, correctCount: 19,
          attemptCount: 1, answerText: '及格', answerLinks: [], answerFiles: [], feedback: '', submittedAt: '2026-12-13T10:05:00Z',
        },
        {
          courseId: 'c1', courseTitle: 'AI 导论', percent: 100, studyStage: 'completed', studySeconds: 900,
          completedChapters: 1, chapterCount: 1, courseEarnedXp: 20, studyUpdatedAt: '2026-12-13T10:00:00Z',
          workKey: 'ch:c1:ch1:q2', workKind: 'chapter', chapterTitle: '第一章', workTitle: '第二道作业题',
          prompt: '简答题', gradeStatus: 'passed', resultLabel: '及格', score: 88, correctCount: null,
          attemptCount: 1, answerText: '完成', answerLinks: [], answerFiles: [], feedback: '', submittedAt: '2026-12-13T10:06:00Z',
        },
        {
          courseId: 'c3', courseTitle: '智能体开发', percent: 30, studyStage: 'pending_review', studySeconds: 300,
          completedChapters: 1, chapterCount: 1, courseEarnedXp: 0, studyUpdatedAt: '2026-12-13T11:00:00Z',
        },
      ],
    },
    {
      id: 'u2', name: '李鑫波', accountName: '李鑫波', employeeNo: 'MCE002', feishuId: 'ou_002', jobTitle: '测试工程师',
      departments: ['测试部'], departmentPaths: ['研发中心 / 测试部'], avatar: '', accountType: 'feishu',
      totalCourses: 1, completedCourses: 0, startedCourses: 1, totalStudySeconds: 300, totalEarnedXp: 0,
      items: [{
        courseId: 'c2', courseTitle: '大模型实战', percent: 50, studyStage: 'learning', studySeconds: 300,
        completedChapters: 0, chapterCount: 1, courseEarnedXp: 0, studyUpdatedAt: '2026-12-13T09:00:00Z',
        workKey: 'ch:c2:ch1:q1', workKind: 'chapter', chapterTitle: '第一章', workTitle: '初步认识AI表单考试',
        prompt: '完成表单测验', gradeStatus: 'failed', resultLabel: '不及格', score: 52, correctCount: 10,
        attemptCount: 2, answerText: '不及格', answerLinks: [], answerFiles: [], feedback: '请重做', submittedAt: '2026-12-13T09:10:00Z',
      }],
    },
    {
      id: 'u3', name: '试点新人', accountName: '试点新人', employeeNo: '', feishuId: '', jobTitle: '',
      departments: [], departmentPaths: [], avatar: '', accountType: 'trial',
      totalCourses: 1, completedCourses: 0, startedCourses: 0, totalStudySeconds: 0, totalEarnedXp: 0,
      items: [{
        courseId: 'c1', courseTitle: 'AI 导论', percent: 0, studyStage: 'not_started', studySeconds: 0,
        completedChapters: 0, chapterCount: 1, courseEarnedXp: 0, studyUpdatedAt: null,
        workKey: 'ch:c1:ch1:q1', workKind: 'chapter', chapterTitle: '第一章', workTitle: '初步认识AI表单考试',
        prompt: '完成表单测验', gradeStatus: 'unsubmitted', resultLabel: '未作答', score: null, correctCount: null,
        attemptCount: 0, answerText: '', answerLinks: [], answerFiles: [], feedback: '', submittedAt: null,
      }],
    },
  ];
  const data = { ...catalog, learners: details.map(d => ({ id: d.id, name: d.name })), learnerRosterDetails: details };
  const html = learnerRoster(data);
  assert.doesNotMatch(html, /<button/);
  assert.doesNotMatch(html, /做题内容|初步认识AI表单考试|第二道作业题|分数区间|及格情况|关键词搜索|95 分|52 分/);
  assert.deepEqual([...html.matchAll(/data-roster-multi="([^"]+)"/g)].map(m => m[1]), ['courseId', 'studyStage']);
  assert.deepEqual([...html.matchAll(/<select name="([^"]+)"/g)].map(m => m[1]), ['xpFilter', 'viewMode']);
  assert.match(html, /导出学员名单/);
  assert.equal((html.match(/AI 导论<\/strong>/g) || []).length, 2);
  assert.match(html, /MCE001[\s\S]*ou_001[\s\S]*研发中心 \/ 开发部[\s\S]*AI 导论[\s\S]*已完课[\s\S]*已获 20 XP/);
  assert.match(html, /MCE002[\s\S]*ou_002[\s\S]*大模型实战[\s\S]*学习中/);
  assert.match(html, /试点新人[\s\S]*未学习/);

  const makeBox = (name, value, checked = false, allGroup = null) => ({
    name,
    value,
    checked,
    getAttribute: attr => (attr === 'data-multi-all' ? allGroup : null),
  });
  const courseAllBox = makeBox('', '', true, 'courseId');
  const courseBoxes = [makeBox('courseId', 'c1'), makeBox('courseId', 'c2'), makeBox('courseId', 'c3')];
  const stageAllBox = makeBox('', '', true, 'studyStage');
  const stageBoxes = [
    makeBox('studyStage', 'completed'),
    makeBox('studyStage', 'pending_review'),
    makeBox('studyStage', 'learning'),
    makeBox('studyStage', 'not_started'),
  ];
  const courseLabelNode = { textContent: '全部课程', title: '全部课程' };
  const stageLabelNode = { textContent: '全部学习状态', title: '全部学习状态' };
  const values = { xpFilter: 'all', viewMode: 'detail' };
  const listeners = {};
  let exportClick = null;
  const statsNode = { innerHTML: '' }, resultsNode = { innerHTML: '' }, classes = new Set();
  const exportBtn = { addEventListener: (ev, fn) => { if (ev === 'click') exportClick = fn; } };
  const form = {
    elements: { namedItem: k => (k in values ? { get value() { return values[k]; } } : null) },
    querySelector: sel => sel === '[data-multi-all="courseId"]' ? courseAllBox
      : sel === '[data-multi-all="studyStage"]' ? stageAllBox
      : sel === '[data-multi-label="courseId"]' ? courseLabelNode
      : sel === '[data-multi-label="studyStage"]' ? stageLabelNode
      : null,
    querySelectorAll: sel => sel === 'input[name="courseId"]' ? courseBoxes
      : sel === 'input[name="studyStage"]' ? stageBoxes
      : [],
    addEventListener: (ev, fn) => { listeners[ev] = fn; },
  };
  const modal = {
    classList: { add: c => classes.add(c) },
    querySelector: sel => sel === '[data-roster-filters]' ? form
      : sel === '[data-roster-stats]' ? statsNode
      : sel === '[data-roster-results]' ? resultsNode
      : sel === '[data-roster-export]' ? exportBtn
      : null,
  };
  bindLearnerRoster(modal, data);
  assert.ok(classes.has('aw-roster-modal'));
  assert.equal(typeof exportClick, 'function');

  // Multi-select 2 courses (c1 + c2) and 2 study stages (completed + learning)
  courseBoxes[0].checked = true;
  listeners.change({ target: courseBoxes[0] });
  courseBoxes[1].checked = true;
  listeners.change({ target: courseBoxes[1] });
  stageBoxes[0].checked = true;
  listeners.change({ target: stageBoxes[0] });
  stageBoxes[2].checked = true;
  listeners.change({ target: stageBoxes[2] });

  assert.equal(courseAllBox.checked, false);
  assert.equal(stageAllBox.checked, false);
  assert.equal(courseLabelNode.textContent, 'AI 导论、大模型实战');
  assert.equal(stageLabelNode.textContent, '已完课、学习中');
  assert.match(resultsNode.innerHTML, /李忠旭[\s\S]*AI 导论/);
  assert.match(resultsNode.innerHTML, /李鑫波[\s\S]*大模型实战/);
  assert.doesNotMatch(resultsNode.innerHTML, /智能体开发|试点新人/);

  // Clicking "全部课程" resets course selection while keeping multi-selected study stages
  listeners.change({ target: courseAllBox });
  assert.equal(courseAllBox.checked, true);
  assert.ok(courseBoxes.every(b => !b.checked));
  assert.equal(courseLabelNode.textContent, '全部课程');

  // Reset stages too, then test xpFilter and summary mode
  listeners.change({ target: stageAllBox });
  assert.equal(stageLabelNode.textContent, '全部学习状态');

  values.xpFilter = 'earned';
  listeners.change({});
  assert.match(resultsNode.innerHTML, /李忠旭/);
  assert.doesNotMatch(resultsNode.innerHTML, /李鑫波|试点新人/);

  values.xpFilter = 'all';
  values.viewMode = 'summary';
  listeners.change({});
  assert.match(resultsNode.innerHTML, /已完课 1/);
  assert.doesNotMatch(resultsNode.innerHTML, /均分/);

  const normalized = normalizeRosterLearners(data);
  const multiCourseEntries = [
    { learner: normalized[0], courseId: 'c1', courseTitle: 'AI 导论', studyStage: 'completed', percent: 100 },
    { learner: normalized[1], courseId: 'c2', courseTitle: '大模型实战', studyStage: 'learning', percent: 50 },
  ];
  const csvMulti = buildRosterCsv(multiCourseEntries);
  assert.ok(csvMulti.startsWith('\uFEFF'));
  assert.equal(
    csvMulti.slice(1),
    [
      '"姓名","员工编号","部门","课程名称","学习状态"',
      '"李忠旭","MCE001","研发中心 / 开发部","AI 导论","已完课"',
      '"李鑫波","MCE002","研发中心 / 测试部","大模型实战","学习中"',
    ].join('\r\n'),
  );
});

test('roster CSV always has five columns and exports a separate row for each matching course', () => {
  const learner = { id: 'u1', name: '陈星', employeeNo: '0007', departments: ['开发部'], feishuId: 'private_id' };
  const pending = { learner, courseId: 'c1', courseTitle: '课程一', studyStage: 'pending_review', percent: 100 };
  const notStarted = { learner, courseId: 'c2', courseTitle: '课程二', studyStage: 'not_started', percent: 0 };
  const header = '\uFEFF"姓名","员工编号","部门","课程名称","学习状态"';
  const first = '"陈星","0007","开发部","课程一","学习中"';
  const second = '"陈星","0007","开发部","课程二","未学习"';
  assert.equal(buildRosterCsv([]), header);
  assert.equal(buildRosterCsv([pending]), [header, first].join('\r\n'));
  assert.equal(buildRosterCsv([notStarted, pending]), [header, first, second].join('\r\n'));
});

test('roster CSV preserves escaping and leaves missing employee data blank', () => {
  const learner = { name: '=名称', feishuId: 'private_id', departmentPaths: ['中心,开发部', '中心 / 运营部'] };
  const entry = { learner, courseTitle: 'AI "基础"\n入门', studyStage: 'learning' };
  assert.equal(buildRosterCsv([entry]).split('\r\n')[1], '"\'=名称","","中心,开发部；中心 / 运营部","AI ""基础"" 入门","学习中"');
});
