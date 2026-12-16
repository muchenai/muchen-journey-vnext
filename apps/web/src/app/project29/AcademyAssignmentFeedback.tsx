"use client";

import { useEffect, useState } from "react";
import { manualWorkLabels, type ManualWorkStatus } from "@/lib/academy-chapters";
import "./academyAssignmentFeedback.css";

type Answer = {
  status?: string; submittedAt?: string; time?: string; feedback?: string; reviewedAt?: string;
  feishuResult?: { result: string; score?: number; correctCount?: number };
};
type Feedback = {
  rows: { id: string; title: string; chapterTitle: string; quizSet: string; submission?: Answer; manualStatus?: ManualWorkStatus; history: Answer[] }[];
  sync: { enabled: boolean; lastSuccessAt?: string; error?: string };
};
const labels: Record<string, string> = { submitted:"待作业审核", sync_pending:"等待飞书结果", returned:"待修改", passed:"作业已通过", awaiting_xp:"作业已通过" };
const statusLabel = (answer: Answer) =>
  answer.feishuResult && answer.status === "returned" ? "未合格" : (labels[answer.status ?? ""] ?? "待提交");
const statusTone = (answer: Answer) =>
  answer.status === "returned" ? "warn" : answer.status === "submitted" || answer.status === "sync_pending" ? "pending" : "pass";
const time = (value?: string) => value && Number.isFinite(Date.parse(value)) ? new Date(value).toLocaleString("zh-CN", { hour12:false }) : "—";

function Result({ answer }: { answer: Answer }) {
  const tone = statusTone(answer);
  return <div className="academy-study-result academy-feedback-card">
    <div className="academy-feedback-left">
      <div><strong className="academy-feedback-badge" data-tone={tone}>{statusLabel(answer)}</strong></div>
      <span className="academy-feedback-time">提交时间：{time(answer.submittedAt ?? answer.time)}</span>
      {answer.feedback && <p className="academy-feedback-text">审核意见：{answer.feedback}</p>}
      {answer.reviewedAt && <small className="academy-feedback-time">审核时间：{time(answer.reviewedAt)}</small>}
    </div>
    {answer.feishuResult && <div className="academy-feedback-metrics">
      <div className="academy-feedback-metric" data-tone={tone}>
        <span>飞书作业结果</span>
        <strong className="academy-feedback-text">{answer.feishuResult.result || "等待结果生成"}</strong>
      </div>
      {typeof answer.feishuResult.score === "number" && <div className="academy-feedback-metric is-score">
        <span>分数</span>
        <strong>{answer.feishuResult.score}</strong>
      </div>}
    </div>}
  </div>;
}

export function AcademyAssignmentFeedback({ courseId, villageCourse, onSynced }: {
  courseId: string; villageCourse?: boolean; onSynced?: () => void;
}) {
  const [data, setData] = useState<Feedback | null>(null);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    const controller = new AbortController();
    let pending = false;
    async function load(triggerSync = false) {
      if (pending) return;
      pending = true;
      setLoading(true);
      try {
        const suffix = triggerSync ? "?sync=1" : "";
        const response = await fetch(`/api/learner/academy-results/${encodeURIComponent(courseId)}${suffix}`, { cache:"no-store", signal:controller.signal });
        const result = await response.json();
        if (!response.ok || !Array.isArray(result.rows)) throw new Error(result.error || "作业反馈读取失败，请重试。");
        if (!controller.signal.aborted) {
          setData(result);
          setError("");
          if (triggerSync) onSynced?.();
        }
      } catch (failure) {
        if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : "作业反馈读取失败。");
      } finally { pending = false; if (!controller.signal.aborted) setLoading(false); }
    }
    void load(refresh > 0);
    const interval = window.setInterval(() => { if (document.visibilityState === "visible") void load(false); }, 30000);
    return () => { controller.abort(); clearInterval(interval); };
  }, [courseId, refresh, onSynced]);
  const feedbackRows = data?.rows.filter(row => row.manualStatus || row.submission || row.history.length) ?? [];
  return <>
    <div className="academy-study-bar academy-feedback-bar">
      <h2>作业反馈</h2>
      <div className="academy-feedback-sync">
        {data?.sync.lastSuccessAt && <small>最近同步：{time(data.sync.lastSuccessAt)}</small>}
        <button className="module-secondary academy-feedback-refresh" type="button" disabled={loading} onClick={() => setRefresh(n => n + 1)}>{loading ? "正在读取…" : "刷新反馈"}</button>
      </div>
    </div>
    <p className="academy-feedback-desc">{villageCourse
      ? "飞书表单及格即计为该项作业合格；学完课程材料且全部作业合格后，自动完成课程并发放课程经验。"
      : "飞书表单及格即计为该项作业合格；学完课程材料且全部作业合格后，由管理员审核整套课程并统一发放课程经验。"}</p>
    {error && <p className="academy-error" role="alert">{error}</p>}
    {data && !!data.rows.length && (!data.sync.enabled || data.sync.error) && <p role="status">成绩同步暂未成功，已有反馈仍保留。请稍后刷新或联系管理员。</p>}
    {data && !data.rows.length && <p>本课程暂未布置作业。</p>}
    {feedbackRows.map(row => <article key={row.id} className="academy-feedback-entry">
      {row.manualStatus && <div className="academy-feedback-decision">
        <strong>{row.quizSet || row.title}</strong>
        <span className="academy-feedback-badge" data-tone={row.manualStatus === "passed" ? "pass" : row.manualStatus === "todo" ? "pending" : "warn"}>
          管理员设置 · {manualWorkLabels[row.manualStatus]}
        </span>
        {row.submission && <small>以下为原始提交记录</small>}
      </div>}
      {row.submission && <Result answer={row.submission} />}
      {!!row.history.length && <details className="academy-feedback-history"><summary>历史提交（{row.history.length}）</summary>{[...row.history].reverse().map((answer, index) => <Result key={index} answer={answer} />)}</details>}
    </article>)}
  </>;
}
