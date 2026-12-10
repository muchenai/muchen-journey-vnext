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
  assert.equal(model.academyOverallPercent(1, 100, [chapter], { chapter:first }, true), 75);
  const passed = { exam:submitted, assessments:{second:submitted} };
  assert.ok(model.chapterCompleted(chapter, passed, learned));
  assert.equal(model.chapterCompleted(chapter, passed, new Set()), false);
  assert.equal(model.chapterCompleted(chapter, passed, learned, true), false);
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
    './CourseworkSubmission':coursework,'./AcademyStudyLayout':{AcademyStudyLayout:({children}) => children},
  });
  const course = {id, revision:1, chapters:[{id:'ch',title:'视频练习',sections:[],
    assessments:[{id:'first',prompt:'提交报告',xp:5},{id:'second',prompt:'提交演示',xp:15}]}],
    progress:0, materials:[], chapterProgress:{ ch:{ reflection:null, assessments:{ first:{
      text:'报告正文', links:['https://docs.example.com/work'], files:[{id:'asset',size:42,name:'演示.custom',url:'/api/learner/course-files/asset'}],
      awardedXp:5,
    } } } } };
  const html = renderToStaticMarkup(React.createElement(page.AcademyStudyPage, {course}));
  assert.match(html, /提交演示/);
  assert.doesNotMatch(html, /章节心得|提交本章心得|写章节心得/);
  assert.match(html, /href="https:\/\/docs\.example\.com\/work"/);
  assert.match(html, /download="演示.custom"/);
  assert.match(html, /<input[^>]*type="file"[^>]*>/);
  assert.doesNotMatch(html, /<input type="file"[^>]*accept=/);
  assert.doesNotMatch(html, /文档或作品链接|提交文字、链接或附件|首次提交奖励|作业审核和经验审核均通过后发放经验/);
  assert.equal((html.match(/<textarea\b/g)||[]).length, 1);
  for (const [status,label] of [['submitted','待作业审核'],['awaiting_xp','作业已通过'],['returned','待修改']]) {
    const revision = { ...course, chapterProgress:{ ch:{assessments:{second:{text:'我的提交',status,revision:2,feedback:'请再举一例。'}}}} };
    const actual = renderToStaticMarkup(React.createElement(page.AcademyStudyPage,{course:revision}));
    assert.ok(actual.includes(label));
    assert.match(actual,/请再举一例。/);
    assert.equal((actual.match(/<textarea\b/g)||[]).length,status==='returned'?2:1);
    if (status==='returned') assert.match(actual,/<textarea[^>]*>我的提交<\/textarea>/);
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
  assert.equal((open.match(/<textarea/g)||[]).length, 2);
  assert.doesNotMatch(open, /<header|查看作业|刷新作业|文字答案|文档或作品链接/);
  const completed = screen([{...base,submission:{revision:3,status:'passed',awardedXp:5,text:'已答',links:[],files:[]}}]);
  assert.match(completed, /已获得 5 经验/);
  assert.doesNotMatch(completed, /<textarea/);
});
