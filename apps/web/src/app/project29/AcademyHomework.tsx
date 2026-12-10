"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { reviewLabels, type ReviewStatus } from "@/lib/academy-chapters";
import { validLink, type HomeworkAnswer } from "@/lib/homework-answer";
import { HomeworkComposer } from "./HomeworkComposer";
import "./academyHomework.css";

type Attachment = { id: string; name: string; size: number };
type Content = { text: string; links: string[]; files: Attachment[] };
type Submission = Content & { revision: number; status: ReviewStatus; feedback: string; xpFeedback?: string; awardedXp?: number };
type Work = Content & {
  id: string; title: string; courseId: string; courseTitle: string; chapterId?: string | null; chapterTitle?: string;
  type?: "assignment" | "reflection"; xp: number; feishuQuizSet?: string; submission: Submission | null;
};
const statuses = { todo: "待提交", ...reviewLabels };
type Status = keyof typeof statuses;
const endpoint = "/api/learner/academy-homework";

async function requestWorks(init?: RequestInit): Promise<Work[]> {
  const response = await fetch(endpoint, { cache: "no-store", ...init });
  const body = await response.json().catch(() => null);
  if (!response.ok || !Array.isArray(body?.works)) throw new Error(body?.error || "无法读取作业，请重试。");
  return body.works;
}

function MaterialLinks({ value }: { value: Content }) {
  const links = value.links.filter(validLink);
  if (!links.length && !value.files.length) return null;
  return <ul className="homework-materials">
    {links.map(url => <li key={url}><a href={url} target="_blank" rel="noopener noreferrer">{url}</a></li>)}
    {value.files.map(file => <li key={file.id}>
      <a href={"/api/learner/homework-files/" + encodeURIComponent(file.id)} download={file.name}>{file.name}</a>
    </li>)}
  </ul>;
}

function HomeworkQuestion({ work, showTitle, onSaved }: {
  work: Work; showTitle: boolean; onSaved: (works: Work[]) => void;
}) {
  const submission = work.submission;
  const requirement = work.text.trim();
  const prompt = showTitle ? (requirement || work.title) : (requirement === work.title.trim() ? "" : requirement);
  async function submit(answer: HomeworkAnswer) {
    const revision = submission?.revision ?? 0;
    const next = await requestWorks({method:"POST", headers:{"Content-Type":"application/json"},
      body:JSON.stringify({action:"submit", id:work.id, revision, ...answer})});
    const receipt = next.find(item => item.id === work.id)?.submission;
    if (!receipt || receipt.revision <= revision) throw new Error("尚未收到这份作业的新提交记录。");
    onSaved(next);
  }

  return <div className="homework-question">
    {prompt && <p className="homework-prompt">{prompt}</p>}
    <MaterialLinks value={work}/>
    {submission && <div className="homework-review" role="status">
      {reviewLabels[submission.status]}{(submission.awardedXp ?? 0)>0 && ` · 已获得 ${submission.awardedXp} 经验`}
      {submission.feedback && <p>老师评语 · {submission.feedback}</p>}
      {submission.xpFeedback && <p>经验审核意见 · {submission.xpFeedback}</p>}
    </div>}
    {work.feishuQuizSet ? <p className="homework-review">关联套题：{work.feishuQuizSet}。完成飞书表单后自动同步，请在课程「作业反馈」查看结果。</p> : !submission || submission.status==="returned" ?
      <HomeworkComposer key={submission?.revision ?? 0} initialText={submission?.text} initialLinks={submission?.links}
        initialFiles={submission?.files} onSubmit={submit}/> :
      <details><summary>查看我的提交</summary>
        {submission.text && <p className="homework-prompt">{submission.text}</p>}
        <MaterialLinks value={submission}/>
      </details>}
  </div>;
}

export function AcademyHomework({ courseId, chapterId, targetWorkId, query="", onProgress }: {
  courseId?: string; chapterId?: string; targetWorkId?: string; query?: string; onProgress?: () => void;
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
  const needle=query.trim().toLowerCase();
  const list=(works || []).filter(w=>(!courseId || w.courseId===courseId) && (!chapterId || w.chapterId===chapterId)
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
    const editable = (work: Work) => !work.submission || work.submission.status === "returned";
    list.sort((a,b) => Number(editable(b)) - Number(editable(a)));
  }
  function saved(next: Work[]) {
    request.current?.abort();setWorks(next);setError("");setFilter("all");onProgress?.();
  }
  const failure=error && <p role="alert" className="academy-error">{error} <button type="button" className="module-secondary" onClick={()=>void refresh()}>重试</button></p>;
  if (courseId) {
    if (targetWorkId && !error && !list.length) return <p role="status">{works ? "这条通知对应的作业记录已不可查看。" : "正在读取作业…"}</p>;
    if (!list.length && !error) return null;
    return <section className="homework-inline" aria-label="本课程布置的作业" ref={target} tabIndex={targetWorkId ? -1 : undefined}>{failure}
      {list.map(work => <HomeworkQuestion key={work.id} work={work} onSaved={saved} showTitle/>)}
    </section>;
  }
  const visible=list.filter(w=>filter==="all" || (w.submission?.status || "todo")===filter);
  return <section className="academy-homework" aria-label="我的作业">
    <header><h2>我的作业</h2><button className="module-secondary" onClick={()=>void refresh()}>刷新作业</button></header>
    <label className="homework-filter">作业状态 <select value={filter} onChange={e=>setFilter(e.target.value as typeof filter)}>
      <option value="all">全部（{list.length}）</option>{(Object.keys(statuses) as Status[]).map(s=><option key={s} value={s}>{statuses[s]}（{list.filter(w=>(w.submission?.status||"todo")===s).length}）</option>)}</select></label>
    {failure}
    {!error && !works && <p role="status">正在读取作业…</p>}
    {!error && works && !visible.length && <p>{filter!=="all" || needle?"没有符合条件的作业。":"当前账号还没有收到作业。"}</p>}
    {visible.map(work=>{
      const status=work.submission?.status || "todo";
      const isOpen=openId===work.id;
      return <article key={work.id}><div className="homework-row"><div>
        <small>{work.courseTitle} · {work.chapterTitle || "整门课程"}</small><h3>{work.title}</h3></div>
        {!isOpen && <span className="module-tag">{statuses[status]}</span>}
        <button className="module-secondary" aria-expanded={isOpen} onClick={()=>setOpenId(isOpen?"":work.id)}>{isOpen?"收起":status==="todo"?"查看作业":status==="returned"?"修改作业":"查看提交"}</button></div>
        {isOpen && <div className="homework-detail"><HomeworkQuestion work={work} showTitle={false} onSaved={saved}/></div>}
      </article>;
    })}
  </section>;
}
