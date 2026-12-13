import { useId, useState, type MouseEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";
import type { VillageTask, VillageTaskCommand } from "./useVillageTasks";

function validHttpsUrl(raw?: string) {
  const value = raw?.trim() ?? "";
  if (!value || /\s/.test(value)) return "";
  return /^https?:\/\/[^/\s:@]+(?:[:/?#]|$)/i.test(value) ? value : "";
}

export function VillageTaskForm({ task, answer, busy, savedMessage = "", beforeActions, minLength = 40, inputLabel = "成果说明或作品链接", hideInputLabel = false, placeholder = "写下你的分析过程、结果与作品链接（至少 40 字）…", actionsContainer, allowCancel = true, enableCompletionModes = false, completeOnSubmit = false, onExternalLinkClick, onAnswer, onAction }: {
  task: VillageTask;
  answer: string;
  busy: boolean;
  savedMessage?: string;
  beforeActions?: ReactNode;
  minLength?: number;
  inputLabel?: string;
  hideInputLabel?: boolean;
  placeholder?: string;
  actionsContainer?: HTMLElement | null;
  allowCancel?: boolean;
  enableCompletionModes?: boolean;
  completeOnSubmit?: boolean;
  onExternalLinkClick?: (event: MouseEvent<HTMLAnchorElement>, href?: string) => void;
  onAnswer: (answer: string) => void;
  onAction: (command: VillageTaskCommand) => Promise<boolean>;
}) {
  const [confirmCancel, setConfirmCancel] = useState(false);
  const formId = `village-task-form-${useId()}`;
  const answerId = `${formId}-answer`;
  const editable = task.status === "active" || task.status === "returned";
  const cancelling = allowCancel && confirmCancel && task.status === "active";
  const noviceMode = enableCompletionModes ? task.completionMode : undefined;
  const cancelConfirmBox = cancelling && <section className="village-cancel-confirm" aria-labelledby="village-cancel-title">
    <strong id="village-cancel-title">确认取消接取这个任务？</strong>
    <p>{!noviceMode ? "取消后任务恢复为“可接取”，你可以以后重新接取。已保存的草稿会保留。" : "取消后任务恢复为“可接取”，你可以以后重新接取。"}</p>
    {!noviceMode && answer !== task.answer && <p className="village-cancel-unsaved">当前还有未保存的内容，取消接取不会自动保存这些修改。若要保留，请先返回保存草稿。</p>}
    <div className="village-task-actions">
      <button type="button" className="module-secondary" disabled={busy} onClick={() => setConfirmCancel(false)}>暂不取消</button>
      <button type="button" className="module-secondary" disabled={busy} onClick={() => { if (allowCancel && task.status === "active" && !busy) void onAction("cancel"); }}>{busy ? "正在取消…" : "确认取消接取"}</button>
    </div>
  </section>;

  if (allowCancel && noviceMode === "form") {
    const formUrl = validHttpsUrl(task.assessmentUrl);
    const formTitle = task.assessmentTitle?.trim() || "填写任务表单";
    const feishu = task.feishuResult;
    const tone = task.status === "completed" ? "pass" : task.status === "returned" ? "warn" : "pending";
    const statusText = task.status === "completed" ? "表单已通过 · 任务已完成" : task.status === "returned" ? "未合格 · 请重新填写表单" : "已接取 · 待填写飞书表单";
    return <div className="village-mode-panel">
      <div className="village-mode-card">
        <div className="village-mode-top">
          <div>
            <strong>飞书表单任务</strong>
            <span className="village-mode-pill" data-tone={tone}>{statusText}</span>
          </div>
          {formUrl
            ? <a className="village-form-link-btn" href={formUrl} target="_blank" rel="noopener noreferrer"
                onClick={event => onExternalLinkClick?.(event, formUrl)}>
                <span>{formTitle}</span><span aria-hidden="true">↗</span>
              </a>
            : <span className="module-small module-muted">表单链接待管理员配置</span>}
        </div>
        {feishu ? <div className="village-feishu-result" data-tone={tone}>
          <div className="village-feishu-meta">
            <span>飞书表单结果：<strong>{feishu.result || "等待结果生成"}</strong></span>
            {typeof feishu.score === "number" && <span>分数：<strong>{feishu.score}</strong></span>}
          </div>
          {feishu.submittedMs && <small>最近提交：{new Date(feishu.submittedMs).toLocaleString("zh-CN", { hour12: false })}</small>}
        </div> : <p className="village-mode-hint">打开上方飞书表单完成作答；提交后系统会自动同步飞书成绩，也可点击「刷新表单结果」立即同步，及格后自动发放奖励。</p>}
      </div>
      {cancelConfirmBox}
      <div className="village-task-actions">
        {task.status === "active" && <button type="button" className="module-secondary" disabled={busy || cancelling} onClick={() => setConfirmCancel(true)}>取消接取</button>}
        <button type="button" className="module-primary" disabled={busy || cancelling || task.status === "completed"} onClick={() => { if (!busy && !cancelling && task.status !== "completed") void onAction("syncForm"); }}>
          {busy ? "正在同步…" : task.status === "completed" ? "已完成" : "刷新表单结果"}
        </button>
      </div>
    </div>;
  }

  if (allowCancel && noviceMode === "learning") {
    const total = task.materials.length;
    const openedCount = task.materials.filter((_, idx) => (task.openedMaterials ?? []).includes(idx)).length;
    const remaining = Math.max(0, total - openedCount);
    const readyToFinish = total > 0 && remaining === 0 && task.status === "active";
    return <div className="village-mode-panel">
      <div className="village-mode-card">
        <div className="village-mode-top">
          <div>
            <strong>材料阅读进度</strong>
            <span className="village-mode-pill" data-tone={task.status === "completed" || remaining === 0 ? "pass" : "pending"}>
              已阅读 {openedCount} / {total} 份
            </span>
          </div>
        </div>
        <p className="village-mode-hint">
          {task.status === "completed"
            ? "已完成全部学习材料阅读，经验值与徽章点已发放。"
            : total === 0
              ? "该任务尚未配置学习材料，请联系管理员补充。"
              : remaining > 0
                ? `请先在上方「学习材料」中逐份打开或观看全部材料（还剩 ${remaining} 份待阅读），读完后即可点击下方按钮完成任务。`
                : "全部学习材料均已阅读，点击下方按钮即可完成任务并领取奖励。"}
        </p>
      </div>
      {cancelConfirmBox}
      <div className="village-task-actions">
        {task.status === "active" && <button type="button" className="module-secondary" disabled={busy || cancelling} onClick={() => setConfirmCancel(true)}>取消接取</button>}
        <button type="button" className="module-primary" disabled={busy || cancelling || !readyToFinish} onClick={() => { if (readyToFinish && !busy && !cancelling) void onAction("completeLearning"); }}>
          {busy ? "正在完成…" : task.status === "completed" ? "已完成" : "完成材料阅读，领取奖励 →"}
        </button>
      </div>
    </div>;
  }

  const actions = <>
    <div className="village-draft-feedback" role="status" aria-live="polite" aria-atomic="true">
      {savedMessage && !busy && <span><span aria-hidden="true">✓</span> {savedMessage}</span>}
    </div>
    {cancelConfirmBox}
    <div className="village-task-actions">
      {allowCancel && task.status === "active" && <button type="button" className="module-secondary" disabled={busy || cancelling} onClick={() => setConfirmCancel(true)}>取消接取</button>}
      {editable && <button type="button" className="module-secondary" disabled={busy || cancelling} onClick={() => { if (!busy && !cancelling) void onAction("draft"); }}>保存草稿</button>}
      <button type="submit" form={actionsContainer ? formId : undefined} className="module-primary" disabled={busy || !editable || cancelling}>
        {busy ? "正在保存…" : task.status === "pending" ? "已提交，等待审核" : task.status === "completed" ? "已完成" : task.status === "unavailable" ? "暂不可用" : completeOnSubmit ? "提交并完成" : task.status === "returned" ? "重新提交审核" : "提交审核"}
      </button>
    </div>
  </>;
  return <form id={formId} onSubmit={event => {
    event.preventDefault();
    if (editable && !busy && !cancelling) void onAction("submit");
  }}>
    <div className="module-field">
      <label htmlFor={answerId} className={hideInputLabel ? "sr-only" : undefined}>{inputLabel}</label>
      <textarea id={answerId} required minLength={minLength} maxLength={8000} rows={5}
        disabled={busy || !editable || cancelling}
        value={answer} onChange={event => onAnswer(event.target.value)}
        placeholder={placeholder} />
    </div>
    {!cancelling && beforeActions}
    {actionsContainer ? createPortal(actions, actionsContainer) : actions}
  </form>;
}
