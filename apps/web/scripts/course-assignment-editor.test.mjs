import assert from 'node:assert/strict';
import test from 'node:test';
import { bindStructure, captureStructure, prepareChapters, structureFields } from '../public/review-native/academy-chapters.js';
import { courseIssues, courseSaveError } from '../public/review-native/academy-course-validation.js';
import { bindAssignmentMaterials, isAcademyFormLink } from '../public/review-native/assignment-materials.js';
import { changeMaterialUrl, createEditor } from '../public/review-native/academy-workspace-editor.js';

function chapterEditor(scope) {
  const video = {id:'video-1', title:'工作交接', kind:'video', durationSeconds:60};
  const course = {title:'课程',summary:'',minutes:10,rewardXp:10,materials:[video]};
  prepareChapters(course);
  const chapter = course.chapters[0], editor = {course,scope,linkDrafts:new Map()};
  let handle;
  const form = {
    querySelector: () => ({addEventListener: (_name, callback) => {handle = callback;}}),
    ownerDocument: {querySelector: () => null},
  };
  bindStructure(editor, form, () => {});
  const click = (action, task) => {
    const button = {dataset:{seriesAction:action}, closest:selector=>
      selector === '[data-series-chapter]' ? {dataset:{seriesChapter:chapter.id}} :
      selector === '[data-assessment]' ? {dataset:{assessment:task.id}} : null};
    handle({target:{closest:()=>button}});
  };
  return {chapter, editor, click, video};
}

test('Academy changes a link in place while preserving chapter, learning task and assignment IDs', async t => {
  const location = globalThis.location;
  globalThis.location = {origin:'https://school.test'};
  t.after(()=>{if (location===undefined) delete globalThis.location; else globalThis.location=location;});
  const course = {
    id:'existing',title:'旧课程',materials:[
      {id:'external',title:'文档',kind:'document',url:'https://docs.test/old'},
      {id:'file',title:'附件',kind:'document',assetId:'uploaded',url:'/api/assets/file'},
    ],
    chapters:[{id:'chapter',title:'第一章',sections:[{id:'section',title:'小节',materialIds:['external','file']}],
      assessments:[{id:'exercise',prompt:'原题目'}]}],
  };
  const editor=createEditor(course);
  const html=structureFields(editor);
  assert.match(html,/data-aw-edit-url="external"[^>]*>修改地址/);
  assert.doesNotMatch(html,/data-aw-edit-url="file"/);
  assert.doesNotMatch(structureFields(createEditor(course,'village')),/data-aw-edit-url/);
  const [link,file]=editor.course.materials;
  await changeMaterialUrl(link,'/updated');
  assert.equal(link.url,'https://school.test/updated');
  assert.deepEqual(editor.course.chapters,course.chapters);
  assert.deepEqual(link,{...course.materials[0],url:'https://school.test/updated'});
  await assert.rejects(changeMaterialUrl(file,'https://docs.test/other'),/上传的文件/);
  await assert.rejects(changeMaterialUrl(link,'https://user:password@docs.test/other'),/账号密码/);
  await assert.rejects(changeMaterialUrl(link,'javascript:void(0)'),/http/);
  await assert.rejects(changeMaterialUrl({...link,kind:'link'},'https://docs.test/video.mp4?x=1'),/视频直链/);
  assert.equal(link.url,'https://school.test/updated');
});

test('changing a video URL refreshes duration and does not partially update on failed metadata', async t => {
  const original={document:globalThis.document,location:globalThis.location};
  t.after(()=>{for (const [key,value] of Object.entries(original)) {
    if (value===undefined) delete globalThis[key]; else globalThis[key]=value;
  }});
  globalThis.location={origin:'https://school.test'};
  globalThis.document={createElement:tag=>{
    assert.equal(tag,'video');
    return {removeAttribute(){},load(){},set src(value){
      this.duration=value.endsWith('/valid') ? 95 : NaN;
      this.onloadedmetadata();
    }};
  }};
  const video={id:'media',kind:'video',url:'https://school.test/old',durationSeconds:60};
  await assert.rejects(changeMaterialUrl(video,'/broken'),/无法读取视频时长/);
  assert.equal(video.url,'https://school.test/old');
  assert.equal(video.durationSeconds,60);
  await changeMaterialUrl(video,'/valid');
  assert.deepEqual(video,{id:'media',kind:'video',url:'https://school.test/valid',durationSeconds:95});
});

test('academy chapter tasks keep the requirements and file/link tools with no video, XP or reviewer inputs', () => {
  const {chapter, editor, click} = chapterEditor('academy');
  const retained = {xp:12,materialId:'video-1',reviewerId:'prior-reviewer',reviewerName:'原审核人',
    links:['https://example.test/brief'],files:[{id:'file',name:'资料.pdf'}]};
  chapter.assessments.push({id:'prior',prompt:'旧题',...structuredClone(retained)});
  click('video-assessments');
  assert.equal(chapter.assessments.length,1);
  click('add-assessment');
  const [historical, added] = chapter.assessments;
  assert.deepEqual(Object.keys(added).sort(),['id','prompt']);
  const html=structureFields(editor);
  assert.match(html,/课后作业与考试（2 项）/);
  assert.match(html,/data-brief-tools/);
  assert.doesNotMatch(html,/data-assessment-video|data-assessment-xp|data-assessment-quiz|关联飞书套题|name="reviewerId"|video-assessments|作业审核人|按视频补齐/);
  captureStructure(editor,{
    elements:{chapterTitle:{value:'第一章'}},
    querySelectorAll:()=>chapter.assessments.map((task,i)=>({
      dataset:{assessment:task.id},
      querySelector:selector=>{assert.equal(selector,'[data-assessment-prompt]');return {value:'练习 '+(i+1)};},
    })),
  });
  assert.deepEqual(historical,{id:'prior',prompt:'练习 1',...retained});
  assert.equal(added.prompt,'练习 2');
  assert.equal(added.feishuQuizSet,undefined);
  assert.deepEqual(courseIssues(editor,true),[]);
  added.prompt='';
  assert.match(courseIssues(editor,true)[0].selector,/data-assessment-prompt/);
  added.links=['https://example.test/assignment'];
  assert.deepEqual(courseIssues(editor,true),[]);
  click('remove-assessment',added);
  assert.deepEqual(chapter.assessments,[historical]);
});

test('village mandatory course chapter tasks use the same file/link homework format as academy', () => {
  const {chapter, editor, click} = chapterEditor('village');
  click('video-assessments');
  assert.equal(chapter.assessments.length,0);
  click('add-assessment');
  const [added] = chapter.assessments;
  assert.deepEqual(Object.keys(added).sort(),['id','prompt']);
  const html=structureFields(editor);
  assert.match(html,/课后作业与考试（1 项）/);
  assert.match(html,/data-brief-tools/);
  assert.doesNotMatch(html,/data-assessment-video|data-assessment-xp|video-assessments|首次提交奖励经验|关联视频|按视频补齐作业|name="reviewerId"/);
  captureStructure(editor,{elements:{chapterTitle:{value:'第一章'}},querySelectorAll:()=>chapter.assessments.map((task,i)=>({
    dataset:{assessment:task.id},querySelector:selector=>{assert.equal(selector,'[data-assessment-prompt]');return {value:'练习 '+(i+1)};},
  }))});
  assert.equal(added.prompt,'练习 1');
  assert.deepEqual(courseIssues(editor,true),[]);
  added.prompt='';
  assert.match(courseIssues(editor,true)[0].selector,/data-assessment-prompt/);
  added.links=['https://example.test/village-form'];
  assert.deepEqual(courseIssues(editor,true),[]);
  added.linkKinds={[added.links[0]]:'form'};
  added.links.push('https://tenant.feishu.cn/share/base/form/shrcn123');
  assert.deepEqual(courseIssues(editor,true),[]);
  assert.doesNotMatch(html,/data-brief-required|飞书成绩表/);
});

test('recognize shared Feishu and Lark forms even with legacy document kinds, without matching lookalikes', () => {
  for (const url of [
    'https://tenant.feishu.cn/share/base/form/shrcn123?from=copy#link',
    'https://feishu.cn/share/base/form/shrcn123/',
    'http://TEAM.LARKSUITE.COM/share/base/form/abc/',
    'https://larksuite.com./share/base/form/abc',
  ]) assert.equal(isAcademyFormLink(url,'document'),true,url);
  for (const url of [
    'https://fakefeishu.cn/share/base/form/abc',
    'https://feishu.cn.example.com/share/base/form/abc',
    'https://feishu.cn/share/base/form/',
    'https://feishu.cn/share/base/form/abc/other',
    'https://tenant.feishu.cn/docx/abc?url=/share/base/form/abc',
    'https://example.com/forms/abc',
  ]) assert.equal(isAcademyFormLink(url,'link'),false,url);
  assert.equal(isAcademyFormLink('https://example.com/test','form'),true);
});

test('academy publication checks form titles across chapters and locates conflicts in the right chapter', () => {
  const {chapter,editor} = chapterEditor('academy');
  const form = 'https://tenant.feishu.cn/share/base/form/shrcnA';
  const other = 'https://tenant.larksuite.com/share/base/form/shrB';
  const document = 'https://tenant.feishu.cn/docx/abc';
  const first = {id:'first',prompt:'第一章要求',links:[form],linkTitles:{[form]:' 数据 A '},linkKinds:{[form]:'document'}};
  const second = {id:'next',prompt:'题目不能代替材料名称',links:[document,other],linkTitles:{[other]:'   '},feishuQuizSet:'旧套题'};
  chapter.assessments.push(first);
  editor.course.chapters.push({...chapter,id:'chapter-2',title:'第二章',assessments:[second]});
  assert.match(structureFields(editor),/材料名称必填，必须与飞书成绩表中的「套题」完全一致/);
  assert.deepEqual(courseIssues(editor,false),[]);
  const location = {chapter:'chapter-2',selector:'[data-assessment="next"] [data-brief-item-title="1"]'};
  const [issue] = courseIssues(editor,true);
  assert.equal(issue.chapter,location.chapter);
  assert.equal(issue.selector,location.selector);
  assert.match(issue.message,/请填写飞书表单的材料名称/);
  second.linkTitles[other]='数据 A';
  assert.deepEqual(courseIssues(editor,false),[]);
  assert.match(courseIssues(editor,true)[0].message,/材料名称「数据 A」重复/);
  for (const title of ['数据 a','数据A','数据  A','数据 Ａ','数据 A！']) {
    second.linkTitles[other]=title;
    assert.deepEqual(courseIssues(editor,true),[]);
  }
  assert.deepEqual(courseSaveError(editor,'材料名称「数据 A！」已被其他作业使用，请使用不同的名称。','publish'),location);
  assert.equal(courseSaveError(editor,'请检查课程标签。','publish').selector,'[name=tags], [data-aw-tags], .ac-tag-options');
});

test('the required marker follows the URL and link kind, including editable names on previously added links', () => {
  const fields = new Map();
  function get(selector) {
    if (!fields.has(selector)) fields.set(selector,{value:'',setAttribute(key,value){this[key]=value;},addEventListener(){}});
    return fields.get(selector);
  }
  const form = 'https://team.feishu.cn/share/base/form/shrcnA';
  const links=[], linkTitles={};
  bindAssignmentMaterials({querySelector:get,querySelectorAll:()=>[]},{links,linkTitles,files:[],draft:{}});
  const title=get('[data-brief-title]'), url=get('[data-brief-url]'), kind=get('[data-brief-kind]');
  const required=get('[data-brief-required]'), items=get('[data-brief-items]');
  assert.equal(required.hidden,true);
  url.value=form; url.oninput();
  assert.equal(required.hidden,false);
  assert.equal(title['aria-required'],'true');
  title.value='  <统考>  ';
  get('[data-brief-add]').onclick();
  assert.equal(linkTitles[form],'<统考>');
  assert.match(items.innerHTML,/data-brief-item-title="0"[^>]*aria-required="true"[^>]*value="&lt;统考&gt;"/);
  assert.equal(required.hidden,true);
  kind.value='form'; kind.onchange();
  assert.equal(required.hidden,false);
  kind.value='document'; kind.onchange();
  assert.equal(required.hidden,true);
  items.oninput({target:{closest:()=>({dataset:{briefItemTitle:'0'},value:'   '})}});
  assert.equal(linkTitles[form],undefined);
});
