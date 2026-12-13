import type { ExplorationGraduation } from "@/lib/exploration-treasures";
import type { VillageTask } from "./useVillageTasks";

export function explorationTaskProgress(tasks: Pick<VillageTask, "status">[], graduation?: ExplorationGraduation) {
  if (graduation?.completedTasks != null && graduation.totalTasks != null) {
    return { completed: graduation.completedTasks, total: graduation.totalTasks };
  }
  return { completed: tasks.filter(task => task.status === "completed").length, total: tasks.length };
}

export const explorationStatusLabels: Record<string, string> = {
  available: "进行中",
  active: "进行中",
  locked: "待解锁",
  pending: "待审核",
  returned: "待修改",
  revision: "待修改",
  completed: "已完成",
  unavailable: "暂不可用",
};

export function canOpenExplorationTask(task: { status: string }) {
  return task.status !== "locked" && task.status !== "unavailable";
}

export function hasExplorationReferenceFiles(task: Pick<VillageTask, "completionMode" | "taskFiles">) {
  return task.completionMode === "learning" && !!task.taskFiles?.length;
}

export function needsExplorationClaim(task: Pick<VillageTask, "status" | "claimed" | "assignmentId">) {
  return ["active", "available"].includes(task.status)
    && (task.status === "available" || task.claimed === false || task.assignmentId === null);
}

export function handleExplorationExternalLinkClick(
  event?: {
    defaultPrevented?: boolean;
    button?: number;
    metaKey?: boolean;
    ctrlKey?: boolean;
    shiftKey?: boolean;
    altKey?: boolean;
    preventDefault?: () => void;
  },
  rawHref?: string,
  beforeNavigate?: () => void,
) {
  beforeNavigate?.();
  if (
    !rawHref ||
    event?.defaultPrevented ||
    (event?.button ?? 0) !== 0 ||
    event?.metaKey ||
    event?.ctrlKey ||
    event?.shiftKey ||
    event?.altKey ||
    typeof window === "undefined"
  ) {
    return;
  }
  if (!/\b(?:Lark|Feishu)\//i.test(window.navigator?.userAgent ?? "")) return;
  try {
    const parsed = new URL(rawHref);
    if ((parsed.protocol !== "https:" && parsed.protocol !== "http:") || parsed.username || parsed.password) return;
    const host = parsed.hostname.toLowerCase();
    if (window.location?.origin && parsed.origin === window.location.origin) return;
    const appLink = host === "applink.feishu.cn" || host === "applink.larksuite.com"
      ? parsed.href
      : `${host === "larksuite.com" || host.endsWith(".larksuite.com") ? "https://applink.larksuite.com" : "https://applink.feishu.cn"}/client/web_url/open?mode=window&url=${encodeURIComponent(parsed.href)}`;
    event?.preventDefault?.();
    window.location.assign(appLink);
  } catch {
    /* Fall back to standard anchor navigation. */
  }
}
