import assert from 'node:assert/strict';
import test from 'node:test';
import { bindStructure, captureStructure, prepareChapters, structureFields } from '../public/review-native/academy-chapters.js';
import { courseIssues } from '../public/review-native/academy-course-validation.js';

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
});
