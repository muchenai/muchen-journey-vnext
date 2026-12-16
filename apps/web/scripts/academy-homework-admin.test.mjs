import assert from 'node:assert/strict';
import test from 'node:test';
import {homeworkDetail,homeworkEditor,homeworkIssue,homeworkList,homeworkManager,homeworkResources} from '../public/review-native/academy-homework-view.js';
import {renderWorkspace} from '../public/review-native/academy-workspace-views.js';
import {reviewCommand,reviewEntries,reviewRows} from '../public/review-native/academy-homework-reviews.js';
import {createAcademyWorkspace} from '../public/review-native/academy-workspace.js';
import {createHomeworkAdmin} from '../public/review-native/academy-homework.js';

const work={id:'hw',title:'交付说明',text:'',links:[],files:[],courseId:'c',courseTitle:'试讲',chapterId:null,
  chapterTitle:'',revision:2,xp:10,scope:'selected',learnerIds:['l'],reviewMode:'manual',status:'published',reviewerId:'r1',reviewerName:'老师甲',
  recipients:[{id:'l',name:'学员甲',submission:{status:'submitted',text:'完成',links:[],files:[]}}]};
const data={works:[work],courses:[{id:'c',title:'试讲',chapters:[]}],learners:[{id:'l',name:'学员甲'}],reviewers:[{id:'r1',name:'老师甲'}],canPublish:true};

test('every academy publisher can find homework from the actual course workspace',()=>{
  const workspace={...data,courses:[],tags:[],actorId:'teacher',isSuperAdmin:false};
  const page=(scope,rights)=>renderWorkspace({...workspace,...rights},{tab:'courses'},()=>'',scope);
  assert.match(page('academy'),/data-hw-new/);
  assert.match(page('academy'),/data-aw-tab="homework"/);
  assert.doesNotMatch(page('village'),/data-hw-new|data-aw-tab="homework"/);
  assert.doesNotMatch(page('academy',{canPublish:false}),/data-hw-new|data-aw-tab="homework"/);
  const reviewPage=renderWorkspace(workspace,{tab:'homework'},()=>'', 'academy',homeworkList(data,'all',''));
  assert.doesNotMatch(reviewPage,/data-hw-new|data-aw-new|已布置与草稿|data-hw-open|data-hw-filter="awaiting_xp"/);
  assert.deepEqual([...reviewPage.matchAll(/data-hw-filter="([^"]+)"/g)].map(x=>x[1]),['submitted','history']);
  assert.match(homeworkManager({...data,courses:[]}),/课程上架后即可布置作业/);
  assert.match(homeworkManager({...data,works:[{...work,status:'draft'}]}),/编辑草稿/);
});

test('a homework brief can contain only instructions, only files, only links, or all three',()=>{
  const text='列出两条发现', files=[{id:'f',name:'材料.zip',size:512}], links=['https://example.com/docs/1'];
  for(const clause of [{text},{files},{links},{text,files,links}]) assert.equal(homeworkIssue({...work,...clause},'publish',data.reviewers),'');
  assert.match(homeworkIssue(work,'publish'),/至少填写一项/);
  assert.match(homeworkIssue({...work,text,learnerIds:[]},'publish'),/选择一位/);
  assert.equal(homeworkIssue({...work,learnerIds:[]},'draft'),'');
  assert.match(homeworkIssue({...work,text,links:['javascript:foo']},'publish'),/无效/);
  assert.match(homeworkIssue({...work,files:[{size:4194305}]},'publish'),/4 MB/);
  const html=homeworkEditor(work,data);
  for (const label of ['添加云文档链接','上传图片','上传文件']) assert.ok(html.includes('>'+label+'</button>'));
  assert.match(html,/<input[^>]+type="file"[^>]+accept="image\/\*"[^>]+data-brief-input="image"/);
  const filePicker=html.match(/<input[^>]+data-brief-input="file"[^>]*>/)?.[0];
  assert.ok(filePicker?.includes('multiple') && !filePicker.includes('accept='));
  assert.match(html,/data-brief-kind/);
  assert.match(html,/data-brief-title/);
  assert.match(html,/data-brief-url/);
  assert.match(html,/用链接添加作业材料/);
  assert.match(html,/材料名称/);
  assert.match(html,/内部或外部地址/);
  assert.match(html,/name="text"/);
  const namedUrl='https://example.com/form/1';
  const namedHtml=homeworkResources('请作答',[namedUrl],[],'homework-files',{[namedUrl]:'课后考试<表单>'});
  assert.ok(namedHtml.includes('>课后考试&lt;表单&gt;</a>'));
});

test('independent homework requires an eligible reviewer when publishing, and authors can see status without the answer',()=>{
  const unassigned={...work,text:'说明',reviewerId:null};
  assert.equal(homeworkIssue(unassigned,'draft',[]),'');
  assert.match(homeworkIssue(unassigned,'publish',data.reviewers),/选择审核人/);
  assert.match(homeworkIssue(work,'draft',[]),/^$/);
  assert.match(homeworkEditor(work,data),/value="r1" selected>老师甲/);
  assert.match(homeworkEditor(work,{...data,reviewers:[]}),/暂无可选审核人/);
  const viewOnly={...work,canReview:false,recipients:[{id:'l',name:'学员甲',submission:null,submissionStatus:'submitted'}]};
  assert.match(homeworkDetail(viewOnly),/作业审核人 · 老师甲/);
  assert.match(homeworkDetail(viewOnly),/待作业审核/);
  assert.doesNotMatch(homeworkDetail(viewOnly),/data-hw-review=/);
  assert.match(homeworkManager({...data,works:[viewOnly]}),/1 \/ 1 人已提交/);
  assert.doesNotMatch(homeworkList({...data,works:[viewOnly]},'submitted',''),/data-hw-entry/);
});

test('standalone Academy form titles are required and unique at publication only',()=>{
  const link='https://example.com/task', form='https://team.feishu.cn/share/base/form/shrcnA';
  const second='https://example.com/test';
  const task={...work,links:[link,form,second],linkKinds:{[second]:'form'},
    linkTitles:{[link]:'同名', [form]:'  ',[second]:'同名'},feishuQuizSet:'历史套题'};
  assert.match(homeworkEditor(task,data),/材料名称必填，必须与飞书成绩表中的「套题」完全一致/);
  assert.equal(homeworkIssue(task,'draft',data.reviewers),'');
  assert.match(homeworkIssue(task,'publish',data.reviewers),/请填写飞书表单的材料名称/);
  task.linkTitles[form]=' 同名 ';
  assert.equal(homeworkIssue(task,'draft',data.reviewers),'');
  assert.match(homeworkIssue(task,'publish',data.reviewers),/材料名称「同名」重复/);
  task.linkTitles[form]='课后测验';
  assert.equal(homeworkIssue(task,'publish',data.reviewers),'');
});

test('existing brief files point to the protected staff download and the roster exposes review actions',()=>{
  const html=homeworkResources('<abc>',['https://example.com/?k=1&v=2','javascript:alert(1)'],[{id:'id',name:'文档<1>.pdf',size:8192}]);
  assert.ok(html.includes('&lt;abc&gt;') && html.includes('文档&lt;1&gt;.pdf'));
  assert.ok(html.includes('/api/review-native/homework-files/id'));
  assert.ok(html.includes('https://example.com/?k=1&amp;v=2'));
  assert.doesNotMatch(html,/javascript:/);
  assert.match(homeworkDetail(work),/data-hw-review="l">审核作业/);
  assert.match(homeworkList(data,'submitted',''),/作业审核（1）/);
  assert.match(homeworkList(data,'awaiting_xp',''),/data-hw-entry/);
  assert.doesNotMatch(homeworkEditor(work,data),/提交即完成/);
  assert.doesNotMatch(homeworkEditor(work,data),/name="assignmentType"|作业类型/);
});

test('an unavailable draft course requires a fresh explicit selection before saving or publishing',()=>{
  const draft={...work,status:'draft',courseId:'withdrawn',courseTitle:'旧的课程'};
  const html=homeworkEditor(draft,data);
  assert.ok(html.includes('<select name="courseId" required><option value="" selected disabled>'));
  assert.ok(html.includes('草稿原属「旧的课程」'));
  assert.ok(html.includes('<option value="c">试讲</option>'));
  for(const intent of ['draft','publish']) assert.match(homeworkIssue({...draft,courseId:''},intent),/请选择一门已上架课程/);
  const available=homeworkEditor({...draft,courseId:'c'},data);
  assert.doesNotMatch(available,/原课程已不可用/);
  assert.ok(available.includes('<option value="c" selected>'));
});

test('each review queue opens the correct submission without individual XP awards',()=>{
  const chapter={courseId:'c',courseRevision:2,chapterTitle:'应用',chapterId:'ch',assessmentId:'q',
    prompt:'写反思',type:'reflection',xp:9,learnerId:'l',learnerName:'学员甲',
    submission:{id:'attempt',revision:3,status:'submitted'}};
  const catalog={...data,chapterReviews:[chapter]};
  const [ordinary,embedded]=reviewEntries(catalog);
  assert.notEqual(ordinary.key,embedded.key);
  assert.match(homeworkList(catalog,'awaiting_xp',''),/写反思/);
  assert.match(homeworkList(catalog,'submitted',''),/作业审核（2）[\s\S]+写反思[\s\S]+审核作业/);
  assert.equal(reviewCommand(ordinary,'pass','合格').action,'grade');
  assert.deepEqual(reviewCommand(embedded,'pass','核准'),{action:'gradeChapter',courseId:'c',courseRevision:2,
    submissionId:'attempt',chapterId:'ch',assessmentId:'q',learnerId:'l',revision:3,decision:'pass',feedback:'核准'});
});

test('returned attempts and the completed grade stay viewable without repeating a review action',()=>{
  const prior={text:'初稿',feedback:'补充依据',reviewedAt:'2026-12-01T08:00:00Z'};
  const answer={status:'awaiting_xp',text:'修改稿',reviewedAt:'2026-12-02T08:00:00Z',history:[prior]};
  const snapshot={...data,works:[{...work,recipients:[{...work.recipients[0],submission:answer}]}]};
  assert.deepEqual(reviewRows(snapshot),[]);
  const history=reviewRows(snapshot,true);
  assert.deepEqual(history.map(r=>[r.submission.text,r.submission.status,r.readOnly]),[
    ['修改稿','awaiting_xp',true],['初稿','returned',true]]);
  assert.notEqual(history[0].key,history[1].key);
  const html=homeworkList(snapshot,'history','');
  assert.match(html,/待修改/);
  assert.doesNotMatch(html,/>审核经验<|>审核作业</);
});

test('the course filter covers authorized independent and chapter work, including namesakes and past attempts',()=>{
  const first='a-12345678',second='b-12345678', name='同名<课>';
  const passed={status:'passed',awardedXp:4,history:[{text:'初稿',reviewedAt:'2026-12-01'}]};
  const chapter={courseId:first,courseTitle:name,courseRevision:2,chapterId:'ch',assessmentId:'q',prompt:'章节题目',
    learnerId:'l',learnerName:'学生',submission:{status:'submitted'},xp:6};
  const snapshot={...data,courses:[{id:first,title:name},{id:'empty',title:'无提交课程'}],
    chapterReviews:[chapter],works:[
      {...work,courseId:first,courseTitle:'改名前',title:'独立题目'},
      {...work,id:'other',courseId:second,courseTitle:name,title:'另一门课的题目',recipients:[{id:'l',name:'学生',submission:passed}]},
      {...work,id:'private',courseId:'private-course',courseTitle:'权限外课程',canReview:false},
    ]};
  const pending=homeworkList(snapshot,'submitted','',first);
  assert.match(pending,/作业审核（2）/);
  assert.ok(pending.includes('value="'+first+'" selected>同名&lt;课&gt;（'+first+'）'));
  assert.ok(pending.includes('value="'+second+'">同名&lt;课&gt;（'+second+'）'));
  assert.doesNotMatch(pending,/权限外课程|另一门课的题目/);
  assert.match(pending,/独立题目[\s\S]+审核作业[\s\S]+章节题目[\s\S]+审核作业/);
  assert.match(homeworkList(snapshot,'submitted','',second),/作业审核（0）[\s\S]+这门课程暂无待审核的作业/);
  const history=homeworkList(snapshot,'history','',second);
  assert.match(history,/另一门课的题目/);
  assert.equal((history.match(/>查看记录</g)||[]).length,2);
  assert.doesNotMatch(history,/章节题目|独立题目/);
  assert.match(homeworkList(snapshot,'history','','empty'),/这门课程暂无审核记录/);
});

test('selected course survives tab changes and refresh; revoking its last visible record clears the filter',async()=>{
  const extra={...work,id:'extra',courseId:'other',courseTitle:'同事的课程'};
  let snapshot={...data,works:[work,extra]};
  const admin=createHomeworkAdmin({request:async()=>snapshot,ui:{refresh(){}},isActive:()=>true});
  const course={value:'other'},history={dataset:{hwFilter:'history'}};
  await admin.load();
  assert.match(admin.render(),/value="" selected>全部课程/);
  admin.bind({querySelectorAll:k=>k==='[data-hw-course]'?[course]:k==='[data-hw-filter]'?[history]:[]});
  course.onchange();await admin.load();history.onclick();
  assert.match(admin.render(),/value="other" selected>同事的课程/);
  assert.match(admin.render(),/这门课程暂无审核记录/);
  snapshot={...data,works:[work,{...extra,canReview:false}]};
  await admin.load();
  assert.match(admin.render(),/value="" selected>全部课程/);
  assert.doesNotMatch(admin.render(),/同事的课程/);
});

test('publisher filtering uses the author of each assignment and combines with the course in both review tabs',()=>{
  const teacher='12000000-0000-0000-0000-000000000001', colleague='12000000-0000-0000-0000-000000000002';
  const name='同名<老师>';
  const schoolwork={...work,publisherId:teacher,publisherName:name,title:'本课独立作业'};
  const chapter={courseId:'c',courseTitle:'试讲',courseRevision:1,chapterId:'chapter',assessmentId:'q',
    publisherId:colleague,publisherName:name,prompt:'本课章节题目',learnerId:'l',learnerName:'学员甲',
    submission:{status:'awaiting_xp',history:[{text:'重交前的答案',reviewedAt:'2026-12-01'}]}};
  const catalog={...data,chapterReviews:[chapter],works:[
    schoolwork,{...schoolwork,id:'shared',title:'同事独立作业',publisherId:colleague},
    {...schoolwork,id:'second',title:'第二门课程的作业',courseId:'other',courseTitle:'进阶'},
    {...schoolwork,id:'private',canReview:false,publisherId:'hidden',publisherName:'权限外发布人'},
  ]};
  const all=homeworkList(catalog,'submitted','');
  const picker=all.match(/<select\b[^>]*data-hw-publisher[^>]*>([\s\S]*?)<\/select>/)?.[1];
  assert.ok(picker);
  assert.match(picker,/value="" selected>全部发布人/);
  assert.doesNotMatch(picker,/权限外发布人|老师甲/);
  const choices=[...picker.matchAll(/<option value="([^"]+)"[^>]*>([^<]*)<\/option>/g)];
  assert.deepEqual(choices.map(([,id])=>id).sort(),[teacher,colleague].sort());
  assert.ok(choices.every(([, ,label])=>label.includes('同名&lt;老师&gt;')));
  assert.notEqual(choices[0][2],choices[1][2]);
  const byTeacher=homeworkList(catalog,'submitted','','',teacher);
  assert.match(byTeacher,/作业审核（2）/);
  assert.ok(byTeacher.includes('本课独立作业') && byTeacher.includes('第二门课程的作业'));
  assert.doesNotMatch(byTeacher,/同事独立作业|本课章节题目/);
  const intersection=homeworkList(catalog,'submitted','','c',teacher);
  assert.match(intersection,/作业审核（1）[\s\S]*本课独立作业/);
  assert.doesNotMatch(intersection,/第二门课程的作业|同事独立作业|本课章节题目/);
  const forColleague=homeworkList(catalog,'submitted','','c',colleague);
  assert.match(forColleague,/作业审核（1）/);
  assert.ok(forColleague.includes('同事独立作业') && !forColleague.includes('本课章节题目'));
  const history=homeworkList(catalog,'history','','c',colleague);
  assert.equal((history.match(/>查看记录</g)||[]).length,2);
  assert.match(history,/本课章节题目/);
  assert.doesNotMatch(homeworkList(catalog,'history','','c',teacher),/本课章节题目|>查看记录</);
});

test('publisher selection survives tab changes and refresh, then clears when access changes or the workspace resets',async()=>{
  const first={...work,publisherId:'teacher',publisherName:'发布人甲'};
  const second={...work,id:'other',publisherId:'other-teacher',publisherName:'发布人乙'};
  let snapshot={...data,works:[first,second]};
  const admin=createHomeworkAdmin({request:async()=>snapshot,ui:{refresh(){}},isActive:()=>true});
  const publisher={value:'other-teacher'},course={value:'c'},history={dataset:{hwFilter:'history'}};
  const controls={'[data-hw-publisher]':[publisher],'[data-hw-course]':[course],'[data-hw-filter]':[history]};
  await admin.load();
  admin.bind({querySelectorAll:selector=>controls[selector]||[]});
  publisher.onchange();course.onchange();history.onclick();
  await admin.load();
  assert.match(admin.render(),/aria-pressed="true" data-hw-filter="history"/);
  assert.match(admin.render(),/value="other-teacher" selected>发布人乙/);
  assert.match(admin.render(),/value="c" selected>试讲/);
  snapshot={...data,works:[first,{...second,canReview:false}]};
  await admin.load();
  assert.match(admin.render(),/value="" selected>全部发布人/);
  assert.match(admin.render(),/value="c" selected>试讲/);
  assert.doesNotMatch(admin.render(),/发布人乙/);
  publisher.value='teacher';publisher.onchange();
  assert.match(admin.render(),/value="teacher" selected>发布人甲/);
  admin.reset();await admin.load();
  assert.match(admin.render(),/value="" selected>全部发布人/);
  assert.match(admin.render(),/value="" selected>全部课程/);
});

test('old compose, draft and XP links open the combined review list, and history stays read-only',async t=>{
  const original=globalThis.location;
  t.after(()=>{if(original===undefined)delete globalThis.location;else globalThis.location=original;});
  const approved={...work,recipients:[{...work.recipients[0],submission:{status:'awaiting_xp',reviewedAt:'2026-12-01'}}]};
  const courseWorkspace={actorId:'teacher',isSuperAdmin:false,canPublish:true,tags:[],courses:[],progress:[]};
  t.mock.method(globalThis,'fetch',async url=>Response.json({ok:true,data:url.endsWith('academy-homework')?{...data,works:[approved]}:courseWorkspace}));
  for(const query of ['compose=1','queue=draft','queue=all','queue=awaiting_xp','queue=history']) {
    globalThis.location={search:'?section=homework&'+query};
    const workspace=createAcademyWorkspace({ui:{icon:()=>'',refresh(){},openModal(){assert.fail('old link opened publishing');}},legacy:{}});
    await workspace.activate();
    const html=workspace.render();
    assert.deepEqual([...html.matchAll(/data-hw-filter="([^"]+)"/g)].map(x=>x[1]),['submitted','history']);
    assert.doesNotMatch(html,/data-hw-new|data-hw-open|data-hw-editor|value="draft"/);
    if(query==='queue=history')assert.match(html,/aria-pressed="true" data-hw-filter="history"[\s\S]+查看记录/);
    else assert.match(html,/aria-pressed="true" data-hw-filter="submitted"[\s\S]+暂无待审核/);
  }
});

test('form results group by course, escape source text, and preserve prior review states',()=>{
  const submission={status:'submitted',feishuResult:{result:'<及格>'},history:[{status:'passed',text:'上次通过'}]};
  const snapshot={...data,works:[{...work,recipients:[{id:'l',name:'学员',submission}]}]};
  assert.match(homeworkList(snapshot,'submitted',''),/<details class="hw-course-group" open>/);
  assert.match(homeworkList(snapshot,'submitted',''),/&lt;及格&gt;/);
  assert.equal(reviewRows(snapshot,true)[0].submission.status,'passed');
  assert.doesNotMatch(homeworkEditor(work,data),/name="feishuQuizSet"|关联飞书套题/);
  assert.doesNotMatch(homeworkEditor(work,data),/name="xp"/);
});
