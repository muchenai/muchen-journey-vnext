"use client";

import type { ExplorationTreasures } from "@/lib/exploration-treasures";
import "./explorationGraduationTaskCard.css";

export function GraduationInvitation() {
  return <span className="graduation-invitation">
    <span>领取毕业码后，飞书多维表格助手会推送入项邀请，</span>
    <span>请在<strong>14:10前扫码进群</strong>，<strong>逾期视为放弃培训</strong>。</span>
  </span>;
}

export function ExplorationGraduationTaskCard({ order, treasures, onOpen, loading = false }: {
  order: number;
  treasures?: ExplorationTreasures;
  onOpen: () => void;
  loading?: boolean;
}) {
  const graduation = treasures?.graduation;
  const disabled = loading || graduation?.timeOpen !== true;
  const ready = !disabled && graduation?.status === "READY" && !!graduation.code?.trim();
  const available = !disabled && graduation?.status === "AVAILABLE";
  const migrated = !loading && graduation?.status === "MIGRATED";
  const formalAccount = !loading && graduation?.status === "NOT_REQUIRED";
  const status = loading ? "正在读取" : migrated ? "迁移完成" : formalAccount ? "正式账号" : disabled ? "未开放" : ready ? "已解锁" : available ? "可解锁" : "未解锁";
  const position = Number.isInteger(order) && order > 0 ? order : 1;
  const description = loading ? "正在读取任务完成进度。"
    : migrated ? "历史数据已迁移至公司飞书账号。"
    : formalAccount ? "当前为公司飞书账号，无需使用毕业码。"
    : <GraduationInvitation />;
  const hint = available ? "全部任务均已完成，可以解锁毕业码。"
    : !ready && !migrated && !formalAccount ? graduation?.blockReason : undefined;
  const action = loading ? "正在读取" : migrated || formalAccount ? (disabled ? "无需领取" : "查看账号状态 →") : disabled ? "14:00 开放领取" : ready ? "查看毕业码 →" : available ? "去解锁 →" : "查看规则 →";
  return <button type="button"
     className={`journey-task-card journey-completion-card exploration-graduation-task-card ${ready || migrated || formalAccount ? "journey-task-completed" : available ? "journey-task-active" : "journey-task-pending"}`}
     data-graduation-order={position} data-graduation-status={loading ? "LOADING" : migrated || formalAccount ? graduation?.status : ready ? "READY" : available ? "AVAILABLE" : "LOCKED"}
    title={hint ?? undefined}
    aria-busy={loading || undefined}
    disabled={disabled}
    onClick={event => { event.stopPropagation(); if (!disabled) onOpen(); }}>
    <span className="journey-task-icon exploration-graduation-task-icon" aria-hidden="true"><svg viewBox="0 0 52 52" fill="none">
      <circle cx="26" cy="26" r="24" stroke="currentColor" strokeOpacity=".3" />
      <circle cx="26" cy="26" r="20" stroke="currentColor" strokeOpacity=".15" strokeDasharray="2 4" />
      <path d="m8 21 18-8 18 8-18 8-18-8Z" fill="currentColor" fillOpacity=".13" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
      <path d="M15 25v10c7 5 15 5 22 0V25m7-4v12m-1 0h2v5h-2v-5Z" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
      <path d="m26 17 8 4-8 3-8-3 8-4Z" fill="currentColor" fillOpacity=".4" />
    </svg></span>
    <span className="journey-task-status">{status}</span>
    <span className="journey-task-number">{String(position).padStart(2, "0")}</span>
    <span className="journey-task-title">探索营毕业码{ready && <code className="exploration-graduation-task-code">{graduation.code}</code>}</span>
    <span className="journey-task-description">{description}</span>
    <span className="journey-task-footer"><span>{loading ? "学习进度读取中" : graduation?.totalTasks != null ? `当前任务 ${graduation.completedTasks ?? 0}/${graduation.totalTasks}` : ""}</span><strong>{action}</strong></span>
  </button>;
}
