"use client";

import { useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import type { VillageTask, VillageTaskCommand } from "./useVillageTasks";
import { VillageTaskForm } from "./VillageTaskForm";
import { handleExplorationExternalLinkClick, hasExplorationReferenceFiles, needsExplorationClaim } from "./explorationTaskState";

export function ExplorationLearningActions({ task, busy, hasNext, actionsContainer, onComplete, onContinue }: {
  task: VillageTask;
  busy: boolean;
  hasNext: boolean;
  actionsContainer?: HTMLElement | null;
  onComplete: (checkinConfirmed: boolean) => Promise<boolean>;
  onContinue: () => void;
}) {
  const [confirmed, setConfirmed] = useState(false);
  const [finishing, setFinishing] = useState(false);
  const checkin = task.completionMode === "checkin";
  const referenceFiles = hasExplorationReferenceFiles(task);
  const completed = task.status === "completed";
  const opened = task.openedMaterials ?? [];
  const materialCount = task.materials?.length ?? 0;
  const remaining = task.materials?.filter((_, index) => !opened.includes(index)).length ?? 0;
  const editable = task.status === "available" || task.status === "active" || task.status === "returned";
  const ready = referenceFiles || (checkin || !materialCount ? confirmed : remaining === 0);
  const renderAction = (action: ReactNode) => actionsContainer ? createPortal(action, actionsContainer) : action;
  async function finish() {
    if (busy || finishing || !ready || !editable) return;
    setFinishing(true);
    try { await onComplete(checkin && confirmed); }
    finally { setFinishing(false); }
  }
  if (completed) return <div className="ex-learning-actions ex-learning-completed">
    <strong><span aria-hidden="true">✓</span>{checkin ? "签退及入群已确认" : "本板块学习已完成"}</strong>
    <p>完成记录已保存，可以随时返回查看本板块材料。</p>
    {renderAction(<button type="button" className="module-primary" disabled={busy} onClick={onContinue}>{hasNext ? "进入下一板块 →" : "返回任务目录，查看毕业码 →"}</button>)}
  </div>;
  return <div className="ex-learning-actions">
    {checkin ? <>
      <p className="ex-learning-guidance">请按以上说明完成签退，并加入项目培训群，再勾选下方确认。</p>
      <label className="ex-learning-confirm"><input type="checkbox" checked={confirmed} disabled={busy || finishing || !editable} onChange={event => setConfirmed(event.target.checked)} /><span>我已完成签退，并成功进入项目培训群</span></label>
    </> : referenceFiles ? null : materialCount ? <>
      <div className="ex-learning-progress"><span>材料打开记录</span><strong>{materialCount - remaining}<small> / {materialCount}</small></strong></div>
      <p className="ex-learning-guidance">{remaining ? `还有 ${remaining} 份材料尚未打开，请先逐份查看。` : "本板块材料均已打开。完成学习后，点击下方按钮进入下一板块。"}</p>
      <p className="ex-learning-disclosure">阅读或观看完成后，即可继续下一板块。</p>
    </> : <>
      <p className="ex-learning-guidance">本板块暂未配置附件，请阅读以上任务说明后确认完成。</p>
      <label className="ex-learning-confirm"><input type="checkbox" checked={confirmed} disabled={busy || finishing || !editable} onChange={event => setConfirmed(event.target.checked)} /><span>我已阅读以上说明，确认完成本板块学习</span></label>
    </>}
    {renderAction(<button type="button" className="module-primary ex-learning-complete-button" disabled={busy || finishing || !editable || !ready} onClick={() => void finish()}>{busy || finishing ? "正在保存完成记录…" : checkin ? "确认完成签退及入群 →" : referenceFiles ? "完成任务" : hasNext ? "完成学习，进入下一板块 →" : "完成学习，返回任务目录 →"}</button>)}
    {checkin && !confirmed && <p className="ex-learning-disclosure">确认完成签退及入群后，即可记录本任务完成。</p>}
  </div>;
}

export function ExplorationAssessmentEntry({ url, onStart }: { url?: string; onStart?: () => void }) {
  let href: string | null = null;
  try { const parsed = new URL(url || ""); if (["http:", "https:"].includes(parsed.protocol)) href = parsed.href; } catch { /* An unconfigured test must not produce an invented destination. */ }
  return <div className="ex-assessment-entry"><div><span>培训测试</span><h3>完成测试，再提交测试结果</h3><p>{href ? "测试将在新页面打开。完成后返回这里，填写结果或结果文档链接并提交。" : "测试入口暂未配置，请等待管理员补充实际测试链接。"}</p></div>{href ? <a className="module-primary" href={href} target="_blank" rel="noopener noreferrer" onClick={event => handleExplorationExternalLinkClick(event, href, onStart)}>进入测试 ↗</a> : <span className="ex-assessment-unavailable">测试链接待配置</span>}</div>;
}

export function ExplorationAssessmentActions({ task, answer, busy, savedMessage, beforeActions, hasNext, actionsContainer, onAnswer, onAction, onContinue }: {
  task: VillageTask;
  answer: string;
  busy: boolean;
  savedMessage: string;
  beforeActions: ReactNode;
  hasNext: boolean;
  actionsContainer?: HTMLElement | null;
  onAnswer: (answer: string) => void;
  onAction: (command: VillageTaskCommand) => Promise<boolean>;
  onContinue: () => void;
}) {
  const minimumLength = task.minimumAnswerLength ?? (task.assessmentUrl ? 1 : 40);
  const hasTaskFiles = !!task.taskFiles?.length;
  const previouslySubmitted = task.assessmentProgressionOnSubmit && task.progressionSubmitted;
  const completeOnSubmit = !!task.submitToComplete && !task.assessmentProgressionOnSubmit;
  const resultLabel = hasTaskFiles ? "任务成果或飞书文档链接" : "测试结果或飞书文档链接";
  const renderAction = (action: ReactNode) => actionsContainer ? createPortal(action, actionsContainer) : action;
  if (needsExplorationClaim(task)) return <div className="ex-claim-section"><p>{hasTaskFiles ? "先开始任务并查看任务文件，完成作答后可以提交成果，也可以先保存草稿。" : "完成测试后，可以提交测试结果，也可以先保存草稿。"}</p>{renderAction(<button type="button" className="module-primary" disabled={busy} onClick={() => void onAction("claim")}>{busy ? "正在准备…" : hasTaskFiles ? "开始任务 →" : "填写测试结果 →"}</button>)}</div>;
  return <>
    <VillageTaskForm task={task} answer={answer} busy={busy} savedMessage={savedMessage} beforeActions={beforeActions} minLength={minimumLength} inputLabel={resultLabel} hideInputLabel={hasTaskFiles} placeholder={`直接填写${hasTaskFiles ? "任务成果或作答说明" : "测试结果或简短说明"}，或粘贴飞书文档链接；链接旁可补充说明。${minimumLength > 1 ? `至少 ${minimumLength} 字。` : ""}`} actionsContainer={actionsContainer} completeOnSubmit={completeOnSubmit} allowCancel={false} onAnswer={onAnswer} onAction={onAction} />
    {(previouslySubmitted || task.status === "pending" || task.status === "completed") && <div className="ex-assessment-continue">
      <p>{task.status === "completed" ? "本关已完成，可以继续探索下一板块。"
        : task.status === "returned" ? hasNext ? "成果已退回，可修改后重新提交。下一板块已解锁。" : "成果已退回，可修改后重新提交。毕业前需通过本关审核。"
        : "测试结果已提交，审核期间可以继续下一板块。完成所有已发布任务后，每天北京时间 14:00 起可领取毕业码。"}</p>
      {renderAction(<button type="button" className="module-secondary" disabled={busy} onClick={onContinue}>{hasNext ? "进入下一板块 →" : task.status === "completed" ? "返回任务目录，查看毕业码 →" : "返回任务目录 →"}</button>)}
    </div>}
  </>;
}
