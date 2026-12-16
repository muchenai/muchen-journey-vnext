"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { manualWorkLabels, reviewLabels, type ManualWorkStatus, type ReviewStatus } from "@/lib/academy-chapters";
import { handleHomeworkLinkClick, recordAssignmentOpen, validLink } from "@/lib/homework-answer";
import "./homeworkComposer.css";
import "./academyHomework.css";

type Attachment = { id: string; name: string; size: number };
type Content = { text: string; links: string[]; linkTitles?: Record<string, string>; linkKinds?: Record<string, string>; files: Attachment[] };
type Submission = Content & { revision: number; status: ReviewStatus; feedback: string; xpFeedback?: string; awardedXp?: number; feishuResult?: { result: string } };
type Work = Content & {
  id: string; title: string; courseId: string; courseTitle: string; chapterId?: string | null; chapterTitle?: string;
  type?: "assignment" | "reflection"; xp: number; feishuQuizSet?: string; submission: Submission | null;
  manualStatus?: ManualWorkStatus;
  revision: number;
};
const statuses = { todo: "待提交", ...reviewLabels };
type Status = keyof typeof statuses;
const workStatus = (work: Work): Status => work.manualStatus ?? work.submission?.status ?? "todo";
const endpoint = "/api/learner/academy-homework";

async function requestWorks(init?: RequestInit): Promise<Work[]> {
  const response = await fetch(endpoint, { cache: "no-store", ...init });
  const body = await response.json().catch(() => null);
  if (!response.ok || !Array.isArray(body?.works)) throw new Error(body?.error || "无法读取作业，请重试。");
  return body.works;
}

function MaterialLinks({ value, divided, onOpen }: { value: Content; divided?: boolean; onOpen?: () => void }) {
  const links = value.links.filter(validLink);
  if (!links.length && !value.files.length) return null;
  return <ul className="homework-materials" data-divided={divided || undefined}
    onClickCapture={event => { if ((event.target as Element).closest("a")) onOpen?.(); }}>
    {links.map(url => <li key={url}><a className="homework-material-btn" href={url} target="_blank" rel="noopener noreferrer" onClick={event => handleHomeworkLinkClick(event, url)}><span className="homework-btn-label">{value.linkTitles?.[url]?.trim() || url}</span></a></li>)}
    {value.files.map(file => <li key={file.id}>
      <a className="homework-material-btn" href={"/api/learner/homework-files/" + encodeURIComponent(file.id)} download={file.name}><span className="homework-btn-label">{file.name}</span></a>
    </li>)}
  </ul>;
}

function statusToneOf(status?: string) {
  if (status === "returned") return "warn";
  if (status === "todo" || status === "submitted" || status === "sync_pending") return "pending";
  return "pass";
}

function HomeworkQuestion({ work, showTitle }: {
  work: Work; showTitle: boolean;
}) {
  const submission = work.submission;
  const requirement = work.text.trim();
  const prompt = showTitle ? (requirement || work.title) : (requirement === work.title.trim() ? "" : requirement);
  const hasPlatformAnswer = Boolean(submission && !submission.feishuResult && (work.manualStatus || submission.status !== "returned") && (submission.text || submission.links.length || submission.files.length));
  const statusText = work.manualStatus ? `管理员设置 · ${manualWorkLabels[work.manualStatus]}`
    : submission?.feishuResult && submission.status === "returned" ? "未合格" : submission ? reviewLabels[submission.status] : "";
  const xpText = (submission?.awardedXp ?? 0) > 0 ? ` · 已获得 ${submission!.awardedXp} 经验` : "";
  const hasReviewNotes = Boolean(submission && (submission.feedback || submission.xpFeedback));

  return <div className="homework-question">
    {(prompt || statusText) && <div className="homework-card-top">
      {prompt ? <p className="homework-prompt">{prompt}</p> : <span />}
      {statusText && <span role="status" className="homework-status-pill" data-tone={statusToneOf(workStatus(work))}>{statusText}{xpText}</span>}
    </div>}
    <MaterialLinks value={work} divided={Boolean(prompt || statusText)}
      onOpen={() => recordAssignmentOpen({id:work.courseId, workId:work.id, workRevision:work.revision})}/>
    {hasReviewNotes && submission && <div className="homework-review">
      {submission.feedback && <p>老师评语 · {submission.feedback}</p>}
      {submission.xpFeedback && <p>经验审核意见 · {submission.xpFeedback}</p>}
    </div>}
    {hasPlatformAnswer && submission && <details><summary>查看我的提交</summary>
      {submission.text && <p className="homework-prompt">{submission.text}</p>}
      <MaterialLinks value={submission}/>
    </details>}
  </div>;
}

export function AcademyHomework({ courseId, chapterId, targetWorkId, query="", lockedChapterIds, courseLocked = false }: {
  courseId?: string; chapterId?: string; targetWorkId?: string; query?: string; onProgress?: () => void;
  lockedChapterIds?: string[]; courseLocked?: boolean;
}) {
  const [works,setWorks] = useState<Work[] | null>(null);
  const [filter,setFilter] = useState<"all"|Status>("all");
  const [openId,setOpenId] = useState("");
  const [error,setError] = useState("");
  const request = useRef<AbortController | null>(null);
  const target = useRef<HTMLElement>(null);
  const refresh = useCallback(async () => {
    request.current?.abort();
    const controller=new AbortController();
    request.current=controller;
    try {
      const next=await requestWorks({ signal:controller.signal });
      if (!controller.signal.aborted) {setWorks(next);setError("");}
    } catch (err) {
      if (!controller.signal.aborted) setError(err instanceof Error?err.message:"作业列表加载失败。");
    }
  },[]);
  useEffect(()=>{
    const initial=window.setTimeout(()=>void refresh(),0);
    const visible=()=>{if (document.visibilityState==="visible") void refresh();};
    window.addEventListener("focus",visible);
    document.addEventListener("visibilitychange",visible);
    const timer=window.setInterval(visible,30000);
    return ()=>{window.clearTimeout(initial);request.current?.abort();window.clearInterval(timer);window.removeEventListener("focus",visible);document.removeEventListener("visibilitychange",visible);};
  },[refresh]);
  const lockedSet = new Set(lockedChapterIds ?? []);
  const needle=query.trim().toLowerCase();
  const list=(works || []).filter(w=>(!courseId || w.courseId===courseId) && (!chapterId || w.chapterId===chapterId)
    && (Boolean(w.submission || w.manualStatus) || (!w.chapterId ? !courseLocked : !lockedSet.has(w.chapterId)))
    && (!targetWorkId || (w.id===targetWorkId && !!w.submission))
    && (!needle || [w.title,w.courseTitle,w.chapterTitle,w.text].join(" ").toLowerCase().includes(needle)));
  const visibleTarget = targetWorkId && list.length ? targetWorkId : undefined;
  useEffect(() => {
    if (visibleTarget) {
      target.current?.focus({preventScroll:true});
      target.current?.scrollIntoView({block:"start"});
    }
  }, [visibleTarget]);
  if (chapterId) {
    const editable = (work: Work) => ["todo", "returned"].includes(workStatus(work));
    list.sort((a,b) => Number(editable(b)) - Number(editable(a)));
  }
  const failure=error && <p role="alert" className="academy-error">{error} <button type="button" className="module-secondary" onClick={()=>void refresh()}>重试</button></p>;
  if (courseId) {
    if (targetWorkId && !error && !list.length) return <p role="status">{works ? "这条通知对应的作业记录已不可查看。" : "正在读取作业…"}</p>;
    if (!list.length && !error) return null;
    return <section className="homework-inline" aria-label="本课程布置的作业" ref={target} tabIndex={targetWorkId ? -1 : undefined}>{failure}
      {list.map(work => <HomeworkQuestion key={work.id} work={work} showTitle/>)}
    </section>;
  }
  const visible=list.filter(w=>filter==="all" || workStatus(w)===filter);
  return <section className="academy-homework" aria-label="我的作业">
    <header><h2>我的作业</h2><button className="module-secondary" onClick={()=>void refresh()}>刷新作业</button></header>
    <label className="homework-filter">作业状态 <select value={filter} onChange={e=>setFilter(e.target.value as typeof filter)}>
      <option value="all">全部（{list.length}）</option>{(Object.keys(statuses) as Status[]).map(s=><option key={s} value={s}>{statuses[s]}（{list.filter(w=>workStatus(w)===s).length}）</option>)}</select></label>
    {failure}
    {!error && !works && <p role="status">正在读取作业…</p>}
    {!error && works && !visible.length && <p>{filter!=="all" || needle?"没有符合条件的作业。":"当前账号还没有收到作业。"}</p>}
    {visible.map(work=>{
      const status=workStatus(work);
      const isOpen=openId===work.id;
      return <article key={work.id}><div className="homework-row"><div>
        <small>{work.courseTitle} · {work.chapterTitle || "整门课程"}</small><h3>{work.title}</h3></div>
        {!isOpen && <span className="module-tag">{work.manualStatus ? `管理员设置 · ${manualWorkLabels[work.manualStatus]}` : statuses[status]}</span>}
        <button className="module-secondary" aria-expanded={isOpen} onClick={()=>setOpenId(isOpen?"":work.id)}>{isOpen?"收起":status==="todo" || !work.submission?"查看作业":status==="returned"?"修改作业":"查看提交"}</button></div>
        {isOpen && <div className="homework-detail"><HomeworkQuestion work={work} showTitle={false}/></div>}
      </article>;
    })}
  </section>;
}
