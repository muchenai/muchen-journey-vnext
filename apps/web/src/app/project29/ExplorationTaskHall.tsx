"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { ExplorationTaskBackground, ExplorationTaskBack, ExplorationTaskPanel, ExplorationTaskProgress, explorationTaskNumber } from "./ExplorationTaskList";
import { ExplorationLearningMaterial } from "./ExplorationLearningMaterial";
import { ExplorationLearningActions, ExplorationAssessmentActions, ExplorationAssessmentEntry } from "./ExplorationLearningActions";
import type { ExplorationTreasures } from "@/lib/exploration-treasures";
import { useGraduationWindow } from "./useGraduationWindow";
import { isVillageTaskClaimed, type VillageTask, type VillageTaskCommand } from "./useVillageTasks";
import { canOpenExplorationTask, explorationTaskProgress, explorationStatusLabels, handleExplorationExternalLinkClick, hasExplorationReferenceFiles, needsExplorationClaim } from "./explorationTaskState";
import "./explorationTaskHall.css";
import "./explorationTaskDetail.css";

export type ExplorationLayout = "cards" | "list" | "path";
type StatusFilter = "all" | "locked" | "active" | "pending" | "returned" | "completed";
const layouts: { id: ExplorationLayout; letter: string; title: string; description: string }[] = [
  { id: "cards", letter: "A", title: "卡片大厅", description: "浏览任务，随时开始" },
  { id: "list", letter: "B", title: "学习清单", description: "一目了然，专注推进" },
  { id: "path", letter: "C", title: "成长航线", description: "看见全貌，自由探索" },
];

function failureMessage(value: unknown, fallback: string) {
  if (typeof value === "string") return value;
  if (value && typeof value === "object" && "message" in value && typeof value.message === "string") return value.message;
  return fallback;
}
const noTreasures = (): ExplorationTreasures => ({ total: 4, count: 0, items: [], pendingDrops: [] });
const completesOnSubmit = (task: VillageTask) => !!task.submitToComplete && !task.assessmentProgressionOnSubmit;
function assessmentHref(value?: string) {
  try { const url = new URL(value || ""); return ["http:", "https:"].includes(url.protocol) ? url.href : null; }
  catch { return null; }
}

export function useExplorationTasks(enabled = true) {
  const [tasks, setTasks] = useState<VillageTask[]>([]);
  const [loading, setLoading] = useState(enabled);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [snapshot, setTreasures] = useState<ExplorationTreasures>(noTreasures);
  const writing = useRef(false);
  const generation = useRef(0);
  const currentTasks = useRef(tasks);
  const writingFinished = useRef<Promise<void>>(Promise.resolve());
  const releaseWriting = useRef<(() => void) | null>(null);
  const learningQueue = useRef<Promise<unknown>>(Promise.resolve());
  const materialRequests = useRef(new Map<string, Promise<VillageTask | null>>());
  const refreshInFlight = useRef<Promise<VillageTask[] | undefined> | null>(null);
  const refresh = useCallback(() => {
    if (!enabled || writing.current) return Promise.resolve(undefined);
    if (refreshInFlight.current) return refreshInFlight.current;
    const revision = ++generation.current;
    const operation = (async () => {
      try {
        const response = await fetch("/api/learner/exploration", { cache: "no-store" });
        const result = await response.json();
        if (!response.ok) throw new Error(failureMessage(result.error, "探索任务暂时无法读取，请重试。"));
        if (revision !== generation.current) return;
        currentTasks.current = Array.isArray(result.items) ? result.items : [];
        setTasks(currentTasks.current);
        setTreasures(result.treasures ?? noTreasures());
        setError("");
        return currentTasks.current;
      } catch (error) {
        if (revision === generation.current) setError(error instanceof Error ? error.message : "探索任务暂时无法读取。");
      } finally { if (revision === generation.current) setLoading(false); }
    })().finally(() => { if (refreshInFlight.current === operation) refreshInFlight.current = null; });
    refreshInFlight.current = operation;
    return operation;
  }, [enabled]);
  useEffect(() => {
    if (!enabled) return;
    void refresh();
    const check = () => { if (!document.hidden) void refresh(); };
    const timer = window.setInterval(check, 5000);
    window.addEventListener("focus", check);
    document.addEventListener("visibilitychange", check);
    return () => { ++generation.current; refreshInFlight.current = null; clearInterval(timer); window.removeEventListener("focus", check); document.removeEventListener("visibilitychange", check); };
  }, [enabled, refresh]);

  const graduation = snapshot.graduation;
  const timeOpen = useGraduationWindow(graduation, refresh);
  const treasures = graduation?.timeOpen && !timeOpen
    ? { ...snapshot, graduation: { ...graduation, timeOpen: false, code: null } }
    : snapshot;

  function beginWriting() {
    writing.current = true;
    refreshInFlight.current = null;
    writingFinished.current = new Promise(resolve => { releaseWriting.current = resolve; });
    ++generation.current; setBusy(true); setError("");
  }
  function finishWriting() {
    writing.current = false; setBusy(false);
    const release = releaseWriting.current; releaseWriting.current = null; release?.();
  }
  function replaceTask(updated: VillageTask) {
    currentTasks.current = currentTasks.current.map(row => row.id === updated.id ? updated : row);
    setTasks(currentTasks.current);
  }

  async function mutate(task: VillageTask, command: VillageTaskCommand, answer: string) {
    if (command === "cancel") {
      setError("探索营任务接取后不能取消。");
      return null;
    }
    if (!enabled || writing.current || !canOpenExplorationTask(task)) return null;
    const current = currentTasks.current.find(row => row.id === task.id) ?? task;
    if (command === "submit" && (current.versionId !== task.versionId || !["active", "returned"].includes(current.status) || needsExplorationClaim(current))) return null;
    beginWriting();
    try {
      const key = crypto.randomUUID();
      const response = await fetch("/api/learner/exploration", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ command, taskId: task.id, versionId: task.versionId, revision: task.revision, key, answer }) });
      const result = await response.json();
      if (!response.ok) throw new Error(failureMessage(result.error, "操作未完成，请重试。"));
      const updated = (result.data ?? result) as VillageTask;
      if (!updated.id) throw new Error("任务状态未能更新，请刷新后重试。");
      replaceTask(updated);
      return updated;
    } catch (error) { setError(error instanceof Error ? error.message : "操作未完成，请重试。"); return null; }
    finally { finishWriting(); }
  }
  async function acknowledgeTreasure(id: string) {
    if (!enabled || writing.current) return false;
    beginWriting();
    try {
      const response = await fetch("/api/learner/exploration", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ command: "ackTreasure", id, key: crypto.randomUUID() }) });
      const result = await response.json();
      if (!response.ok) throw new Error(failureMessage(result.error, "宝藏已保留，暂时无法更新展示状态，请重试。"));
      if (!result.treasures || !Array.isArray(result.treasures.items) || !Array.isArray(result.treasures.pendingDrops)) throw new Error("暂未确认宝藏状态，请重试。");
      setTreasures(result.treasures);
      return true;
    } catch (error) { setError(error instanceof Error ? error.message : "宝藏状态更新失败，请重试。"); return false; }
    finally { finishWriting(); }
  }
  async function unlockGraduation() {
    if (!enabled || writing.current || !timeOpen || graduation?.status !== "AVAILABLE") return false;
    beginWriting();
    try {
      const response = await fetch("/api/learner/exploration", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ command: "unlockGraduation", key: crypto.randomUUID() }) });
      const result = await response.json();
      if (!response.ok) throw new Error(failureMessage(result.error, "毕业码暂时无法解锁，请重试。"));
      if (!Array.isArray(result.treasures?.items) || !Array.isArray(result.treasures?.pendingDrops) || result.treasures.graduation?.timeOpen !== true || result.treasures.graduation.status !== "READY" || typeof result.treasures.graduation.code !== "string" || !result.treasures.graduation.code.trim()) throw new Error("暂未确认毕业码，请重试解锁。");
      setTreasures(result.treasures);
      return true;
    } catch (error) { setError(error instanceof Error ? error.message : "毕业码解锁失败，请重试。"); return false; }
    finally { finishWriting(); }
  }
  function learningCommand(task: VillageTask, command: "readMaterial" | "completeLearning", extra: { index?: number; checkinConfirmed?: boolean } = {}): Promise<VillageTask | null> {
    const operation = learningQueue.current.catch(() => {}).then(async () => {
      while (writing.current) await writingFinished.current;
      if (!enabled) return null;
      const latest = currentTasks.current.find(row => row.id === task.id) ?? task;
      if (latest.versionId !== task.versionId || !canOpenExplorationTask(latest)) return null;
      if (latest.status === "completed" || (command === "readMaterial" && latest.openedMaterials?.includes(extra.index!))) return latest;
      beginWriting();
      try {
        const response = await fetch("/api/learner/exploration", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ command, taskId: latest.id, versionId: latest.versionId, revision: latest.revision, key: crypto.randomUUID(), ...extra }) });
        const result = await response.json();
        if (!response.ok) throw new Error(failureMessage(result.error, command === "readMaterial" ? "材料打开记录暂未保存，请重试。" : "任务暂未完成，请重试。"));
        const updated = (result.data ?? result) as VillageTask;
        if (updated.id !== task.id) throw new Error("任务状态未能更新，请刷新后重试。");
        replaceTask(updated);
        if (command === "completeLearning") {
          try {
            const collectionResponse = await fetch("/api/learner/exploration?treasures=1", { cache: "no-store" });
            const collection = await collectionResponse.json();
            if (collectionResponse.ok && collection.treasures) setTreasures(collection.treasures);
          } catch { /* The completed task stays saved; the next catalog refresh restores the collection. */ }
        }
        return updated;
      } catch (failure) { setError(failure instanceof Error ? failure.message : "任务操作未完成，请重试。"); return null; }
      finally { finishWriting(); }
    });
    learningQueue.current = operation;
    return operation;
  }
  function readMaterial(task: VillageTask, index: number) {
    const requestId = `${task.id}:${task.versionId}:${index}`;
    const pending = materialRequests.current.get(requestId);
    if (pending) return pending;
    const operation = learningCommand(task, "readMaterial", { index }).finally(() => { materialRequests.current.delete(requestId); });
    materialRequests.current.set(requestId, operation);
    return operation;
  }
  const completeLearning = (task: VillageTask, checkinConfirmed = false) => learningCommand(task, "completeLearning", { checkinConfirmed });
  return { tasks, loading, error, busy, refresh, mutate, readMaterial, completeLearning, treasures, acknowledgeTreasure, unlockGraduation };
}

function TaskSymbol({ index = 0 }: { index?: number }) {
  return <span className={`ex-task-symbol ex-task-symbol-${index % 3}`} aria-hidden="true"><svg viewBox="0 0 32 32" fill="none"><path d="M8 5h12l5 5v17H8V5Z" stroke="currentColor" strokeWidth="1.5" /><path d="M20 5v6h5M12 15h9M12 19h9M12 23h6" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" /></svg></span>;
}
function TaskStatus({ task }: { task: VillageTask }) {
  const label = explorationStatusLabels[task.status] ?? "待解锁";
  return <span className="ex-status" data-status={task.status}><i />{label}</span>;
}
function actionLabel(task: VillageTask) {
  if (task.status === "locked") return "等待上一任务提交";
  if (task.status === "unavailable") return "暂不可用";
  return task.status === "available" ? "查看并接取" : task.status === "active" ? "继续任务" : task.status === "returned" ? "修改并重交" : task.status === "pending" ? "查看提交" : "查看成果";
}

export function ExplorationTaskHall({ identity, searchQuery = "", initialTaskId, initialVariant = "cards", initialTab = "all", scope, onScopeChange, onTaskCountChange, onClearSearch,
  detailOnly = false, panelDecoration, backDecoration, sharedExploration, onTaskClose, onTaskBlocked, onNextTask, openFeedback = false, suspended = false, continuationReady = true, onTransitionBusyChange }: {
  identity?: string;
  searchQuery?: string;
  initialTaskId?: string;
  initialVariant?: ExplorationLayout;
  initialTab?: "all" | "mine";
  scope?: "all" | "mine";
  onScopeChange?: (scope: "all" | "mine") => void;
  onTaskCountChange?: (count: number) => void;
  onClearSearch?: () => void;
  detailOnly?: boolean;
  panelDecoration?: ReactNode;
  backDecoration?: ReactNode;
  sharedExploration?: ReturnType<typeof useExplorationTasks>;
  onTaskClose?: () => void;
  onTaskBlocked?: () => void;
  onNextTask?: (id: string) => void;
  openFeedback?: boolean;
  suspended?: boolean;
  continuationReady?: boolean;
  onTransitionBusyChange?: (busy: boolean) => void;
}) {
  const standaloneExploration = useExplorationTasks(!sharedExploration);
  const exploration = sharedExploration ?? standaloneExploration;
  const { tasks } = exploration;
  const [layout, setLayout] = useState<ExplorationLayout>(initialVariant);
  const [tab, setTab] = useState<"all" | "mine">(initialTab);
  const currentTab = scope ?? tab;
  const [filter, setFilter] = useState<StatusFilter>("all");
  const [query, setQuery] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(initialTaskId ?? null);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [notice, setNotice] = useState("");
  const [savedTaskId, setSavedTaskId] = useState<string | null>(null);
  const [advancing, setAdvancing] = useState(false);
  const [continuation, setContinuation] = useState<{ task: VillageTask } | null>(null);
  useLayoutEffect(() => {
    onTransitionBusyChange?.(advancing);
    return () => { onTransitionBusyChange?.(false); };
  }, [advancing, onTransitionBusyChange]);
  const taskBusy = exploration.busy || advancing || suspended;
  const canCloseTask = !taskBusy;
  const dialog = useRef<HTMLDialogElement>(null);
  const feedback = useRef<HTMLElement>(null);
  const [actionsContainer, setActionsContainer] = useState<HTMLDivElement | null>(null);
  const selectedIndex = tasks.findIndex(task => task.id === selectedId);
  const selectedTask = tasks[selectedIndex];
  const selected = selectedTask && canOpenExplorationTask(selectedTask) ? selectedTask : null;
  const feedbackAvailable = !!selected?.feedback;
  const dialogReady = !!selected && !suspended;
  const selectedMode = selected?.completionMode ?? "assessment";
  const requirementText = new Set(selected?.requirements?.map(item => item.trim()));
  if (selected?.description?.trim()) requirementText.add(selected.description.trim());
  const additionalCriteria = selected?.criteria?.filter(item => !requirementText.has(item.trim())) ?? [];
  const selectedAssessmentHref = selectedMode === "assessment" ? assessmentHref(selected?.assessmentUrl) : null;
  const referenceFiles = !!selected && hasExplorationReferenceFiles(selected);
  const previousTestHref = referenceFiles ? assessmentHref(selected?.assessmentUrl) : null;
  const taskFileCount = selectedMode === "assessment" || referenceFiles ? selected?.taskFiles?.length ?? 0 : 0;
  const publishedRequirement = selected?.description?.trim() ? selected.description : "";
  const requirementSteps = selected?.requirements?.length ? selected.requirements : selected ? [
    referenceFiles ? "可查看任务文件，点击「完成任务」即可继续。"
      : selectedMode === "learning" ? "阅读本板块材料与说明，完成学习后确认并进入下一板块。"
      : selectedMode === "checkin" ? "完成签退并进入项目培训群后，勾选确认。"
      : completesOnSubmit(selected) ? "填写作答内容或飞书文档链接，提交后即完成本任务。"
      : taskFileCount ? "完成任务文件中的题目，并提交任务成果或结果文档链接供审核。"
      : "完成测试，并提交测试结果或结果文档链接供审核。",
  ] : [];
  const hasUnreadMaterial = selected?.materials?.some((_, index) => !selected.openedMaterials?.includes(index));
  const jumpSection = referenceFiles && selected?.status !== "completed" ? "ex-detail-files"
    : selected && selected.status !== "completed" && selectedMode !== "assessment" && hasUnreadMaterial
    ? "ex-detail-learning" : selected && taskFileCount && needsExplorationClaim(selected) ? "ex-detail-files" : "ex-detail-submit";
  function jumpToTask() {
    const section = dialog.current?.querySelector<HTMLElement>(`#${jumpSection}`);
    section?.focus({ preventScroll: true });
    section?.scrollIntoView({ block: "start" });
  }
  const selectedIdRef = useRef(selectedId);
  useLayoutEffect(() => { selectedIdRef.current = selectedId; }, [selectedId]);
  const orderedTasks = [...tasks].sort((left, right) => (left.order ?? Number.MAX_SAFE_INTEGER) - (right.order ?? Number.MAX_SAFE_INTEGER));
  const followingTask = selected ? orderedTasks[orderedTasks.findIndex(task => task.id === selected.id) + 1] : undefined;
  const { completed, total } = explorationTaskProgress(tasks, exploration.treasures?.graduation);
  const mine = tasks.filter(isVillageTaskClaimed);
  const inProgress = tasks.filter(task => ["active", "returned"].includes(task.status));
  const pending = tasks.filter(task => task.status === "pending").length;
  const progress = total ? Math.round(completed / total * 100) : 0;
  const nextTask = inProgress.find(task => !task.progressionSubmitted) ?? tasks.find(task => task.status === "available") ?? inProgress[0] ?? tasks.find(canOpenExplorationTask);
  const allCompleted = total > 0 && completed === total;
  const search = `${searchQuery} ${query}`.trim().toLowerCase();
  const visible = tasks.filter(task => (currentTab !== "mine" || isVillageTaskClaimed(task)) && (filter === "all" || task.status === filter) && (!search || `${task.title} ${task.description}`.toLowerCase().includes(search)));

  useEffect(() => { const timer = window.setTimeout(() => setLayout(initialVariant), 0); return () => clearTimeout(timer); }, [initialVariant]);
  useEffect(() => { const timer = window.setTimeout(() => { setTab(initialTab); setFilter("all"); }, 0); return () => clearTimeout(timer); }, [initialTab]);
  useEffect(() => { const timer = window.setTimeout(() => setFilter("all"), 0); return () => clearTimeout(timer); }, [scope]);
  useEffect(() => { onTaskCountChange?.(mine.length); }, [mine.length, onTaskCountChange]);
  useEffect(() => {
    if (!initialTaskId || selectedIdRef.current === initialTaskId) return;
    selectedIdRef.current = initialTaskId;
    setContinuation(null);
    setSelectedId(initialTaskId);
  }, [initialTaskId]);
  useEffect(() => {
    if (!selectedTask || canOpenExplorationTask(selectedTask)) return;
    const timer = window.setTimeout(() => {
      selectedIdRef.current = null;
      setSelectedId(null);
      onTaskBlocked?.();
      onTaskClose?.();
    }, 0);
    return () => clearTimeout(timer);
  }, [selectedTask?.id, selectedTask?.status, onTaskBlocked, onTaskClose]);
  useEffect(() => {
    const element = dialog.current;
    if (selected && !suspended && dialogReady && element && !element.open) element.showModal();
    if ((!selected || suspended || !dialogReady) && element?.open) element.close();
  }, [selected?.id, suspended, dialogReady]);
  useEffect(() => {
    const page = dialog.current;
    if (!page) return;
    page.scrollTop = 0;
    const panel = page.querySelector<HTMLElement>(".ex-detail-scroll");
    if (panel) panel.scrollTop = 0;
    const intro = page.querySelector<HTMLElement>(".extd-intro");
    if (intro) intro.scrollTop = 0;
  }, [selected?.id]);
  useEffect(() => {
    if (!openFeedback || !dialogReady || selected?.id !== initialTaskId || !feedbackAvailable) return;
    feedback.current?.scrollIntoView({ block: "center" });
    feedback.current?.focus({ preventScroll: true });
  }, [openFeedback, dialogReady, selected?.id, selected?.feedback?.at, initialTaskId, feedbackAvailable]);

  function changeLayout(next: ExplorationLayout) {
    setLayout(next);
    const url = new URL(window.location.href);
    url.searchParams.set("variant", next);
    window.history.replaceState(null, "", url);
  }
  function openTask(task: VillageTask) { if (canOpenExplorationTask(task)) { setContinuation(null); selectedIdRef.current = task.id; setSelectedId(task.id); setNotice(""); setSavedTaskId(null); } }
  function changeTab(next: "all" | "mine") { setTab(next); onScopeChange?.(next); setFilter("all"); }
  const closeTask = useCallback(() => { if (canCloseTask) { selectedIdRef.current = null; setContinuation(null); setSelectedId(null); setNotice(""); onTaskClose?.(); } }, [canCloseTask, onTaskClose]);
  const continueAfter = useCallback((task: VillageTask, latestTasks = tasks) => {
    if (suspended) return;
    const ordered = [...latestTasks].sort((left, right) => (left.order ?? Number.MAX_SAFE_INTEGER) - (right.order ?? Number.MAX_SAFE_INTEGER));
    const next = ordered[ordered.findIndex(row => row.id === task.id) + 1];
    if (next && !canOpenExplorationTask(next)) { setNotice("需要提交上一任务"); return; }
    if (next) {
      selectedIdRef.current = next.id; setSelectedId(next.id); setNotice(""); setSavedTaskId(null);
      onNextTask?.(next.id);
    } else closeTask();
  }, [tasks, suspended, closeTask, onNextTask]);
  async function continueAfterReceipt(task: VillageTask) {
    if (!task.assessmentProgressionOnSubmit || !task.progressionSubmitted || !followingTask || canOpenExplorationTask(followingTask)) {
      continueAfter(task);
      return;
    }
    if (taskBusy) return;
    setAdvancing(true);
    try {
      const catalog = await exploration.refresh();
      if (selectedIdRef.current !== task.id) return;
      if (catalog) continueAfter(task, catalog);
      else setNotice("作答已收到，暂时无法读取下一板块，请重试。");
    } finally { setAdvancing(false); }
  }
  useEffect(() => {
    if (!continuation) return;
    const obsolete = selectedIdRef.current !== continuation.task.id || selected?.id !== continuation.task.id || selected.versionId !== continuation.task.versionId;
    if (!obsolete && (advancing || exploration.busy || suspended || !continuationReady)) return;
    // Defer the state transition until after the current dialog commit. A change
    // to the selected task or treasure presentation cancels this transition.
    const timer = window.setTimeout(() => {
      setContinuation(null);
      if (obsolete || selectedIdRef.current !== continuation.task.id) return;
      continueAfter(continuation.task);
    }, 0);
    return () => clearTimeout(timer);
  }, [continuation, selected?.id, selected?.versionId, advancing, exploration.busy, suspended, continuationReady, continueAfter]);
  async function finishLearning(task: VillageTask, checkinConfirmed: boolean) {
    if (taskBusy) return false;
    setAdvancing(true);
    try {
      const updated = await exploration.completeLearning(task, checkinConfirmed);
      if (!updated) return false;
      const latestTasks = await exploration.refresh();
      if (selectedIdRef.current === task.id) {
        if (latestTasks) setContinuation({ task: updated });
        else setNotice("完成记录已保存，任务状态暂未刷新，请稍后重试。");
      }
      return true;
    } finally { setAdvancing(false); }
  }
  async function act(task: VillageTask, command: VillageTaskCommand) {
    if (taskBusy || command === "cancel" || !canOpenExplorationTask(task)) return false;
    setAdvancing(true);
    try {
      const updated = await exploration.mutate(task, command, answers[task.id] ?? task.answer ?? "");
      if (!updated) return false;
      if (command === "claim") setNotice(completesOnSubmit(task) ? "任务已接取。阅读材料并填写成果，提交后即完成。" : "任务已接取。阅读材料后，完成任务并提交审核。");
      if (command === "draft") { setNotice("草稿保存成功"); setSavedTaskId(task.id); }
      if (command === "submit") { setNotice(updated.status === "completed" ? "成果已提交，任务已完成。" : "提交成功。审核结果会在任务详情中显示。"); setSavedTaskId(null); }
      if (command === "submit") await exploration.refresh();
      return true;
    } finally { setAdvancing(false); }
  }
  const answer = selected ? answers[selected.id] ?? selected.answer ?? "" : "";
  const savedMessage = selected && savedTaskId === selected.id ? "草稿保存成功" : "";
  function updateAnswer(value: string) {
    if (!selected) return;
    setAnswers(previous => ({ ...previous, [selected.id]: value }));
    setSavedTaskId(null);
  }

  return <section className={detailOnly ? "exploration-task-dialog-host" : "exploration-task-hall"} aria-label={detailOnly ? "探索任务操作" : "探索营任务大厅"} data-layout={layout}>
    {!detailOnly && <>
    <header className="ex-heading"><div><span className="ex-eyebrow">YOUR FIRST CHAPTER AT MUCHEN</span><h1>探索营</h1><p>从理解沐晨开始，找到自己的位置。</p></div><div className="ex-layout-picker" role="group" aria-label="探索营版式预览"><span>版式预览</span>{layouts.map(item => <button type="button" key={item.id} aria-pressed={layout === item.id} onClick={() => changeLayout(item.id)} title={item.description}><b>{item.letter}</b>{item.title}</button>)}</div></header>

    <section className="ex-welcome-grid" aria-label="探索营学习概览">
      <div className="ex-hero"><div className="ex-hero-copy"><span className="ex-eyebrow">EXPLORE · LEARN · BELONG</span><h2>每一次探索，<br />都让你更靠近沐晨。</h2><p>选择一份任务，阅读材料、留下思考，<br />让理解成为行动的起点。</p><button className="ex-primary" type="button" disabled={!nextTask || exploration.loading} onClick={() => nextTask && openTask(nextTask)}>{allCompleted ? "回顾我的探索" : inProgress.length ? "继续我的探索" : "开始第一份任务"}<span aria-hidden="true">↗</span></button></div><div className="ex-orbit" aria-hidden="true"><i /><i /><i /><span className="ex-orbit-star">✦</span><div className="ex-orbit-core"><span>MUCHEN</span><strong>JOURNEY</strong><small>你的下一种可能</small></div><span className="ex-orbit-dot" /><span className="ex-orbit-label">A BRIGHTER YOU</span></div></div>
      <div className="ex-progress-card"><div className="ex-progress-heading"><span>我的探索进度</span><strong>{completed}<small> / {total}</small></strong></div><div className="ex-progress-track" role="progressbar" aria-label="探索任务完成进度" aria-valuenow={completed} aria-valuemin={0} aria-valuemax={total || 1}><span style={{ width: `${progress}%` }} /></div><p>阅读任务学完即可完成。作答提交后可继续下一关，人工审核通过后本关计为完成。</p><div className="ex-progress-numbers"><div><strong>{inProgress.length}</strong><span>进行中</span></div><div><strong>{pending}</strong><span>待审核</span></div><div><strong>{completed}</strong><span>已完成</span></div></div><div className="ex-process"><span>打开学习</span><i>→</i><span>完成全部已发布任务</span><i>→</i><span>14:00 起领取毕业码</span></div></div>
    </section>

    <section className="ex-catalog" aria-labelledby="ex-catalog-title">
      <div className="ex-catalog-heading"><div className="ex-tabs" role="tablist" aria-label="探索任务范围"><button type="button" role="tab" aria-selected={currentTab === "all"} onClick={() => changeTab("all")}>全部任务 <span>{tasks.length}</span></button><button type="button" role="tab" aria-selected={currentTab === "mine"} onClick={() => changeTab("mine")}>我的任务 <span>{mine.length}</span></button></div><button type="button" className="eotl-refresh" onClick={() => void exploration.refresh()} disabled={exploration.busy}>刷新任务</button></div>
      <div className="ex-filter-row"><div className="ex-status-filters" role="group" aria-label="探索任务状态筛选">{([['all', '全部状态'], ['locked', '待解锁'], ['active', '进行中'], ['pending', '待审核'], ['returned', '待修改'], ['completed', '已完成']] as const).map(([value, label]) => <button type="button" key={value} aria-pressed={filter === value} onClick={() => setFilter(value)}>{label}</button>)}</div><label className="ex-search"><span aria-hidden="true">⌕</span><input type="search" aria-label="搜索探索任务" value={query} onChange={event => setQuery(event.target.value)} placeholder="搜索任务名称或介绍" /></label></div>
      <div className="ex-list-heading"><h2 id="ex-catalog-title">{currentTab === "mine" ? "继续你的学习旅程" : layout === "path" ? "探索顺序，由你决定" : layout === "list" ? "把每一份理解，写进清单" : "为你的第一程，准备好了"}</h2><span>{visible.length} 个任务{layout === "path" ? " · 按顺序解锁任务" : " · 按后台排序排列"}</span></div>

      {exploration.error && <div className="ex-error" role="alert"><span>{exploration.error}</span><button type="button" onClick={() => void exploration.refresh()}>重新读取</button></div>}
      {exploration.loading ? <div className="ex-empty" role="status"><span className="ex-loading-ring" /><h3>正在准备你的探索任务…</h3><p>很快就能开始新的学习。</p></div> : !visible.length ? <div className="ex-empty"><TaskSymbol /><h3>{tasks.length ? "暂时没有符合条件的任务" : "新的探索，正在准备中"}</h3><p>{tasks.length ? "试试其他状态，或调整搜索关键词。" : "任务发布后，会在这里与你见面。"}</p>{tasks.length > 0 && <button className="ex-secondary" type="button" onClick={() => { setFilter("all"); setQuery(""); changeTab("all"); onClearSearch?.(); }}>查看全部任务</button>}</div> : <div className={`ex-task-collection ex-task-collection-${layout}`}>
        {visible.map((task, index) => <article className="ex-task-card" key={task.id} data-status={task.status}>
          <div className="ex-card-top"><span className="ex-task-order">{explorationTaskNumber(task, tasks.indexOf(task) + 1)}</span><TaskStatus task={task} /></div>
          <div className="ex-card-content"><TaskSymbol index={index} /><div className="ex-card-copy"><h3><button type="button" disabled={!canOpenExplorationTask(task)} onClick={() => openTask(task)}>{task.title}</button></h3><p>{task.description}</p></div></div>
          <div className="ex-card-meta"><span>{completesOnSubmit(task) ? "提交即完成" : task.review || "人工审核"}</span><span>{task.materials?.length || 0} 份学习材料</span></div>
          <div className="ex-card-footer"><span>{task.status === "completed" ? "这一站，已留下你的足迹" : task.status === "pending" ? "你的成果已送达审核人" : task.status === "returned" ? "收到反馈，准备更好的答案" : task.mentor ? `${task.mentor} · 任务发布人` : "每一步探索，都算数"}</span><button type="button" className="ex-task-action" disabled={!canOpenExplorationTask(task)} onClick={() => openTask(task)}>{actionLabel(task)} <span aria-hidden="true">→</span></button></div>
        </article>)}
      </div>}
      <footer className="ex-catalog-footer"><span>MUCHEN JOURNEY</span><p>成长不止一条路线，每一步探索，都算数。</p><span>EXPLORE YOUR NEXT POSSIBILITY</span></footer>
    </section>

    </>}
    <dialog ref={dialog} className="exploration-task-modal exploration-task-dialog exploration-task-page"
      aria-labelledby="ex-task-detail-title" onCancel={event => { if (!canCloseTask) event.preventDefault(); else closeTask(); }}>
      {selected && <div className="extd-shell exploration-original-task-list journey-scaled-canvas">
        <ExplorationTaskBackground />
        <ExplorationTaskBack label="返回任务列表" onBack={closeTask} disabled={!canCloseTask} decoration={backDecoration} />
        <aside className="extd-intro eotl-next" aria-label="当前任务与学习进度">
          <div className="extd-intro-body">
            <p className="eotl-greeting">你好，{identity || "新同学"} · 你的成长航线</p>
            <h1 className="extd-title" id="ex-task-detail-title"><span className="extd-station">本站 - {explorationTaskNumber(selected, selectedIndex + 1)}</span>{selected.title}</h1>
            <p className="extd-intro-requirement">{publishedRequirement || requirementSteps.join("\n")}</p>
            <button type="button" className="eotl-continue" aria-controls={jumpSection} onClick={jumpToTask}>
              {selected.status === "completed" ? "查看完成记录" : referenceFiles ? "查看任务文件" : selected.status === "pending" || selected.progressionSubmitted ? "查看提交记录" : "继续任务"}<span aria-hidden="true">→</span>
            </button>
            <ExplorationTaskProgress completed={completed} total={total} />
          </div>
        </aside>
        <ExplorationTaskPanel className="extd-panel" labelledBy="ex-task-detail-title" decoration={panelDecoration}>
          <div className="extd-content ex-detail-scroll" role="region" aria-label="任务详情内容，可向下滚动" tabIndex={0}>
            <section className="ex-detail-section" aria-labelledby="ex-detail-requirements-title">
              <h2 id="ex-detail-requirements-title"><span aria-hidden="true">01</span>任务要求</h2>
              {publishedRequirement
                ? <p className="extd-requirement-text">{publishedRequirement}</p>
                : <ol>{requirementSteps.map((item, index) => <li key={index}>{item}</li>)}</ol>}
              {additionalCriteria.length > 0 && <div className="ex-criteria"><strong>完成标准</strong>
                {additionalCriteria.map((item, index) => <p key={index}>✓ {item}</p>)}</div>}
            </section>
            <section className="ex-detail-section" id="ex-detail-learning" aria-labelledby="ex-detail-materials-title" tabIndex={-1}>
              <h2 id="ex-detail-materials-title"><span aria-hidden="true">02</span>学习材料 <small>{selected.materials?.length ?? 0} 份</small></h2>
              {selected.materials?.length ? <ul className="ex-materials">
                {selected.materials.map((material, index) => <ExplorationLearningMaterial key={`${selected.id}:${selected.versionId}:${index}:${material.name}`}
                  taskId={selected.id} index={index} material={material} opened={selected.openedMaterials?.includes(index)}
                  onOpened={selectedMode !== "assessment" && selected.status !== "completed" ? () => exploration.readMaterial(selected, index) : undefined} />)}
              </ul> : <p className="extd-empty">{selectedMode === "checkin" ? "本任务暂未配置二维码，请按任务要求完成签退及入群。" : "本任务暂无学习材料。"}</p>}
            </section>
            <section className="ex-detail-section ex-task-files-section" id="ex-detail-files" aria-labelledby="ex-detail-files-title" tabIndex={-1}>
              <h2 id="ex-detail-files-title"><span aria-hidden="true">03</span>任务文件 <small>{taskFileCount} 份</small></h2>
              {taskFileCount > 0 ? !referenceFiles && needsExplorationClaim(selected)
                ? <div className="ex-claim-section"><button type="button" className="module-primary" disabled={taskBusy}
                    onClick={() => void act(selected, "claim")}>{taskBusy ? "正在准备…" : "开始任务，查看任务文件 →"}</button></div>
                : <ul className="ex-materials">{selected.taskFiles?.map((material, index) =>
                    <ExplorationLearningMaterial key={`${selected.id}:${selected.versionId}:task:${index}:${material.name}`}
                      taskId={selected.id} index={index} material={material} group="task" previewMedia={!referenceFiles} />)}</ul>
                : !selectedAssessmentHref && <p className="extd-empty">本任务暂无任务文件。</p>}
              {previousTestHref && <a href={previousTestHref} target="_blank" rel="noopener noreferrer" onClick={event => handleExplorationExternalLinkClick(event, previousTestHref)}>查看原测试链接 ↗</a>}
              {selectedMode === "assessment" && selectedAssessmentHref && <ExplorationAssessmentEntry url={selected.assessmentUrl} onStart={needsExplorationClaim(selected) ? () => { void act(selected, "claim"); } : undefined} />}
            </section>
            <section className="ex-detail-section ex-submit-section" id="ex-detail-submit" aria-labelledby="ex-detail-submit-title" tabIndex={-1}>
              <h2 id="ex-detail-submit-title"><span aria-hidden="true">04</span>{referenceFiles ? "完成任务" : "提交任务"}</h2>
              <div className="ex-detail-meta"><TaskStatus task={selected} /><span>
                {selectedMode === "learning" ? "阅读学习" : selectedMode === "checkin" ? "培训签退" : completesOnSubmit(selected) ? "提交即完成" : selected.review || "人工审核"}
              </span></div>
              {selected.feedback && <section ref={feedback} className="ex-review-feedback" tabIndex={-1} aria-label={selected.feedback.source === "SUBMISSION" ? "成果提交记录" : "任务反馈"} data-decision={selected.feedback.decision}><strong>{referenceFiles ? "历史任务记录" : selected.feedback.source === "SUBMISSION" ? selected.assessmentProgressionOnSubmit && selected.status !== "completed" ? "历史成果已提交" : "成果已提交 · 任务已完成" : ["PASS", "APPROVE"].includes(selected.feedback.decision) ? "审核通过 · 这一步完成了" : "审核反馈 · 期待你的进一步完善"}</strong><p>{selected.feedback.text}</p><time>{new Date(selected.feedback.at).toLocaleString("zh-CN")}</time></section>}
              {selectedMode === "assessment" ? <ExplorationAssessmentActions key={`${selected.id}:${selected.status}`} task={selected} answer={answer}
                    busy={taskBusy} savedMessage={savedMessage} actionsContainer={actionsContainer} hasNext={!!followingTask}
                    onContinue={() => void continueAfterReceipt(selected)} onAnswer={updateAnswer}
                    beforeActions={null} onAction={command => act(selected, command)} />
                : <ExplorationLearningActions key={`${selected.id}:${selectedMode}`} task={selected} busy={taskBusy}
                    actionsContainer={actionsContainer} hasNext={!!followingTask}
                    onComplete={confirmed => finishLearning(selected, confirmed)} onContinue={() => continueAfter(selected)} />}
            </section>
          </div>
          <footer className="ex-detail-footer">
            {notice && notice !== "草稿保存成功" && <p className="ex-detail-notice" role="status">{notice}</p>}
            {exploration.error && <p className="ex-detail-error" role="alert">{exploration.error}</p>}
            <div ref={setActionsContainer} className="extd-actions ex-detail-actions" />
          </footer>
        </ExplorationTaskPanel>
      </div>}
    </dialog>
  </section>;
}
