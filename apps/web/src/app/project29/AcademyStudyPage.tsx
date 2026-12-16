"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { academyMaterialProgressPercent, academyMediaSource, academyVideoProgressPercent, handleExternalAnchorClick, parseBilibiliEmbed, type AcademyMedia, type AcademyWatchSnapshot } from "@/lib/academy-learning-media";
import { chapterAssessments, submittedWork, chapterTaskPassed, chapterTaskNeedsSubmission, chapterCompleted, chapterDurationMet, chapterStudiedSeconds, academyCourseCompleted, academyOverallPercent, defaultChapter, type AcademyChapter } from "@/lib/academy-chapters";
import { taskNumber, taskMaterialType } from "../../../public/review-native/academy-task-label.js";
import { AcademyHomework } from "./AcademyHomework";
import { AcademyAssignmentFeedback } from "./AcademyAssignmentFeedback";
import { CourseworkSubmission } from "./CourseworkSubmission";
import { AcademyStudyLayout, goToSection } from "./AcademyStudyLayout";
import { AcademyTrackedVideo } from "./AcademyTrackedVideo";
import { ExternalLinkStudy } from "./ExternalLinkStudy";
import { LearnerBack } from "./LearnerBack";
import type { AcademyItem, AcademyReflection } from "./useAcademy";
import { recordAssignmentOpen } from "@/lib/homework-answer";

const failureMessage = (failure: unknown) => failure instanceof Error ? failure.message : "操作失败，请重试。";
const homeworkNotificationEvent = "journey-homework-submitted";

const overviewId = "academy-course-overview";
const materialId = "academy-course-materials";
const legacyReflectionId = "academy-course-reflection";
const assignmentsId = "academy-course-assignments";
const chapterWorkTab = "academy-chapter-assignments";
const feedbackId = "academy-assignment-feedback";
const assignedHomeworkAnchor = "academy-chapter-published-homework";
const assessmentAnchor = (id: string) => "academy-chapter-assessment-" + id;
const formatStudyTime = (seconds: number) => {
  const total = Math.max(0, Math.floor(seconds || 0));
  return total >= 3600 ? `${Math.floor(total / 3600)} 小时 ${Math.floor((total % 3600) / 60)} 分钟`
    : total >= 60 ? `${Math.floor(total / 60)} 分 ${total % 60} 秒` : `${total} 秒`;
};
const taskName = (item: AcademyMedia) => item.taskTitle?.trim() || ({document:"阅读文档",image:"查看图片",video:"观看视频",link:"学习链接"}[item.kind]);
const isEmbeddedMaterial = (item?: AcademyMedia) =>
  Boolean(item && (item.kind === "link" || item.kind === "document") && !item.url.startsWith("/") && parseBilibiliEmbed?.(item.url));
const directMaterialHref = (item?: AcademyMedia) =>
  item && (item.kind === "link" || item.kind === "document") && !isEmbeddedMaterial(item) ? academyMediaSource(item.url) : undefined;

function ReadingMaterial({ material, onRead }: { material: AcademyMedia; onRead: () => void }) {
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const source = academyMediaSource(material.url);
  if (!source) return <p role="alert" className="academy-error">材料地址无效，请联系课程管理员重新发布。</p>;
  if (material.kind !== "image") {
    return <a href={source} className="module-secondary" target="_blank" rel="noopener noreferrer"
      onClick={event => handleExternalAnchorClick(event, source, onRead)}>
      {material.kind === "document" ? "打开文档" : "打开学习链接"} ↗
    </a>;
  }
  if (failed) return <p role="alert" className="academy-error">图片暂时无法加载。
    <button type="button" className="module-secondary" onClick={() => { setAttempt(value => value + 1); setFailed(false); }}>重新加载</button>
  </p>;
  // Uploaded course images can require the current session and can have arbitrary dimensions.
  // eslint-disable-next-line @next/next/no-img-element
  return <img key={attempt} className="academy-study-image" src={source} alt={material.title}
    onLoad={onRead} onError={() => setFailed(true)} />;
}

function SubmittedReflection({ reflection }: { reflection: AcademyReflection }) {
  return <div className="academy-study-result" aria-live="polite">
    <div><strong>本章心得已提交</strong>
      {typeof reflection.awardedXp === "number" && reflection.awardedXp > 0 &&
        <span className="academy-study-award">已获得 {reflection.awardedXp} 经验</span>}
    </div>
    <details><summary>查看已提交的心得</summary><p>{reflection.text}</p></details>
  </div>;
}

type StudyProps = {
  villageCourse?: boolean;
  course: AcademyItem;
  favoriteBusy: boolean;
  onFavorite: (course: AcademyItem) => Promise<void>;
  learn: (command: Record<string, unknown>) => Promise<AcademyItem>;
  refresh: () => Promise<void>;
  onClose: () => void;
};

function recentlyWatched(ids: string[], watches: Record<string, AcademyWatchSnapshot>) {
  let latest: string | undefined;
  for (const id of ids) {
    const watch = watches[id];
    if (watch && !watch.completed && watch.watchedSeconds > 0 &&
        (!latest || (watch.updatedAt ?? "") > (watches[latest].updatedAt ?? ""))) latest = id;
  }
  return latest;
}

export function AcademyStudyPage({ villageCourse, course, favoriteBusy, onFavorite, learn, refresh, onClose }: StudyProps) {
  const workId = villageCourse ? legacyReflectionId : assignmentsId;
  const materials = course.materials ?? [];
  const chapters = course.chapters?.length ? course.chapters : [defaultChapter(materials)];
  const chapterStates: NonNullable<AcademyItem["chapterProgress"]> = course.chapterProgress ?? { [chapters[0].id]: { reflection:course.reflection ?? null } };
  const opened = new Set(course.openedMaterialIds ?? []);
  const [liveWatches, setLiveWatches] = useState<Record<string, AcademyWatchSnapshot>>({});
  const [liveLinkSeconds, setLiveLinkSeconds] = useState<Record<string, number>>({});
  const watches = { ...course.videoProgressById };
  let hasLiveProgress = false;
  for (const [id, live] of Object.entries(liveWatches)) {
    const saved = watches[id];
    const manualStatus = course.materialStatuses?.[id];
    if (manualStatus) {
      if (!saved || live.watchedSeconds >= saved.watchedSeconds) {
        watches[id] = { ...live, manualStatus, completed: manualStatus === "completed" };
      }
      continue;
    }
    if (saved?.completed && live.completed && (live.studySeconds ?? 0) > (saved.studySeconds ?? saved.watchedSeconds)) {
      watches[id] = { ...saved, studySeconds: live.studySeconds };
    } else if (!saved || (!saved.completed && (live.completed || live.watchedSeconds >= saved.watchedSeconds))) {
      watches[id] = live;
      if (live.completed || live.watchedSeconds > (saved?.watchedSeconds ?? 0)) hasLiveProgress = true;
    }
  }
  const mergedLinkSeconds: Record<string, number> = { ...course.linkSecondsById };
  let extraLinkSeconds = 0;
  for (const [id, sec] of Object.entries(liveLinkSeconds)) {
    extraLinkSeconds += Math.max(0, sec - (mergedLinkSeconds[id] ?? 0));
    if (sec > (mergedLinkSeconds[id] ?? 0)) mergedLinkSeconds[id] = sec;
  }
  const extraVideoSeconds = Object.entries(watches).reduce((extra, [id, current]) => {
    const saved = course.videoProgressById?.[id];
    return extra + Math.max(0, (current.studySeconds ?? current.watchedSeconds) -
      (saved?.studySeconds ?? saved?.watchedSeconds ?? 0));
  }, 0);
  const displayedCourse = !villageCourse && (extraLinkSeconds || extraVideoSeconds) ? {
    ...course,
    studySeconds: (course.studySeconds ?? 0) + extraLinkSeconds + extraVideoSeconds,
    linkStudySeconds: (course.linkStudySeconds ?? 0) + extraLinkSeconds,
  } : course;
  const completedVideos = new Set(course.completedVideoIds);
  for (const [id, watch] of Object.entries(watches)) {
    if (watch.completed) completedVideos.add(id);
  }
  const learned = new Set([...opened, ...completedVideos]);
  const studiedInChapter = (ch: AcademyChapter) => chapterStudiedSeconds(ch, watches, mergedLinkSeconds);
  const chapterRecord = (ch: AcademyChapter) => chapterStates[ch.id];
  const courseAlreadyDone = Boolean(course.completed || course.completionStatus === "approved" || course.completionStatus === "pending");
  const isChapterDurationMet = (ch: AcademyChapter) =>
    chapterDurationMet(ch, watches, mergedLinkSeconds, chapterRecord(ch), courseAlreadyDone, learned);
  const isChapterDone = (ch: AcademyChapter) => chapterCompleted(ch, chapterRecord(ch), learned, !!villageCourse, isChapterDurationMet(ch));
  const completedChapters = chapters.filter(isChapterDone).length;
  const completed = academyCourseCompleted(course, villageCourse);
  const optionalStudy = !villageCourse && completed && (completedChapters < chapters.length || !!course.requirementsPreserved);
  const chapterAction = optionalStudy ? "查看本章作业" : "去完成本章作业";
  const [chapterId, setChapterId] = useState(() => {
    const unfinished = chapters.filter(ch => !isChapterDone(ch));
    const ids = unfinished.flatMap(ch => ch.sections.flatMap(section => section.materialIds));
    const lastVideo = recentlyWatched(ids, course.videoProgressById ?? {});
    const resumed = lastVideo && unfinished.find(ch => ch.sections.some(section => section.materialIds.includes(lastVideo)));
    return (resumed || unfinished[0] || chapters[0]).id;
  });
  const chapter = chapters.find(ch => ch.id === chapterId) ?? chapters[0];
  const hasAssessments = chapters.some(ch => chapterAssessments(ch).length > 0);
  const hasWorkSection = !villageCourse || hasAssessments || chapters.some(ch => Boolean(chapterRecord(ch)?.reflection));
  const hasFeedbackSection = !villageCourse || hasAssessments;
  const defaultTab = villageCourse && !course.summary?.trim() ? materialId : overviewId;
  const [tab,setTab] = useState(defaultTab);
  const [noticeTarget, setNoticeTarget] = useState<{
    workId?: string; assessmentId?: string; chapterId?: string; revision?: string;
  } | null>(null);
  const chapterWorkOnly = tab === chapterWorkTab;
  const workActive = hasWorkSection && (tab === workId || chapterWorkOnly);
  const [reading,setReading] = useState(false);
  useEffect(() => {
    const restore = () => {
      const url = new URL(window.location.href);
      const selected = url.searchParams.get("studyTab") || defaultTab;
      const params = url.searchParams;
      const assessmentId = params.get("studyAssessment");
      const work = params.get("studyWork");
      setNoticeTarget(workId !== assignmentsId ? null :
        selected === chapterWorkTab && assessmentId ? {assessmentId, chapterId:params.get("studyChapter") ?? "", revision:params.get("studyRevision") ?? ""} :
        selected === workId && work ? {workId:work} : null);
      const available = hasWorkSection ? [materialId, workId] : [materialId];
      if (hasFeedbackSection) available.push(chapterWorkTab, feedbackId);
      setTab(available.includes(selected) ? selected : selected === legacyReflectionId && hasWorkSection ? workId : defaultTab);
      setReading(false);
      const ch = url.searchParams.get("studyChapter");
      if(ch) setChapterId(ch);
    };
    restore();
    window.addEventListener("popstate",restore);
    return () => window.removeEventListener("popstate",restore);
  }, [course.id, workId, defaultTab, hasWorkSection, hasFeedbackSection]);
  function showTab(id:string, target=id, ch=chapter.id, openReader=false) {
    setTab(id);
    setReading(openReader);
    setNoticeTarget(null);
    const url = new URL(window.location.href);
    for (const key of ["studyWork","studyAssessment","studyRevision"]) url.searchParams.delete(key);
    url.searchParams.set("studyTab",id);
    url.searchParams.set("studyChapter",ch);
    if(url.href!==window.location.href) window.history.pushState({...window.history.state,journeyStudyCourse:course.id},"",url);
    requestAnimationFrame(()=>goToSection(target===id ? "go-"+id : target));
  }
  const [expanded, setExpanded] = useState(() => new Set([chapter.id]));
  const record = chapterRecord(chapter) ?? { reflection:null }, reflection = record.reflection;
  const materialMap = new Map(materials.map(m => [m.id, m]));
  const sectionMaterials = (ids: string[]) => ids.flatMap(id => { const m = materialMap.get(id); return m ? [m] : []; });
  const items = sectionMaterials(chapter.sections.flatMap(s => s.materialIds));
  const isRead = (item: AcademyMedia) => item.kind === "video" ? completedVideos.has(item.id) : opened.has(item.id);
  const hasAssignedHomework = (ch: AcademyChapter) => !!course.chapterHomeworkIds?.includes(ch.id);
  const canOpenChapterWork = (ch: AcademyChapter, list: AcademyMedia[]) =>
    (chapterAssessments(ch).length > 0 || (!villageCourse && hasAssignedHomework(ch))) && list.every(isRead) && isChapterDurationMet(ch);
  function resumeItem(list: AcademyMedia[]) {
    const unread = list.filter(item => !isRead(item));
    const recent = recentlyWatched(unread.map(item => item.id), watches);
    return unread.find(item => item.id === recent) ?? unread[0];
  }
  const readCount = materials.filter(isRead).length;
  const [selection, setSelection] = useState(() => ({
    id: (resumeItem(items) ?? items[0])?.id,
    play: false,
    request: 0,
  }));
  const current = items.find(item => item.id === selection.id) ?? items[0];
  const currentIndex = current ? items.indexOf(current) : -1;
  const following = items[currentIndex + 1];
  const [favoriting, setFavoriting] = useState(false);
  const [favoriteError, setFavoriteError] = useState("");
  const [readError, setReadError] = useState<{id: string; message: string} | null>(null);
  const queued = useRef(new Set<string>());
  const queue = useRef<Promise<void>>(Promise.resolve());
  const refreshedVideo = useRef(new Set<string>());

  function recordOpen(materialId: string) {
    if ((opened.has(materialId) && !course.materialStatuses?.[materialId]) || queued.current.has(materialId)) return;
    queued.current.add(materialId);
    queue.current = queue.current.then(async () => {
      try {
        const updated = await learn({ command: "readMaterial", id: course.id, revision: course.revision, materialId });
        setReadError(previous => previous?.id === materialId ? null : previous);
        if (updated?.completed && typeof window !== "undefined") {
          window.dispatchEvent(new Event(homeworkNotificationEvent));
        }
      } catch (e) {
        setReadError({ id: materialId, message: failureMessage(e) });
      } finally {
        queued.current.delete(materialId);
      }
    });
  }

  const onWatchProgress = useCallback((snapshot: AcademyWatchSnapshot, materialId: string) => {
    setLiveWatches(previous => {
      const last = previous[materialId];
      if (last && last.watchedSeconds === snapshot.watchedSeconds && last.studySeconds === snapshot.studySeconds && last.durationSeconds === snapshot.durationSeconds &&
          last.completed === snapshot.completed) return previous;
      return { ...previous, [materialId]: snapshot };
    });
    if (snapshot.completed && !course.completedVideoIds?.includes(materialId) && !refreshedVideo.current.has(materialId)) {
      refreshedVideo.current.add(materialId);
      void refresh().then(() => {
        if (typeof window !== "undefined") window.dispatchEvent(new Event(homeworkNotificationEvent));
      });
    }
  }, [course.completedVideoIds, refresh]);

  const assessments = chapterAssessments(chapter);
  const expectedAssessment = noticeTarget?.assessmentId;
  const visibleAssessments = expectedAssessment ? assessments.filter(item => item.id === expectedAssessment
    && noticeTarget?.chapterId === chapter.id && noticeTarget?.revision === String(course.revision)
    && submittedWork(record,item.id)) : noticeTarget?.workId ? [] : assessments;
  const notificationAnchor = expectedAssessment && visibleAssessments.length ? assessmentAnchor(expectedAssessment) : undefined;
  useEffect(() => {
    if (notificationAnchor && chapterWorkOnly) goToSection(notificationAnchor);
  }, [notificationAnchor, chapterWorkOnly]);
  const remainingAssignments = assessments.filter(item => !chapterTaskPassed(record, item.id)).length;
  const needsSubmission = assessments.some(item => chapterTaskNeedsSubmission(record, item.id));

  async function favoriteCourse() {
    if (favoriting) return;
    setFavoriting(true);
    setFavoriteError("");
    try { await onFavorite(course); }
    catch (e) { setFavoriteError(failureMessage(e)); }
    finally { setFavoriting(false); }
  }

  const materialSection = { id: "academy-course-materials", label: "课程目录" };
  const workSection = { id: workId, label: "课后作业" };
  const sectionLinks = [...(hasWorkSection ? [materialSection, workSection] : [materialSection]), ...(hasFeedbackSection ? [{ id: feedbackId, label: "作业反馈" }] : [])];
  const nextMaterial = resumeItem(items);
  const nextInReader = following ?? (!villageCourse && nextMaterial?.id !== current?.id ? nextMaterial : undefined);
  const previewVideo = items.find(item => item.kind === "video" && !isRead(item)) ?? items.find(item => item.kind === "video");
  const featuredVideo = current?.kind === "video" ? current : previewVideo;
  const featuredWatch = featuredVideo && watches[featuredVideo.id];
  const featuredDuration = featuredWatch?.durationSeconds ?? featuredVideo?.durationSeconds ?? 0;
  const featuredComplete = !!featuredVideo && completedVideos.has(featuredVideo.id);
  const videoLearning = featuredVideo && {
    title: featuredVideo.title,
    watchedSeconds: featuredComplete && !featuredWatch?.manualStatus ? featuredDuration : Math.min(featuredDuration, featuredWatch?.watchedSeconds ?? 0),
    durationSeconds: featuredDuration,
    completed: featuredComplete,
    manualStatus: course.materialStatuses?.[featuredVideo.id],
  };
  // The server preserves earned progress across editions. Only preview unsaved video progress locally.
  const learningPercent = villageCourse || hasLiveProgress
    ? Math.max(course.progress, academyOverallPercent(materials.length, academyMaterialProgressPercent(materials, course.openedMaterialIds ?? [], watches), chapters, chapterStates, !!villageCourse))
    : course.progress;
  const overallPercent = completed ? 100 : course.manualCourseStatus === "not_started" ? 0
    : villageCourse ? learningPercent : Math.min(99, learningPercent);
  const assessmentDue = items.every(isRead) && isChapterDurationMet(chapter) && remainingAssignments > 0;
  const outstandingHomework = !villageCourse && course.completionStatus === "assignments";
  const actionLabel = optionalStudy ? "回顾课程" : outstandingHomework ? "查看待完成作业" : assessmentDue ? (needsSubmission ? "完成课后作业" : "查看审核进度")
    : isChapterDone(chapter) ? "回顾章节" : overallPercent > 0 || readCount || course.seconds || (videoLearning?.watchedSeconds ?? 0) > 0 ? "继续学习" : "开始学习";
  const launchMaterial = !(optionalStudy || assessmentDue || outstandingHomework || !items.length)
    ? (current && !isRead(current) ? current : nextMaterial ?? items[0]) : undefined;
  const launchHref = directMaterialHref(launchMaterial);
  function selectChapter(ch: AcademyChapter, material?: AcademyMedia) {
    setChapterId(ch.id);
    setExpanded(previous => previous.has(ch.id) ? previous : new Set([...previous, ch.id]));
    const list = sectionMaterials(ch.sections.flatMap(sec=>sec.materialIds));
    setSelection({id:(material ?? resumeItem(list) ?? list[0])?.id, play:false, request:0});
  }
  function openMaterial(material: AcademyMedia, startVideo = false, ch=chapter.id) {
    const play = startVideo && material.kind === "video";
    setSelection(previous => ({ id: material.id, play, request: previous.request + (play ? 1 : 0) }));
    showTab(materialId,"academy-active-material",ch,true);
  }
  function openChapterHomework(ch: AcademyChapter) {
    const tasks = chapterAssessments(ch);
    const editable = tasks.find(task => chapterTaskNeedsSubmission(chapterRecord(ch), task.id));
    const target = editable ? assessmentAnchor(editable.id)
      : hasAssignedHomework(ch) ? assignedHomeworkAnchor : tasks.length ? assessmentAnchor(tasks[0].id) : workId;
    if (chapter.id !== ch.id) selectChapter(ch);
    showTab(chapterWorkTab, target, ch.id);
  }
  function toggleChapter(id: string) {
    setExpanded(previous => {
      const updated = new Set(previous);
      if (updated.has(id)) updated.delete(id);
      else updated.add(id);
      return updated;
    });
  }
  function startLearning() {
    if (optionalStudy) { showTab(materialId); return; }
    if (assessmentDue || outstandingHomework || !items.length) {
      if (hasWorkSection) showTab(workId);
    } else if (launchMaterial && launchHref) {
      recordOpen(launchMaterial.id);
      setSelection(previous => ({ id: launchMaterial.id, play: false, request: previous.request }));
      showTab(materialId, materialId, chapter.id, false);
    } else if (launchMaterial) {
      openMaterial(launchMaterial, true);
    }
  }

  return <AcademyStudyLayout villageCourse={villageCourse} course={displayedCourse} overallPercent={overallPercent} optionalStudy={optionalStudy} completedMaterialCount={readCount} videoLearning={videoLearning}
    onClose={onClose} favoriteBusy={favoriteBusy || favoriting} favoriteError={favoriteError}
    onFavorite={() => void favoriteCourse()} actionLabel={actionLabel} launchHref={launchHref} onStart={startLearning}
    onPreviewVideo={featuredVideo ? () => openMaterial(featuredVideo, true) : undefined}
    tab={chapterWorkOnly ? workId : tab} onTab={id=>showTab(id)} sectionLinks={sectionLinks}>
      {hasFeedbackSection && tab === feedbackId && <section role="tabpanel" aria-labelledby={"go-"+feedbackId} id={feedbackId} className="academy-study-section" tabIndex={-1}>
        <AcademyAssignmentFeedback key={course.id} courseId={course.id} villageCourse={villageCourse} onSynced={() => {
          void refresh().then(() => {
            if (typeof window !== "undefined") window.dispatchEvent(new Event(homeworkNotificationEvent));
          });
        }} />
      </section>}
      <section role="tabpanel" aria-labelledby={"go-"+materialId} hidden={tab !== materialId} id={materialSection.id} className="academy-study-section" tabIndex={-1}>
        {!reading && <><div className="academy-study-bar">
          <span>已完成 {completedChapters} / {chapters.length} 章</span>
          {materials.some(m => m.kind === "video") && <span className="study-player-breadcrumb">{villageCourse && !course.required ? "任务视频进度" : "整套视频进度"} · 已看完 {materials.filter(m => m.kind === "video" && completedVideos.has(m.id)).length} / {materials.filter(m => m.kind === "video").length} 个视频</span>}
        </div>
        <nav className="study-syllabus" aria-label="章节与学习任务">
          {chapters.map((ch, chapterIndex) => {
            const sections = ch.sections.map(section => ({ ...section, materials: sectionMaterials(section.materialIds) }));
            const list = sections.flatMap(section => section.materials);
            const complete = isChapterDone(ch);
            const reqSeconds = Math.max(0, Math.floor(ch.requiredSeconds ?? 0));
            const chStudied = studiedInChapter(ch);
            const chDurationMet = isChapterDurationMet(ch);
            const rawMaterialPct = academyMaterialProgressPercent(list, course.openedMaterialIds ?? [], watches);
            const effectiveMaterialPct = reqSeconds > 0 && !chDurationMet
              ? Math.min(rawMaterialPct, Math.floor(100 * Math.min(0.999, chStudied / reqSeconds)))
              : rawMaterialPct;
            const chapterProgress = academyOverallPercent(list.length, effectiveMaterialPct, [ch], chapterStates, !!villageCourse);
            const panelId = `study-chapter-materials-${chapterIndex}`;
            return <div key={ch.id} className="study-chapter" data-active={ch.id === chapter.id}>
              <h3><button type="button" className="study-chapter-toggle" aria-expanded={expanded.has(ch.id)}
                aria-controls={panelId} onClick={() => toggleChapter(ch.id)}>
                <span className="study-chapter-heading"><small>第 {chapterIndex + 1} 章</small><strong>{ch.title}</strong></span>
                <span className="study-chapter-meta">{list.length} 个学习任务{reqSeconds > 0 && !optionalStudy ? ` · 要求学满 ${formatStudyTime(reqSeconds)}` : ""}</span>
                <span className="study-chapter-progress" data-done={complete}>{complete ? "已完成" : `${optionalStudy ? "选学" : "进度"} ${chapterProgress}%`}</span>
                <span className="study-chapter-chevron" aria-hidden="true">⌄</span>
              </button></h3>
              <div id={panelId} hidden={!expanded.has(ch.id)}>
                {sections.filter(section => section.materials.length).map(section => <div className="study-outline-section" key={section.id}>
                  {!section.chapterLevel && <h4>{section.title}</h4>}
                  {section.materials.map(item => {
                    const selected = ch.id === chapter.id && item.id === current?.id;
                    const read = isRead(item);
                    const watch = watches[item.id];
                    const manual = course.materialStatuses?.[item.id];
                    const embedded = isEmbeddedMaterial(item);
                    const href = directMaterialHref(item);
                    const rowContent = <>
                      <span className="study-material-kind">{taskNumber(list.indexOf(item) + 1)}</span>
                      <span className="study-material-title"><strong>{taskName(item)}</strong><small>{embedded ? "内置视频" : taskMaterialType(item)} · {item.title}</small></span>
                      {selected && <span className="study-material-current">当前</span>}
                      <span className="study-material-state" data-read={read}>{manual ? ({ completed:"已学完", learning:"学习中", not_started:"未开始" })[manual] + "（管理员设置）" : read ? "已学完"
                        : watch?.watchedSeconds > 0 ? `已看 ${academyVideoProgressPercent(watch)}%` : optionalStudy ? "选学" : "待学习"}</span>
                    </>;
                    return href
                      ? <a key={item.id} href={href} target="_blank" rel="noopener noreferrer" className="study-material-row" aria-current={selected ? "true" : undefined}
                          onClick={event => handleExternalAnchorClick(event, href, () => {
                            if (ch.id !== chapter.id) selectChapter(ch, item);
                            else setSelection(previous => ({ id: item.id, play: false, request: previous.request }));
                            recordOpen(item.id);
                          })}>{rowContent}</a>
                      : <button type="button" key={item.id} className="study-material-row" aria-current={selected ? "true" : undefined}
                          onClick={() => { if (ch.id !== chapter.id) selectChapter(ch, item); openMaterial(item,false,ch.id); }}>{rowContent}</button>;
                  })}
                </div>)}
                {villageCourse && chapterAssessments(ch).length > 0 && chDurationMet && <button className="study-chapter-assessment" type="button" onClick={() => {
                  if (chapter.id !== ch.id) selectChapter(ch);
                  showTab(workId,workId,ch.id);
                }}>课后作业 <span aria-hidden="true">→</span></button>}
              </div>
              {canOpenChapterWork(ch, list) ? <div className="study-chapter-footer">
                <button type="button" className="study-work-action" onClick={() => openChapterHomework(ch)}>{chapterAction} <span aria-hidden="true">→</span></button>
              </div> : (chapterAssessments(ch).length > 0 || (!villageCourse && hasAssignedHomework(ch))) && reqSeconds > 0 && !chDurationMet && <div className="study-chapter-footer">
                <span className="study-duration-lock-pill">需累计学习满 {formatStudyTime(reqSeconds)} 后解锁课后任务（已学 {formatStudyTime(chStudied)}）</span>
              </div>}
            </div>;
          })}
        </nav></>}
        {tab === materialId && reading && current && <div className="academy-study-material" id="academy-active-material" tabIndex={-1} key={current.id}>
          <p className="study-player-breadcrumb">第 {chapters.indexOf(chapter) + 1} 章 · {chapter.title} · {taskNumber(currentIndex + 1)}（共 {items.length} 个任务）</p>
          <h3>{directMaterialHref(current) && !current.url.startsWith("/")
            ? <a href={directMaterialHref(current)} target="_blank" rel="noopener noreferrer" className="study-material-heading-link"
                onClick={event => handleExternalAnchorClick(event, directMaterialHref(current), () => recordOpen(current.id))}>
                {taskName(current)}
              </a>
            : taskName(current)}</h3><p>{isEmbeddedMaterial(current) ? "内置视频" : taskMaterialType(current)} · {current.title}</p>
          {current.kind === "video"
            ? <AcademyTrackedVideo villageCourse={villageCourse} courseId={course.id} revision={course.revision} material={current} overallPercent={overallPercent}
                playRequest={selection.play && selection.id === current.id ? selection.request : 0} onProgress={onWatchProgress} />
            : (current.kind === "link" || current.kind === "document") && !current.url.startsWith("/") && academyMediaSource(current.url)
            ? <ExternalLinkStudy key={course.id+":"+course.revision+":"+current.id}
                target={{scope:villageCourse ? "village" : "academy",courseId:course.id,revision:course.revision,materialId:current.id}}
                href={academyMediaSource(current.url)!} label={current.kind === "document" ? "打开文档" : "打开学习链接"}
                savedSeconds={course.linkSecondsById?.[current.id] ?? 0}
                chapterRequiredSeconds={Math.max(0, Math.floor(chapter.requiredSeconds ?? 0))}
                otherChapterSeconds={Math.max(0, studiedInChapter(chapter) - (mergedLinkSeconds[current.id] ?? 0))}
                onElapsedChange={sec => setLiveLinkSeconds(prev => prev[current.id] === sec ? prev : { ...prev, [current.id]: sec })}
                onOpen={() => recordOpen(current.id)} />
            : <ReadingMaterial material={current} onRead={() => recordOpen(current.id)} />}
          <div className="study-material-navigation">
            <LearnerBack onClick={() => showTab(materialId)}>返回课程目录</LearnerBack>
            {canOpenChapterWork(chapter, items) ? <button type="button" className="study-work-action" onClick={() => openChapterHomework(chapter)}>{chapterAction} <span aria-hidden="true">→</span></button>
            : !nextInReader && (chapterAssessments(chapter).length > 0 || (!villageCourse && hasAssignedHomework(chapter))) && (chapter.requiredSeconds ?? 0) > 0 && !isChapterDurationMet(chapter)
            ? <span className="study-duration-lock-pill">还需学习 {formatStudyTime(Math.max(1, (chapter.requiredSeconds ?? 0) - studiedInChapter(chapter)))} 解锁课后任务</span>
            : nextInReader && directMaterialHref(nextInReader) ? <a href={directMaterialHref(nextInReader)} target="_blank" rel="noopener noreferrer" className="study-material-next" onClick={event => handleExternalAnchorClick(event, directMaterialHref(nextInReader), () => {
              recordOpen(nextInReader.id);
              openMaterial(nextInReader);
            })}>
              {`下一任务 · ${taskName(nextInReader)}`} <span aria-hidden="true">→</span>
            </a>
            : (nextInReader || (villageCourse && assessments.length > 0 && isChapterDurationMet(chapter))) && <button type="button" className="study-material-next" onClick={() => {
              if (nextInReader) openMaterial(nextInReader); else showTab(workId);
            }}>
              {nextInReader ? `下一任务 · ${taskName(nextInReader)}` : "课后作业"} <span aria-hidden="true">→</span>
            </button>}
          </div>
        </div>}
        {readError && <p role="alert" className="academy-error">{readError.message}
          <button type="button" className="module-secondary" onClick={() => recordOpen(readError.id)}>重试记录</button>
        </p>}
      </section>
      {hasWorkSection && <section role="tabpanel" aria-labelledby={"go-"+workId} hidden={!workActive} id={workSection.id} className="academy-study-section academy-study-reflection" tabIndex={-1}>
        {!villageCourse && workActive && !chapterWorkOnly && <AcademyHomework courseId={course.id} targetWorkId={noticeTarget?.workId}
          lockedChapterIds={chapters.filter(ch => !isChapterDurationMet(ch)).map(ch => ch.id)}
          courseLocked={chapters.some(ch => !isChapterDurationMet(ch))}
          onProgress={() => void refresh()} />}
        {expectedAssessment && !visibleAssessments.length && <p role="status">这条通知对应的作业记录已不可查看。</p>}
        {!noticeTarget && chapters.length>1 && (villageCourse || chapterWorkOnly || chapters.some(ch => chapterAssessments(ch).length > 0 || (ch.requiredSeconds ?? 0) > 0)) && <label className="study-reflection-chapter">选择章节 <select value={chapter.id} onChange={e=>{
          const next = chapters.find(ch=>ch.id===e.target.value);
          if (next) {
            if (chapterWorkOnly) openChapterHomework(next);
            else { selectChapter(next); showTab(workId,workId,next.id); }
          }
        }}>{chapters.map((ch,i)=><option key={ch.id} value={ch.id}>第 {i+1} 章 · {ch.title}</option>)}</select></label>}
        {!isChapterDurationMet(chapter) ? (
          <div className="study-duration-lock-card" role="status">
            <strong>暂未达到规定学习时长，课后任务尚未解锁</strong>
            <p>
              本章要求至少累计学习 <b>{formatStudyTime(chapter.requiredSeconds ?? 0)}</b>，当前已学习 <b>{formatStudyTime(studiedInChapter(chapter))}</b>（还需学习 <b>{formatStudyTime(Math.max(1, (chapter.requiredSeconds ?? 0) - studiedInChapter(chapter)))}</b> 才可去做任务）。
            </p>
            <progress max={Math.max(1, chapter.requiredSeconds ?? 1)} value={Math.min(chapter.requiredSeconds ?? 1, studiedInChapter(chapter))} aria-label="章节要求学习时长进度" />
            <div>
              <button type="button" className="module-primary" onClick={() => {
                const targetMaterial = resumeItem(items) ?? items[0];
                if (targetMaterial) openMaterial(targetMaterial, true, chapter.id);
                else showTab(materialId, materialId, chapter.id);
              }}>继续课程学习 →</button>
            </div>
          </div>
        ) : <>
          {visibleAssessments.length > 0 && <>
            {villageCourse && <div className="academy-study-bar"><h2>{chapter.title} · 课后作业</h2><span>已提交 {assessments.length - remainingAssignments} / {assessments.length}</span></div>}
            {visibleAssessments.map((item, i) => <CourseworkSubmission key={JSON.stringify([course.id,course.revision,chapter.id,item.id,submittedWork(record, item.id)?.revision ?? 0,submittedWork(record,item.id)?.status])}
              number={i + 1} village={villageCourse} assessment={item} anchorId={assessmentAnchor(item.id)} materialTitle={item.materialId ? materialMap.get(item.materialId)?.title : undefined}
              submission={submittedWork(record, item.id)} manualStatus={record?.assessmentOverrides?.[item.id]} unlocked={items.every(isRead) && isChapterDurationMet(chapter)}
              onOpen={villageCourse ? undefined : () => recordAssignmentOpen({
                id:course.id, revision:course.revision, chapterId:chapter.id, assessmentId:item.id,
              })}
              onSubmit={async answer => {
                const revision = submittedWork(record,item.id)?.revision ?? 0;
                const updated = await learn({ command:"assessment", id:course.id, revision:course.revision, chapterId:chapter.id, assessmentId:item.id, submissionRevision:revision, ...answer });
                const confirmedRevision = submittedWork(updated.chapterProgress?.[chapter.id],item.id)?.revision ?? 0;
                if (!villageCourse && (updated.id !== course.id || confirmedRevision <= revision)) {
                  throw new Error("尚未收到这份作业的新提交记录。");
                }
              }} />)}
          </>}
          {!villageCourse && chapterWorkOnly && !noticeTarget && hasAssignedHomework(chapter) && <div id={assignedHomeworkAnchor} tabIndex={-1} role="group" aria-label={chapter.title + "课后作业"}>
            <AcademyHomework courseId={course.id} chapterId={chapter.id} onProgress={() => void refresh()} />
          </div>}
        </>}
        {villageCourse && reflection && <><div className="academy-study-bar"><h2>{chapter.title} · 章节心得</h2></div>
        <SubmittedReflection reflection={reflection} /></>}
        {villageCourse && isChapterDone(chapter) && chapters[chapters.indexOf(chapter)+1] && <button type="button" className="module-primary"
          onClick={()=>{const next=chapters[chapters.indexOf(chapter)+1];selectChapter(next);showTab(materialId,materialId,next.id);}}>学习下一章 →</button>}
      </section>}
  </AcademyStudyLayout>;
}
