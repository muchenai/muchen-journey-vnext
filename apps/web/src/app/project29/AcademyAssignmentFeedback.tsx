"use client";

import { useEffect, useState } from "react";
import "./academyAssignmentFeedback.css";

type Answer = {
  status?: string; submittedAt?: string; time?: string; feedback?: string; reviewedAt?: string;
  feishuResult?: { result: string; score?: number; correctCount?: number };
};
type Feedback = {
  rows: { id: string; title: string; chapterTitle: string; quizSet: string; submission?: Answer; history: Answer[] }[];
  sync: { enabled: boolean; lastSuccessAt?: string; error?: string };
};
const labels: Record<string, string> = { submitted:"待作业审核", sync_pending:"等待飞书结果", returned:"待修改", passed:"作业已通过", awaiting_xp:"作业已通过" };
const time = (value?: string) => value && Number.isFinite(Date.parse(value)) ? new Date(value).toLocaleString("zh-CN", { hour12:false }) : "—";

function Result({ answer }: { answer: Answer }) {
  return <div className="academy-study-result">
    <p><strong>{labels[answer.status ?? ""] ?? "待提交"}</strong> · 提交时间：{time(answer.submittedAt ?? answer.time)}</p>
    {answer.feishuResult && <><p>飞书作业结果</p><p className="academy-feedback-text">{answer.feishuResult.result || "等待结果生成"}</p>
      {typeof answer.feishuResult.score === "number" && <p>分数：{answer.feishuResult.score}</p>}</>}
    {answer.feedback && <p className="academy-feedback-text">审核意见：{answer.feedback}</p>}
    {answer.reviewedAt && <small>审核时间：{time(answer.reviewedAt)}</small>}
  </div>;
}

export function AcademyAssignmentFeedback({ courseId }: { courseId: string }) {
  const [data, setData] = useState<Feedback | null>(null);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    const controller = new AbortController();
    let pending = false;
    async function load() {
      if (pending) return;
      pending = true;
      setLoading(true);
      try {
        const response = await fetch(`/api/learner/academy-results/${encodeURIComponent(courseId)}`, { cache:"no-store", signal:controller.signal });
        const result = await response.json();
        if (!response.ok || !Array.isArray(result.rows)) throw new Error(result.error || "作业反馈读取失败，请重试。");
        if (!controller.signal.aborted) { setData(result); setError(""); }
      } catch (failure) {
        if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : "作业反馈读取失败。");
      } finally { pending = false; if (!controller.signal.aborted) setLoading(false); }
    }
    void load();
    const interval = window.setInterval(() => { if (document.visibilityState === "visible") void load(); }, 30000);
    return () => { controller.abort(); clearInterval(interval); };
  }, [courseId, refresh]);
  return <>
    <div className="academy-study-bar"><h2>作业反馈</h2><button className="module-secondary" type="button" disabled={loading} onClick={() => setRefresh(n => n + 1)}>{loading ? "正在读取…" : "刷新反馈"}</button></div>
    <p>飞书表单的结果同步后，由管理员审核各项作业。整门课程完成审核通过后统一发放课程经验。</p>
    {error && <p className="academy-error" role="alert">{error}</p>}
    {data?.rows.some(row => row.quizSet) && (!data.sync.enabled || data.sync.error) && <p role="status">成绩同步暂未成功，已有反馈仍保留。请稍后刷新或联系管理员。</p>}
    {data?.sync.lastSuccessAt && <small>最近同步：{time(data.sync.lastSuccessAt)}</small>}
    {data && !data.rows.length && <p>本课程暂未布置作业。</p>}
    {data?.rows.map(row => <article key={row.id} className="academy-study-material">
      <h3>{row.title}</h3><p>{row.chapterTitle}{row.quizSet && ` · 套题：${row.quizSet}`}</p>
      {row.submission ? <Result answer={row.submission} /> : <p>{row.quizSet ? "暂未收到你的表单结果，提交表单后会自动同步。" : "尚未提交作业。"}</p>}
      {!!row.history.length && <details><summary>历史提交（{row.history.length}）</summary>{[...row.history].reverse().map((answer, index) => <Result key={index} answer={answer} />)}</details>}
    </article>)}
  </>;
}
