import { chapterAssignments, currentChapter, currentSection } from './academy-chapters.js?v=20261216-course-progress';
import { formTitleIssues, formTitleServerIssue } from './assignment-materials.js?v=20261216-form-titles';

const inRange = (value, min, max) => Number.isSafeInteger(value) && value >= min && value <= max;
const length = value => Array.from(value || '').length;
export const materialControl = '[data-aw-drop]';

export function sectionControl(editor, selector) {
  return {selector, chapter:currentChapter(editor).id, section:currentSection(editor).id};
}

export function courseIssues(editor, publish) {
  const c = editor.course, issues = [];
  const formTitles = new Set();
  const add = (selector,message,chapter,section) => issues.push({selector,message,chapter,section});
  if (!c.title.trim()) add('[name=title]', '请填写课程名称。');
  else if (length(c.title) > 150) add('[name=title]', '课程名称最多 150 字。');
  if (length(c.summary) > 2000) add('[name=summary]', '课程简介最多 2000 字。');
  if (!inRange(c.minutes,1,100000)) add('[name=hours]', '请填写 0.0167 至 1666.6667 小时的预计学习时长。');
  if (!inRange(c.rewardXp,0,1000000)) add('[name=rewardXp]', '奖励经验值须为 0 至 1000000 的整数。');
  for (const chapter of c.chapters) {
    const chapterId = chapter.id;
    if (!chapter.title.trim() || length(chapter.title) > 150) add('[name=chapterTitle]', '请填写 1 至 150 字的章节名称。', chapterId);
    if (chapter.requiredSeconds !== undefined && !inRange(chapter.requiredSeconds, 0, 3600000)) {
      add('[name=chapterRequiredMinutes]', '请填写 0 至 60000 分钟的要求学习时长。', chapterId);
    }
    const empty = chapter.sections.every(section => !section.materialIds.length);
    const needsChapterMaterial = empty && chapter.sections.every(section => section.chapterLevel);
    for (const section of chapter.sections) {
      if (!section.title.trim() || length(section.title) > 150) add('[name=sectionTitle]', '请填写 1 至 150 字的小节名称。', chapterId, section.id);
      if (editor.linkDrafts.get(section)?.linkUrl.trim()) {
        add('[name=linkUrl]', '请点击「添加链接」，或清空尚未添加的链接。', chapterId, section.id);
      } else if (publish && !section.materialIds.length && (!section.chapterLevel || needsChapterMaterial)) {
        add(materialControl, section.chapterLevel ? '请为本章添加学习材料。' : '请为本小节添加学习材料。', chapterId, section.id);
      }
    }
    for (const task of chapterAssignments(chapter)) {
      const field = `[data-assessment="${task.id}"]`;
      if (editor.assignmentLinkDrafts?.get(task)?.url?.trim()) {
        add(field+' [data-brief-url]', '请点击「添加链接」，或取消尚未添加的地址。', chapterId);
      }
      if (publish && !task.prompt.trim() && !(task.links?.length || task.files?.length)) {
        add(field+' [data-assessment-prompt]', '请填写作业要求，或添加云文档、图片或文件。', chapterId);
      }
      if (publish && editor.scope === 'academy') {
        for (const {selector, message} of formTitleIssues(task, formTitles)) {
          add(field+' '+selector, message, chapterId);
        }
      }
    }
  }
  return issues;
}

export function courseSaveError(editor, message, intent) {
  if (editor.scope === 'academy' && intent === 'publish') {
    for (const chapter of editor.course.chapters) {
      for (const task of chapterAssignments(chapter)) {
        const issue = formTitleServerIssue(task, message);
        if (issue) return {chapter:chapter.id, selector:`[data-assessment="${task.id}"] ${issue.selector}`};
      }
    }
  }
  return {selector:saveErrorControl(message, intent)};
}

// The API can discover stale or unreadable resources after local checks pass.
export function saveErrorControl(message, intent) {
  if (message.includes('课程标签')) return '[name=tags], [data-aw-tags], .ac-tag-options';
  if (message.includes('课程封面')) return '[data-aw-cover-upload]';
  if (message.includes('课程内容范围')) return '[name=requiredTopic]';
  if (message.includes('要求学习时长')) return '[name=chapterRequiredMinutes]';
  if (/材料|视频时长|章节|小节/.test(message)) return materialControl;
  return `button[type="submit"][value="${intent}"]`;
}
