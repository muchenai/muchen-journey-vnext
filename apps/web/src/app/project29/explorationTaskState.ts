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

export type ExplorationBilibiliEmbed = {
  embedUrl: string;
  videoLabel: string;
  page: number;
  bvid?: string;
  aid?: string;
};

const EXPLORATION_BILIBILI_HOSTS = new Set([
  "bilibili.com",
  "www.bilibili.com",
  "m.bilibili.com",
  "player.bilibili.com",
  "b23.tv",
]);

export function parseExplorationBilibiliEmbed(rawValue?: string | null): ExplorationBilibiliEmbed | null {
  const trimmed = rawValue?.trim() ?? "";
  if (!trimmed || /[\\\u0000-\u001f\s]/.test(trimmed) || trimmed.startsWith("/")) return null;
  let parsed: URL;
  try {
    parsed = new URL(/^https?:\/\//i.test(trimmed) ? trimmed : `https://${trimmed}`);
  } catch {
    return null;
  }
  if (!["https:", "http:"].includes(parsed.protocol) || parsed.username || parsed.password) return null;
  if (!EXPLORATION_BILIBILI_HOSTS.has(parsed.hostname.toLowerCase())) return null;

  const queryBvid = parsed.searchParams.get("bvid")?.trim() ?? "";
  const pathBvid = parsed.pathname.match(/(?:^|\/)(?:video\/)?(BV[0-9A-Za-z]{10})(?:\/|$)/)?.[1] ?? "";
  const bvid = /^BV[0-9A-Za-z]{10}$/.test(queryBvid) ? queryBvid : pathBvid;

  const queryAid = parsed.searchParams.get("aid")?.trim() ?? "";
  const pathAid = parsed.pathname.match(/(?:^|\/)(?:video\/)?av([1-9]\d{0,15})(?:\/|$)/i)?.[1] ?? "";
  const aid = !bvid ? (/^[1-9]\d{0,15}$/.test(queryAid) ? queryAid : pathAid) : "";
  if (!bvid && !aid) return null;

  const rawPage = (parsed.searchParams.get("p") ?? parsed.searchParams.get("page") ?? "1").trim();
  const page = /^[1-9]\d{0,3}$/.test(rawPage) ? Number(rawPage) : 1;
  const rawCid = parsed.searchParams.get("cid")?.trim() ?? "";
  const cid = /^[1-9]\d{0,15}$/.test(rawCid) ? rawCid : "";
  const rawStart = parsed.searchParams.get("t")?.trim() ?? "";
  const startSeconds = /^\d{1,6}(?:\.\d+)?$/.test(rawStart) && Number(rawStart) > 0 ? rawStart : "";

  const params = new URLSearchParams();
  if (bvid) params.set("bvid", bvid);
  else params.set("aid", aid);
  if (cid) params.set("cid", cid);
  params.set("page", String(page));
  if (startSeconds) params.set("t", startSeconds);
  params.set("high_quality", "1");
  params.set("danmaku", "0");
  params.set("autoplay", "0");

  const baseLabel = bvid || `av${aid}`;
  return {
    embedUrl: `https://player.bilibili.com/player.html?${params.toString()}`,
    videoLabel: page > 1 ? `${baseLabel} · P${page}` : baseLabel,
    page,
    ...(bvid ? { bvid } : {}),
    ...(aid ? { aid } : {}),
  };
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
