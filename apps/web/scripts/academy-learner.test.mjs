import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import ts from 'typescript';
import * as React from 'react';
import * as jsx from 'react/jsx-runtime';
import { renderToStaticMarkup } from 'react-dom/server';
import { estimatedTime, hoursFromMinutes, minutesFromHours } from '../public/review-native/learning-duration.js';
import * as taskLabels from '../public/review-native/academy-task-label.js';

const id = '11111111-1111-4111-8111-111111111111';
const root = new URL('../src/', import.meta.url);
const next = { NextResponse: { json: (data, init) => Response.json(data, init) } };
class ApiRequestError extends Error { constructor(message, status) { super(message); this.status = status; } }
function load(path, dependencies, extras = {}) {
  const code = ts.transpileModule(readFileSync(new URL(path, root), 'utf8'), { fileName: path, compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX } }).outputText;
  const compiledModule = { exports: {} };
  vm.runInNewContext(code, { module: compiledModule, exports: compiledModule.exports, require: name => dependencies[name], Request, Response, Headers, URL, Buffer, ...extras });
  return compiledModule.exports;
}

test('hour fields preserve old editions and fractional-hour estimates', () => {
  assert.equal(estimatedTime(90), '1.5 小时');
  assert.equal(minutesFromHours('0.25'), 15);
  for (const minutes of [0.1, 1, 11, 37.1, 87, 1440, 100000]) {
    assert.equal(minutesFromHours(hoursFromMinutes(minutes), 1), minutes);
  }
  assert.equal(hoursFromMinutes(''), '');
  assert.ok(Number.isNaN(minutesFromHours('')));
});

test('a single answer preserves mixed text, indexes links and reopens legacy separate links without duplication', () => {
  const {answerContent,initialAnswer} = load('lib/homework-answer.ts', {});
  const url = 'https://docs.example.com/lesson?id=2';
  const content = '我的答案：请参阅 ' + url + '，并对照附件。\n保留这一行。';
  const saved = answerContent(content);
  assert.equal(saved.text, content);
  assert.deepEqual(Array.from(saved.links), [url]);
  assert.equal(initialAnswer(saved.text, saved.links), content);
  const oldText = '课'.repeat(8000);
  const oldAnswer = answerContent(initialAnswer(oldText, [url]));
  assert.equal(oldAnswer.text, oldText);
  assert.deepEqual(Array.from(oldAnswer.links), [url]);
  assert.equal(answerContent('这句含有 <strong>文字</strong> 和未完成的地址 https://').text,
    '这句含有 <strong>文字</strong> 和未完成的地址 https://');
});

test('chapter assessment totals support old exam and homework submissions and multiple new assignments', () => {
  const model = load('lib/academy-chapters.ts', {});
  assert.equal(model.completionStageLabel('pending'), '待课程完成审核');
  assert.equal(model.completionStageLabel('assignments'), '待完成课后作业');
  assert.equal(model.completionStageLabel(null), '');
  const learned = new Set(['m']);
  const old = { id:'chapter', sections:[{materialIds:['m']}], exam:'试题', homework:'作品', homeworkXp:35 };
  const submitted = { text:'已交', time:'', awardedXp:10 };
  const reflection = { text:'我的心得' };
  assert.deepEqual(Array.from(model.chapterAssessments(old), row => row.xp), [10,35]);
  assert.ok(model.chapterCompleted(old, {reflection, exam:submitted, homework:submitted}, learned));
  const chapter = { ...old, assessments:[{id:'exam',prompt:'试题',xp:10},{id:'second',prompt:'作品',xp:25}] };
  const first = { exam:submitted, reflection };
  assert.equal(model.chapterCompleted(chapter, first, learned), false);
  assert.equal(model.academyOverallPercent(1, 100, [chapter], { chapter:first }), 66);
  assert.equal(model.academyOverallPercent(1, 100, [chapter], { chapter:first }, true), 66);
  const passed = { exam:submitted, assessments:{second:submitted} };
  assert.ok(model.chapterCompleted(chapter, passed, learned));
  assert.equal(model.chapterCompleted(chapter, passed, new Set()), false);
  assert.equal(model.chapterCompleted(chapter, passed, learned, true), true);
  assert.equal(model.academyOverallPercent(1, 100, [chapter], { chapter:passed }, true), 100);
  for(const status of ['submitted','returned','sync_pending'])
    assert.equal(model.chapterCompleted(chapter, {...passed, assessments:{second:{...submitted,status}}}, learned), false);
});

test('directory and reading actions follow all material kinds and open only the selected chapter homework', () => {
  const model = load('lib/academy-chapters.ts', {});
  const media = load('lib/academy-learning-media.ts', {});
  let index = 0, focus = '';
  const states = [];
  const hooks = { ...React, useEffect:() => {}, useCallback:fn => fn, useRef:value => ({current:value}),
    useState(initial) {
      const key = index++;
      if (!(key in states)) states[key] = typeof initial === 'function' ? initial() : initial;
      return [states[key], value => { states[key] = typeof value === 'function' ? value(states[key]) : value; }];
    } };
  const location = {href:'http://localhost/courses'};
  const CourseWork = () => null, IndependentWork = () => null;
  const { AcademyStudyPage } = load('app/project29/AcademyStudyPage.tsx', {
    react:hooks,'react/jsx-runtime':jsx,'@/lib/academy-learning-media':media,'@/lib/academy-chapters':model,
    '../../../public/review-native/academy-task-label.js':taskLabels,
    './AcademyStudyLayout':{AcademyStudyLayout:() => null, goToSection:id => { focus = id; }},
    './AcademyTrackedVideo':{AcademyTrackedVideo:() => null}, './LearnerBack':{LearnerBack:() => null},
    './CourseworkSubmission':{CourseworkSubmission:CourseWork}, './AcademyHomework':{AcademyHomework:IndependentWork},
    './AcademyAssignmentFeedback':{AcademyAssignmentFeedback:() => null},
    './ExternalLinkStudy':{ExternalLinkStudy:() => null},
  }, { window:{location, history:{pushState(_state,_title,url){location.href=url.href;}}}, requestAnimationFrame:fn => fn() });
  const materials = ['video','image','document','link'].map(kind => ({id:kind,kind,title:kind,url:'https://example.com/task'}));
  const ch = (id, materialIds, assessments=[]) => ({id,title:id,sections:[{id:'s',title:'资料',materialIds}],assessments});
  const assessments = [{id:'reviewed',prompt:'旧题',xp:1},{id:'edit',prompt:'本章新题',xp:1}];
  const course = { id,revision:1,progress:0,materials,completedVideoIds:[],openedMaterialIds:['video','image','document','link'],
    chapterHomeworkIds:['external'], chapters:[ch('mixed',materials.map(m=>m.id),assessments),ch('external',['image']),ch('none',['image'])],
    chapterProgress:{mixed:{assessments:{reviewed:{status:'submitted'}}}} };
  function render() { index=0; return AcademyStudyPage({course}); }
  function nodes(root, match) {
    if (Array.isArray(root)) return root.flatMap(child => nodes(child, match));
    if (!React.isValidElement(root)) return [];
    return [...(match(root) ? [root] : []), ...nodes(root.props.children,match)];
  }
  const byClass = (root,name) => nodes(root,n => n.props.className===name);
  const findChapter = (tree,name) => byClass(tree,'study-chapter').find(n => n.key===name);
  const callToWork = tree => byClass(tree,'study-work-action');
  let tree = render();
  tree.props.onTab('academy-course-materials');
  tree=render();
  for (const kind of ['video','image','document','link']) {
    course.completedVideoIds=kind==='video' ? [] : ['video'];
    course.openedMaterialIds=materials.filter(m => m.kind !== kind || kind === 'video').map(m => m.id);
    assert.equal(callToWork(findChapter(render(),'mixed')).length,0,'Unfinished '+kind+' blocks the shortcut');
  }
  course.openedMaterialIds=['image','document','link'];
  course.completedVideoIds=[];
  byClass(findChapter(render(),'mixed'),'study-material-row')[0].props.onClick();
  tree=render();
  assert.equal(callToWork(tree).length,0);
  assert.equal(byClass(tree,'study-material-next').length,1);
  course.completedVideoIds=['video'];
  callToWork(render())[0].props.onClick();
  tree=render();
  assert.equal(tree.props.tab,'academy-course-assignments');
  assert.equal(new URL(location.href).searchParams.get('studyChapter'),'mixed');
  assert.equal(focus,'academy-chapter-assessment-edit');
  assert.equal(nodes(tree,n => n.type===CourseWork && n.props.anchorId===focus).length,1);
  assert.equal(nodes(tree,n => n.type===IndependentWork).length,0);
  tree.props.onTab('academy-course-materials');
  tree=render();
  assert.equal(callToWork(findChapter(tree,'none')).length,0);
  callToWork(findChapter(tree,'external'))[0].props.onClick();
  tree=render();
  assert.equal(new URL(location.href).searchParams.get('studyChapter'),'external');
  assert.equal(nodes(tree,n => n.props.id===focus).length,1);
  assert.equal(nodes(tree,n=>n.type===IndependentWork)[0].props.chapterId,'external');
  assert.equal(nodes(tree,n=>n.type===CourseWork).length,0);
  tree.props.onTab('academy-course-assignments');
  assert.equal(nodes(render(),n=>n.type===IndependentWork)[0].props.chapterId,undefined);
});

test('academy homework reports both review stages and village keeps its reflection', () => {
  const model = load('lib/academy-chapters.ts', {});
  const media = load('lib/academy-learning-media.ts', {});
  const answer = load('lib/homework-answer.ts', {});
  const formDeps = {react:React,'react/jsx-runtime':jsx,'@/lib/homework-answer':answer};
  const composer = load('app/project29/HomeworkComposer.tsx',formDeps);
  const coursework = load('app/project29/CourseworkSubmission.tsx', {...formDeps,'@/lib/academy-chapters':model,'./HomeworkComposer':composer});
  const page = load('app/project29/AcademyStudyPage.tsx', {
    react:React,'react/jsx-runtime':jsx,'@/lib/academy-learning-media':media,'@/lib/academy-chapters':model,
    '../../../public/review-native/academy-task-label.js':taskLabels,
    './CourseworkSubmission':coursework,'./AcademyStudyLayout':{AcademyStudyLayout:({children}) => children},
    './AcademyAssignmentFeedback':{AcademyAssignmentFeedback:() => null},
  });
  const course = {id, revision:1, chapters:[{id:'ch',title:'视频练习',sections:[],
    assessments:[{id:'first',prompt:'提交报告',xp:5},{id:'second',prompt:'提交演示',xp:15}]}],
    progress:0, materials:[], chapterProgress:{ ch:{ reflection:null, assessments:{ first:{
      text:'报告正文', links:['https://docs.example.com/work'], files:[{id:'asset',size:42,name:'演示.custom',url:'/api/learner/course-files/asset'}],
      awardedXp:5,
    } } } } };
  const html = renderToStaticMarkup(React.createElement(page.AcademyStudyPage, {course}));
  assert.match(html, /提交演示/);
  assert.doesNotMatch(html, /章节心得|提交本章心得|写章节心得|输入作业内容或粘贴链接|关联套题/);
  assert.match(html, /href="https:\/\/docs\.example\.com\/work"/);
  assert.match(html, /download="演示.custom"/);
  assert.doesNotMatch(html, /<input[^>]*type="file"[^>]*>/);
  assert.doesNotMatch(html, /文档或作品链接|提交文字、链接或附件|首次提交奖励|作业审核和经验审核均通过后发放经验/);
  assert.equal((html.match(/<textarea\b/g)||[]).length, 0);
  for (const [status,label] of [['submitted','待作业审核'],['awaiting_xp','作业已通过'],['returned','待修改']]) {
    const revision = { ...course, chapterProgress:{ ch:{assessments:{second:{text:'我的提交',status,revision:2,feedback:'请再举一例。'}}}} };
    const actual = renderToStaticMarkup(React.createElement(page.AcademyStudyPage,{course:revision}));
    assert.ok(actual.includes(label));
    assert.match(actual,/请再举一例。/);
    assert.equal((actual.match(/<textarea\b/g)||[]).length, 0);
  }
  const submitted = {...course, chapterProgress:{ch:{assessments:{...course.chapterProgress.ch.assessments,
    second:{text:'演示已完成', awardedXp:15}}, reflection:{text:'把两种方法用于下次演示', status:'passed',
    score:86, feedback:'历史评语', awardedXp:6}}}};
  const saved = renderToStaticMarkup(React.createElement(page.AcademyStudyPage, {course:submitted,villageCourse:true}));
  assert.match(saved, /本章心得已提交/);
  assert.match(saved, /查看已提交的心得/);
  assert.match(saved, /把两种方法用于下次演示/);
  assert.match(saved, /已获得 6 经验/);
  assert.doesNotMatch(saved, /提交本章心得|评审|历史评语|86 分/);

  const formUrl = 'https://training.feishu.cn/share/base/form/shrcnExample';
  const requiredFormCourse = {
    id, revision: 1, required: true, summary: '', progress: 0, completed: false,
    materials: [{ id: 'form-1', kind: 'link', title: '入职表单', url: formUrl }],
    chapters: [{ id: 'ch', title: '必修表单', sections: [{ id: 's', title: '整章材料', materialIds: ['form-1'] }], assessments: [] }],
    openedMaterialIds: [], completedVideoIds: [], chapterProgress: { ch: { reflection: null } },
  };
  const externalStudy = load('app/project29/ExternalLinkStudy.tsx', {
    react: React, 'react/jsx-runtime': jsx,
    './BilibiliEpisodeList': load('app/project29/BilibiliEpisodeList.tsx', {'react/jsx-runtime': jsx}),
  });
  const linkMarkup = renderToStaticMarkup(React.createElement(externalStudy.ExternalLinkStudy, {
    target: { scope: 'village', courseId: id, revision: 1, materialId: 'form-1' },
    href: formUrl, label: '打开学习链接', savedSeconds: 0,
  }));
  assert.match(linkMarkup, new RegExp(`<a[^>]+href="${formUrl}"[^>]+target="_blank"`));
  const fullPage = load('app/project29/AcademyStudyPage.tsx', {
    react: React, 'react/jsx-runtime': jsx, '@/lib/academy-learning-media': media, '@/lib/academy-chapters': model,
    '../../../public/review-native/academy-task-label.js': taskLabels,
    './CourseworkSubmission': coursework, './ExternalLinkStudy': externalStudy,
    './AcademyAssignmentFeedback': { AcademyAssignmentFeedback: () => null },
    './LearnerBack': { LearnerBack: ({ children }) => React.createElement('button', { type: 'button' }, children) },
    './AcademyStudyLayout': { AcademyStudyLayout: ({ launchHref, actionLabel, sectionLinks, children }) =>
      React.createElement('div', { 'data-launch': launchHref, 'data-sections': sectionLinks.map(s => s.label).join(',') },
        launchHref ? React.createElement('a', { className: 'study-launch', href: launchHref, target: '_blank' }, actionLabel) : null,
        children) },
  });
  const requiredHtml = renderToStaticMarkup(React.createElement(fullPage.AcademyStudyPage, { course: requiredFormCourse, villageCourse: true }));
  assert.match(requiredHtml, new RegExp(`class="study-launch"[^>]+href="${formUrl}"[^>]+target="_blank"`));
  assert.match(requiredHtml, new RegExp(`<a[^>]+href="${formUrl}"[^>]+target="_blank"[^>]+class="study-material-row"`));
  assert.match(requiredHtml, /data-sections="课程目录"/);
  assert.doesNotMatch(requiredHtml, /章节心得|提交本章心得|写章节心得|本章学习心得|课后作业与心得/);

  const lockedWorkCourse = {
    ...course, materials: [{ id: 'm1', kind: 'link', title: '资料', url: formUrl }],
    chapters: [{ id: 'ch', title: '作业章节', sections: [{ id: 's', title: '材料', materialIds: ['m1'] }],
      assessments: [{ id: 'first', prompt: '提交答案', xp: 0, links: [formUrl], linkTitles: { [formUrl]: '必修课考试表单' } }] }],
    openedMaterialIds: [], completedVideoIds: [], chapterProgress: { ch: { assessments: {} } },
  };
  const villageWorkHtml = renderToStaticMarkup(React.createElement(fullPage.AcademyStudyPage, { course: lockedWorkCourse, villageCourse: true }));
  assert.equal((villageWorkHtml.match(/<textarea\b[^>]*>/g) || []).length, 0);
  assert.match(villageWorkHtml, /data-sections="课程目录,课后作业,作业反馈"/);
  assert.match(villageWorkHtml, /class="homework-material-btn"[^>]*><span class="homework-btn-label">必修课考试表单<\/span><\/a>/);
  const academyLockedHtml = renderToStaticMarkup(React.createElement(page.AcademyStudyPage, { course: lockedWorkCourse, villageCourse: false }));
  assert.equal((academyLockedHtml.match(/<textarea\b[^>]*>/g) || []).length, 0);

  const legacyQuizSet = '1111https://zx6w57w0j34.feishu.cn/share/base/form/shrcnrAB1lToaJdWJxnJMeSeQ2c';
  const legacyQuizCourse = {
    ...lockedWorkCourse,
    summary: '课程简介',
    chapters: [{ id: 'ch', title: '初步认识ai', sections: [{ id: 's', title: '材料', materialIds: ['m1'] }],
      assessments: [{ id: 'first', prompt: '阅读以下材料，阅读完之后，填写链接中的表单考试。', xp: 5, feishuQuizSet: legacyQuizSet,
        links: [formUrl], linkTitles: { [formUrl]: '初步认识AI表单考试' } }] }],
  };
  const legacyQuizHtml = renderToStaticMarkup(React.createElement(fullPage.AcademyStudyPage, { course: legacyQuizCourse }));
  assert.doesNotMatch(legacyQuizHtml, /关联套题|套题：|无需在此重复提交|输入作业内容或粘贴链接/);
  assert.match(legacyQuizHtml, /data-sections="课程目录,课后作业,作业反馈"/);
  assert.match(legacyQuizHtml, /class="homework-material-btn"[^>]*><span class="homework-btn-label">初步认识AI表单考试<\/span><\/a>/);
  assert.equal((legacyQuizHtml.match(/<textarea\b[^>]*>/g) || []).length, 0);

  const feedbackHooks = { ...React, useState: initial => React.useState(initial === null ? {
    rows: [
      { id: 'ch/first', title: '看链接填表v单', chapterTitle: '初步认识ai', quizSet: legacyQuizSet, history: [] },
      { id: 'ch/second', title: '看链接填表v单', chapterTitle: '初步认识ai', quizSet: legacyQuizSet,
        submission: { status: 'submitted', submittedAt: '2026-12-11T04:00:00Z', feishuResult: { result: '及格', score: 95 } }, history: [] },
    ],
    sync: { enabled: true },
  } : initial) };
  const feedbackMod = load('app/project29/AcademyAssignmentFeedback.tsx', {
    react: feedbackHooks, 'react/jsx-runtime': jsx, './academyAssignmentFeedback.css': {},
  });
  const feedbackHtml = renderToStaticMarkup(React.createElement(feedbackMod.AcademyAssignmentFeedback, { courseId: id }));
  assert.match(feedbackHtml, /<h2>作业反馈<\/h2>/);
  assert.match(feedbackHtml, /飞书作业结果[\s\S]*及格[\s\S]*分数[\s\S]*95/);
  assert.doesNotMatch(feedbackHtml, /看链接填表v单|初步认识ai|暂未收到你的表单结果|套题：|1111https/);
});

test('opening a homework link records activity only and keeps the request alive when leaving for Feishu', () => {
  const calls=[];
  const {recordAssignmentOpen}=load('lib/homework-answer.ts', {}, {
    fetch: async (url, init) => calls.push([url,init]),
  });
  const targets=[{id,revision:1,chapterId:'c',assessmentId:'a'}, {id,workId:'w',workRevision:3}];
  for (const target of targets) recordAssignmentOpen(target);
  assert.equal(calls.length,targets.length);
  for (const [i,[path,init]] of calls.entries()) {
    assert.equal(path,'/api/learner/academy');
    assert.equal(init.keepalive,true);
    assert.deepEqual(JSON.parse(init.body),{command:'openAssignment',...targets[i]});
  }
});

test('manual results affect tasks and chapters without fabricating or overwriting an answer', () => {
  const model = load('lib/academy-chapters.ts', {});
  const media = load('lib/academy-learning-media.ts', {});
  const submitted = {status:'passed', time:'2026-12-11T04:00:00Z', feishuResult:{result:'及格',score:90}};
  const state = {assessments:{exam:submitted}, assessmentOverrides:{a:'passed', exam:'returned'}};
  const chapter = {id:'ch', sections:[{materialIds:[]}], assessments:[{id:'a'},{id:'exam'}]};
  assert.equal(model.submittedWork(state,'a'),undefined);
  assert.equal(model.submittedWork(state,'exam'),submitted);
  assert.equal(model.chapterTaskNeedsSubmission(state,'a'),false);
  assert.equal(model.chapterTaskNeedsSubmission(state,'exam'),true);
  assert.equal(model.academyOverallPercent(0,0,[chapter],{ch:state}),50);
  assert.equal(model.chapterCompleted(chapter,state,new Set()),false);
  delete state.assessmentOverrides.exam;
  assert.equal(model.chapterCompleted(chapter,state,new Set()),true);
  assert.equal(submitted.feishuResult.score,90);
  const video={durationSeconds:30,watchedSeconds:18,completed:false};
  assert.equal(media.academyVideoProgressPercent({...video,manualStatus:'not_started'}),0);
  assert.equal(media.academyVideoProgressPercent({...video,manualStatus:'completed',completed:true}),100);
  assert.equal(media.academyVideoProgressPercent(video),60);
});

test('learner feedback shows the staff decision separately from the original grade or missing answer', () => {
  const model = load('lib/academy-chapters.ts', {});
  const rows=[
    {id:'a', title:'表单甲', manualStatus:'passed', history:[]},
    {id:'b', title:'试卷乙', quizSet:'表单乙', manualStatus:'todo', history:[],
      submission:{status:'passed',time:'2026-12-11T04:00:00Z',feishuResult:{result:'及格',score:90}}},
  ];
  const hooks={...React, useState:initial=>React.useState(initial===null?{rows,sync:{enabled:true}}:initial)};
  const feedback = load('app/project29/AcademyAssignmentFeedback.tsx', {
    react:hooks,'react/jsx-runtime':jsx,'@/lib/academy-chapters':model,
  });
  const html = renderToStaticMarkup(React.createElement(feedback.AcademyAssignmentFeedback,{courseId:id}));
  assert.match(html,/表单甲[\s\S]*管理员设置 · 已及格/);
  assert.match(html,/表单乙[\s\S]*管理员设置 · 待完成[\s\S]*原始提交记录[\s\S]*飞书作业结果[\s\S]*90/);
  assert.equal((html.match(/提交时间/g)||[]).length,1);
});

test('replacement video playback keeps its percentage while chapter time uses actual study seconds', () => {
  const {chapterStudiedSeconds, chapterDurationMet}=load('lib/academy-chapters.ts',{});
  const {academyWatchPreview, academyVideoProgressPercent}=load('lib/academy-learning-media.ts',{});
  const chapter={requiredSeconds:40,sections:[{materialIds:['video','link']}]};
  const saved={watchedSeconds:90,studySeconds:30,positionSeconds:90,durationSeconds:180,completed:false};
  assert.equal(academyVideoProgressPercent(saved),50);
  assert.equal(chapterStudiedSeconds(chapter,{video:saved},{link:5}),35);
  assert.equal(chapterDurationMet(chapter,{video:saved},{link:5}),false);
  const live=academyWatchPreview(saved,95,95);
  assert.equal(live.studySeconds,35);
  assert.equal(chapterDurationMet(chapter,{video:live},{link:5}),true);
  assert.equal(academyWatchPreview(live,95,10).studySeconds,35);
  assert.equal(academyWatchPreview(saved,90,90).studySeconds,30);
  assert.equal(chapterStudiedSeconds(chapter,{video:{watchedSeconds:20,studySeconds:0}}),0);
  assert.equal(chapterStudiedSeconds(chapter,{video:{watchedSeconds:20,studySeconds:60}}),60);
  assert.equal(chapterStudiedSeconds(chapter,{video:academyWatchPreview({watchedSeconds:20},25,25)}),25);
});

test('only a new Academy edition resets the open reader, not regular progress updates', () => {
  const course={id,enhanced:true,revision:1,updatedAt:'2026-12-10T10:00:00Z'};
  const {AcademyCourseEntry}=load('app/project29/AcademyCourseEntry.tsx',{
    react:{...React,useEffect:()=>{}},'react/jsx-runtime':jsx,
    './useAcademy':{useAcademy:()=>({courses:[course]})},
    './AcademyStudyPage':{AcademyStudyPage:()=>null},
  });
  const key=(villageCourse=false)=>AcademyCourseEntry({courseId:id,villageCourse}).props.children.key;
  const old=key(), village=key(true);
  course.progressUpdatedAt='2026-12-11T10:00:00Z';
  assert.equal(key(),old);
  course.updatedAt='2026-12-12T10:00:00Z';
  assert.notEqual(key(),old);
  assert.equal(key(true),village);
});

test('republishing preserves completion without marking new materials or homework as learned', () => {
  const deps = {
    react:React, 'react/jsx-runtime':jsx, '@/lib/academy-chapters':load('lib/academy-chapters.ts',{}),
    '@/lib/academy-learning-media':load('lib/academy-learning-media.ts',{}),
    '../../../public/review-native/academy-task-label.js':taskLabels,
    '../../../public/review-native/learning-duration.js':{estimatedTime},
    './LearnerBack':{LearnerBack:({children})=>children}, './ModuleShell':{ModuleIcon:()=>null},
    './AcademyCourseCover':{AcademyCourseCover:()=>null,academyArtworkIndex:()=>0},
    './ExternalLinkStudy':{studyDuration:seconds=>seconds+' 秒'},
    './useAcademy':{courseUpdateTime:()=>undefined},
    './CourseworkSubmission':{CourseworkSubmission:({submission})=>submission?.feishuResult?.score ?? null},
  };
  const {AcademyStudyPage}=load('app/project29/AcademyStudyPage.tsx',{
    ...deps,'./AcademyStudyLayout':load('app/project29/AcademyStudyLayout.tsx',deps),
  });
  const course = {
    id, revision:2, enhanced:true, title:'新版课程', author:{name:'导师'}, tags:[], completed:true,
    completionStatus:'approved', requirementsPreserved:true, progress:100, seriesRewardSettled:true,
    materials:['old','new'].map(key=>({id:key,title:key,kind:'link',url:'https://example.org/'+key})),
    openedMaterialIds:['old'], completedVideoIds:[],
    chapters:[{id:'ch',title:'第一章',sections:[{id:'s',materialIds:['old','new']}],
      assessments:[{id:'previous',prompt:'旧题'},{id:'added',prompt:'新增作业'}]}],
    chapterProgress:{ch:{assessments:{previous:{status:'passed',feishuResult:{score:92}}}}},
  };
  const render=(overrides={},villageCourse=false)=>renderToStaticMarkup(React.createElement(AcademyStudyPage,{
    course:{...course,...overrides},villageCourse,
  }));
  const approved=render();
  assert.match(approved,/data-complete="true">已完成/);
  assert.match(approved,/aria-label="课程整体学习进度" max="100" value="100"/);
  assert.match(approved,/新增内容可选学，不影响完课状态/);
  assert.match(approved,/已学完 1 \/ 2 份材料/);
  assert.match(approved,/回顾课程/);
  assert.match(approved,/data-read="false">选学/);
  assert.doesNotMatch(approved,/待学习|继续学习|去完成本章作业/);
  const onlyWork=render({completed:false,openedMaterialIds:['old','new']});
  assert.match(onlyWork,/查看本章作业/);
  assert.doesNotMatch(onlyWork,/去完成本章作业|完成课后作业/);
  const active=render({completed:false,completionStatus:null,requirementsPreserved:false,progress:83});
  assert.match(active,/aria-label="课程整体学习进度" max="100" value="83"/);
  assert.match(active,/继续学习/);
  assert.match(active,/待学习/);
  assert.match(active,/进度 50%/);
  const pending=render({completed:false,completionStatus:'pending',requirementsPreserved:false,progress:99});
  assert.match(pending,/待课程完成审核/);
  assert.match(pending,/aria-label="课程整体学习进度" max="100" value="99"/);
  assert.doesNotMatch(pending,/选学/);
  const village=render({},true);
  assert.doesNotMatch(village,/选学|回顾课程/);
  assert.match(village,/待学习/);
});

test('the academy catalog renders mixed courses in date order when a new course has no learning timestamp', () => {
  const common = {type:'link', tags:[], author:{name:'导师'}, minutes:15, progress:0, seconds:0};
  const courses = [
    {...common, id:'fresh', title:'新课程', enhanced:true, updatedAt:null, createdAt:'2026-11-07T02:00:00Z'},
    {...common, id:'unknown', title:'无日期', updatedAt:'invalid'},
    {...common, id:'older', title:'旧课程', updatedAt:'2026-11-05T10:00:00+08:00'},
    {...common, id:'edited', title:'刚更新', updatedAt:'2026-11-08T02:00:00Z', createdAt:'2026-11-01T02:00:00Z'},
  ];
  const useAcademyModule = load('app/project29/useAcademy.ts', {react:React});
  const {AcademyLearning} = load('app/project29/AcademyLearning.tsx', {
    '@/lib/academy-chapters':load('lib/academy-chapters.ts',{}),
    react:React, 'react/jsx-runtime':jsx, './ModuleShell':{ ModuleIcon:() => null },
    './AcademyCatalogCard':{ AcademyCatalogSection:({courses: items}) => items.map(item => item.title).join('，') },
    './useAcademy':{...useAcademyModule, useAcademy:() => ({courses, shares:[], tags:[]})},
  });
  const html = renderToStaticMarkup(React.createElement(AcademyLearning, {active:true, savedOnly:false, query:''}));
  assert.match(html, /刚更新，新课程，旧课程，无日期/);
  assert.doesNotMatch(html, /学习码|当前学员|学院累计经验|我的成长账户/);
});
function learnerRoute() {
  const calls = [];
  const route = load('app/api/learner/academy/route.ts', { 'next/server': next, '@/lib/server/api': { ApiRequestError, apiRequest: async (...args) => { calls.push(args); return { ok: true }; } } });
  const post = (body, headers = {}) => route.POST(new Request('http://localhost:3000/api/learner/academy', { method: 'POST', headers: { 'Origin': 'http://localhost:3000', 'Host': 'localhost:3000', 'Content-Type': 'application/json', ...headers }, body: typeof body === 'string' ? body : JSON.stringify(body) }));
  return { route, calls, post };
}

test('learner snapshot and favorites use only learner-scoped academy endpoints', async () => {
  const h = learnerRoute();
  assert.equal((await h.route.GET()).status, 200);
  assert.equal((await h.post({ command: 'favorite', id, saved: true })).status, 200);
  assert.equal(h.calls[0][0], '/api/v1/me/academy');
  assert.equal(h.calls[1][0], `/api/v1/me/academy/courses/${id}/favorite`);
  assert.ok(h.calls.every(call => call[1] === 'LEARNER'));
  assert.deepEqual(JSON.parse(h.calls[1][2].body), { saved: true });
});

test('cross-origin, malformed, oversized and invalid ID requests never reach backend', async () => {
  const h = learnerRoute();
  assert.equal((await h.post({command:'identify',code:'AC-OLD'})).status,400);
  assert.equal((await h.post({ command: 'favorite', id, saved: true }, { Origin: 'https://unrelated.example' })).status, 403);
  assert.equal((await h.post({ command: 'favorite', id, saved: true }, { 'Sec-Fetch-Site': 'cross-site' })).status, 403);
  assert.equal((await h.post('{')).status, 400);
  assert.equal((await h.post('x'.repeat(20001))).status, 413);
  assert.equal((await h.post({ command: 'favorite', id: '../../staff', saved: true })).status, 400);
  assert.equal((await h.post({ command: 'progress', id, seconds: -5, duration: 1 })).status, 400);
  assert.equal(h.calls.length, 0);
});

test('share resubmission preserves expected revision and does not allow arbitrary backend fields', async () => {
  const h = learnerRoute();
  const payload = { command: 'resubmit', id, revision: 4, title: '学习实践', summary: '可复用的方法', url: 'https://example.com/lesson', minutes: 15, tags: ['AI 入门'], authorId: 'another-user', status: 'approved' };
  assert.equal((await h.post(payload)).status, 200);
  const [path, role, init] = h.calls[0];
  assert.equal(path, `/api/v1/me/academy/shares/${id}`);
  assert.equal(role, 'LEARNER'); assert.equal(init.method, 'PATCH');
  const body = JSON.parse(init.body);
  assert.equal(body.expected_revision, 4);
  assert.equal(body.authorId, undefined); assert.equal(body.status, undefined);
});

test('share creation retries retain the same draft ID and video checkpoints carry course revision', async () => {
  const h = learnerRoute();
  const body = { command: 'share', id, title: '学习实践', summary: '可复用的方法', url: 'https://example.com/', minutes: 15, tags: [] };
  await h.post(body); await h.post(body);
  assert.equal(JSON.parse(h.calls[0][2].body).id, id);
  assert.equal(JSON.parse(h.calls[1][2].body).id, id);
  await h.post({ command: 'progress', id, seconds: 30, duration: 120, revision: 8 });
  assert.equal(JSON.parse(h.calls[2][2].body).expected_revision, 8);
});

function mediaHarness(values = {}, env = {}, upstream) {
  const calls = [];
  const media = load('lib/server/academy-media.ts', {
    'server-only': {}, 'next/server': next,
    'next/headers': { cookies: async () => ({ get: name => values[name] ? { value: values[name] } : undefined }) },
    '@/lib/auth/cookies': { SESSION_COOKIE: 'learner-session', STAFF_SESSION_COOKIE: 'staff-session' },
  }, { process: { env }, fetch: async (url, init) => { calls.push({ url: String(url), init }); return upstream ? upstream(init) : new Response(init.method === 'HEAD' ? null : new Uint8Array([1, 2]), { status: 206, headers: { 'Content-Type': 'video/mp4', 'Content-Range': 'bytes 0-1/10', 'Accept-Ranges': 'bytes', 'Content-Length': '2' } }); } });
  return { ...media, calls };
}

test('video streams range response with learner cookie only and ignores backend URLs supplied by clients', async () => {
  const h = mediaHarness({ 'learner-session': 'learner-token', 'staff-session': 'staff-token' });
  const response = await h.proxyAcademyVideo(new Request('http://localhost:3000/api/learner/academy', { headers: { Range: 'bytes=0-1' } }), id, 'LEARNER');
  assert.equal(response.status, 206);
  assert.equal(response.headers.get('Content-Range'), 'bytes 0-1/10');
  assert.equal(response.headers.get('Cache-Control'), 'private, no-store');
  assert.deepEqual([...new Uint8Array(await response.arrayBuffer())], [1, 2]);
  const call = h.calls[0];
  assert.equal(call.url, `http://localhost:8000/api/v1/me/academy/courses/${id}/video`);
  assert.equal(call.init.headers.get('Cookie'), 'learner-session=learner-token');
  assert.equal(call.init.headers.get('X-Journey-Session-Scope'), 'learner');
  assert.equal(call.init.headers.get('Range'), 'bytes=0-1');
});

test('staff media uses staff session and HEAD, never the learner cookie', async () => {
  const h = mediaHarness({ 'learner-session': 'learner-token', 'staff-session': 'staff-token' });
  const response = await h.proxyAcademyVideo(new Request('http://localhost:3000/api/review-native/academy', { method: 'HEAD' }), id, 'REVIEWER');
  assert.equal(await response.text(), '');
  assert.equal(h.calls[0].init.headers.get('Cookie'), 'staff-session=staff-token');
  assert.equal(h.calls[0].init.headers.get('X-Journey-Session-Scope'), 'staff');
  assert.equal(h.calls[0].init.method, 'HEAD');
  assert.ok(h.calls[0].url.includes('/api/v1/ops/academy/'));
});

test('video version validators survive the proxy and stale If-Range returns the complete new resource', async () => {
  const etag = '"new-video-sha256"';
  const h = mediaHarness({ 'learner-session': 'learner-token' }, {}, init => {
    const matches = init.headers.get('If-Range') === etag;
    return new Response(matches ? new Uint8Array([3, 4]) : new Uint8Array([1, 2, 3, 4]), {
      status: matches ? 206 : 200,
      headers: { 'Content-Type': 'video/mp4', 'Content-Length': matches ? '2' : '4', ETag: etag, ...(matches ? { 'Content-Range': 'bytes 2-3/4' } : {}) },
    });
  });
  const stale = await h.proxyAcademyVideo(new Request('http://localhost:3000/', { headers: { Range: 'bytes=2-3', 'If-Range': '"old-video-sha256"' } }), id, 'LEARNER');
  assert.equal(h.calls[0].init.headers.get('If-Range'), '"old-video-sha256"');
  assert.equal(stale.status, 200);
  assert.equal(stale.headers.get('ETag'), etag);
  assert.equal(stale.headers.get('Content-Range'), null);
  assert.equal(stale.headers.get('Content-Length'), '4');
  assert.equal(stale.headers.get('Cache-Control'), 'private, no-store');
  assert.deepEqual([...new Uint8Array(await stale.arrayBuffer())], [1, 2, 3, 4]);
  const matching = await h.proxyAcademyVideo(new Request('http://localhost:3000/', { headers: { Range: 'bytes=2-3', 'If-Range': etag } }), id, 'LEARNER');
  assert.equal(matching.status, 206);
  assert.equal(matching.headers.get('ETag'), etag);
  assert.equal(matching.headers.get('Content-Range'), 'bytes 2-3/4');
});

test('invalid or oversized If-Range never reaches the video backend', async () => {
  const h = mediaHarness({ 'learner-session': 'learner-token' });
  for (const value of ['unquoted-value', '"' + 'x'.repeat(256) + '"']) {
    const response = await h.proxyAcademyVideo(new Request('http://localhost:3000/', { headers: { 'If-Range': value } }), id, 'LEARNER');
    assert.equal(response.status, 400);
  }
  assert.equal(h.calls.length, 0);
});

test('unauthenticated media and invalid multi-range requests are rejected before fetch', async () => {
  const h = mediaHarness();
  assert.equal((await h.proxyAcademyVideo(new Request('http://localhost:3000/'), id, 'LEARNER')).status, 401);
  assert.equal((await h.proxyAcademyVideo(new Request('http://localhost:3000/', { headers: { Range: 'bytes=0-1,5-6' } }), id, 'LEARNER')).status, 416);
  assert.equal((await h.proxyAcademyVideo(new Request('http://localhost:3000/'), '../secrets', 'LEARNER')).status, 400);
  assert.equal(h.calls.length, 0);
});

test('fixture media access remains limited to local and test environments', async () => {
  const prod = mediaHarness({}, { ALLOW_FIXTURE_IDENTITY: 'true', APP_ENV: 'production' });
  assert.equal((await prod.proxyAcademyVideo(new Request('http://localhost:3000/'), id, 'LEARNER')).status, 401);
  const local = mediaHarness({}, { ALLOW_FIXTURE_IDENTITY: 'true', APP_ENV: 'local' });
  assert.equal((await local.proxyAcademyVideo(new Request('http://localhost:3000/'), id, 'LEARNER')).status, 206);
  assert.equal(local.calls[0].init.headers.get('X-Fixture-Role'), 'LEARNER');
});

test('course homework opens each teacher prompt directly and hides an empty independent list', () => {
  const base = {id:'a', title:'本周练习', text:'读完案例后提出建议', courseId:'c', courseTitle:'试讲',
    links:[], files:[], submission:null, xp:8};
  const workModel = load('lib/academy-chapters.ts', {});
  const answers = load('lib/homework-answer.ts', {});
  const composer = load('app/project29/HomeworkComposer.tsx', {
    react:React, 'react/jsx-runtime':jsx, '@/lib/homework-answer':answers,
  });
  function screen(works,chapterId) {
    const hooks = {...React, useState: initial => React.useState(initial === null ? works : initial)};
    const {AcademyHomework} = load('app/project29/AcademyHomework.tsx', {
      react:hooks, 'react/jsx-runtime':jsx, '@/lib/academy-chapters':workModel,
      '@/lib/homework-answer':answers, './HomeworkComposer':composer,
    });
    return renderToStaticMarkup(React.createElement(AcademyHomework, {courseId:'c',chapterId}));
  }
  assert.equal(screen([{...base, courseId:'other'}]), '');
  assert.match(screen([{...base, manualStatus:'passed'}]), /管理员设置 · 已及格/);
  assert.match(screen([{...base, manualStatus:'returned',
    submission:{status:'passed',revision:1,links:[],files:[],text:'已答'}}]), /管理员设置 · 未及格[\s\S]*已答/);
  const works = [base,{...base,id:'finished',text:'已完成的本章题',chapterId:'ch',
    submission:{status:'passed',revision:1,links:[],files:[],text:'已答'}},
    {...base,id:'to-do',text:'待提交的本章题',chapterId:'ch'},
    {...base,id:'elsewhere',text:'其他章',chapterId:'other'}];
  const focused = screen(works,'ch');
  assert.doesNotMatch(focused,/读完案例后提出建议|其他章/);
  assert.ok(focused.indexOf('待提交的本章题') >= 0 && focused.indexOf('已完成的本章题') > focused.indexOf('待提交的本章题'));
  assert.match(screen(works),/读完案例后提出建议/);
  const open = screen([base, {...base,id:'b',text:'',title:'看图回答',files:[{id:'image',name:'材料.png', size:20}]}]);
  assert.match(open, /读完案例后提出建议/);
  assert.match(open, /看图回答/);
  assert.match(open, /download="材料.png"/);
  assert.equal((open.match(/<textarea/g)||[]).length, 0);
  assert.doesNotMatch(open, /<header|查看作业|刷新作业|文字答案|文档或作品链接/);
  const completed = screen([{...base,submission:{revision:3,status:'passed',awardedXp:5,text:'已答',links:[],files:[]}}]);
  assert.match(completed, /已获得 5 经验/);
  assert.doesNotMatch(completed, /<textarea/);
  const legacyIndependent = screen([{...base, links:['https://example.com/form'], linkTitles:{'https://example.com/form':'独立考试表单'},
    feishuQuizSet:'1111https://zx6w57w0j34.feishu.cn/share/base/form/shrcnrAB1lToaJdWJxnJMeSeQ2c'}]);
  assert.doesNotMatch(legacyIndependent, /关联套题|无需在此重复提交|<textarea/);
  assert.match(legacyIndependent, /class="homework-material-btn"[^>]*><span class="homework-btn-label">独立考试表单<\/span><\/a>/);
});

test('external course links open in native Feishu window inside Feishu client and keep reader title clickable', () => {
  const wiki = 'https://zx6w57w0j34.feishu.cn/wiki/ZFk9wsKENiLPjYkwJmTc4P7Jnee?from=from_copylink';
  const assigned = [];
  const feishuMedia = load('lib/academy-learning-media.ts', {}, {
    window: {
      navigator: { userAgent: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Feishu/7.28.0' },
      location: { origin: 'https://journey.muchenai.com', assign(url) { assigned.push(url); } },
    },
  });
  assert.equal(feishuMedia.academyMediaSource('zx6w57w0j34.feishu.cn/wiki/ZFk9wsKENiLPjYkwJmTc4P7Jnee?from=from_copylink'), wiki);
  let openedCount = 0;
  let prevented = false;
  feishuMedia.handleExternalAnchorClick({ button: 0, preventDefault() { prevented = true; } }, wiki, () => { openedCount++; });
  assert.equal(openedCount, 1);
  assert.equal(prevented, true);
  assert.deepEqual(assigned, [`https://applink.feishu.cn/client/web_url/open?mode=window&url=${encodeURIComponent(wiki)}`]);

  const browserMedia = load('lib/academy-learning-media.ts', {}, {
    window: {
      navigator: { userAgent: 'Mozilla/5.0 Chrome/131.0.0.0' },
      location: { origin: 'https://journey.muchenai.com', assign() { throw Error('Must not override standard browser tab'); } },
    },
  });
  let browserPrevented = false;
  browserMedia.handleExternalAnchorClick({ button: 0, preventDefault() { browserPrevented = true; } }, wiki);
  assert.equal(browserPrevented, false);
});
