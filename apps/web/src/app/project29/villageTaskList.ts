import type { VillageTask } from "./useVillageTasks";

export type VillageTaskStatusFilter = "all" | "active" | "pending" | "returned" | "completed";

export function villageTasksForView(tasks: readonly VillageTask[], mine: boolean): VillageTask[] {
  return tasks.filter(task => mine ? (task.claimed ?? task.status !== "available") : !task.archived);
}

export const villageTaskStatusOptions: readonly { value: VillageTaskStatusFilter; label: string }[] = [
  { value: "all", label: "全部状态" },
  { value: "active", label: "进行中" },
  { value: "pending", label: "待审核" },
  { value: "returned", label: "待修改" },
  { value: "completed", label: "已完成" },
];

export function filterVillageTaskStatus(tasks: readonly VillageTask[], status: VillageTaskStatusFilter): VillageTask[] {
  return tasks.filter(task => status === "all" || task.status === status);
}

const statusPriority = (status: VillageTask["status"]) => status === "available" ? 0 : status === "completed" ? 2 : 1;

export function sortVillageTasks(tasks: readonly VillageTask[], sort: string): VillageTask[] {
  return [...tasks].sort((a, b) => {
    const priority = statusPriority(a.status) - statusPriority(b.status);
    if (priority) return priority;
    if (sort === "duration") return a.minutes - b.minutes;
    if (sort === "reward") return b.experience - a.experience;
    return 0;
  });
}

export function splitTextWithExternalUrls(text: string): Array<{ type: "text" | "link"; value: string; href?: string }> {
  if (!text) return [];
  const parts: Array<{ type: "text" | "link"; value: string; href?: string }> = [];
  let cursor = 0;
  for (const match of text.matchAll(/https?:\/\/[^\s<>"`，。；！？、（）【】]+/gi)) {
    const start = match.index ?? 0;
    const raw = match[0].replace(/[.,;!?:]+$/, "").replace(/\)$/, s => match[0].includes("(") ? s : "");
    if (!/^https?:\/\/[^/\s@]+/i.test(raw)) continue;
    if (start > cursor) parts.push({ type: "text", value: text.slice(cursor, start) });
    parts.push({ type: "link", value: raw, href: raw });
    cursor = start + raw.length;
  }
  if (cursor < text.length) parts.push({ type: "text", value: text.slice(cursor) });
  return parts.length ? parts : [{ type: "text", value: text }];
}

export function handleVillageExternalLinkClick(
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
): void {
  if (
    !rawHref ||
    event?.defaultPrevented ||
    (event?.button ?? 0) !== 0 ||
    event?.metaKey ||
    event?.ctrlKey ||
    event?.shiftKey ||
    event?.altKey ||
    typeof window === "undefined" ||
    !/\b(?:Lark|Feishu)\//i.test(window.navigator?.userAgent ?? "")
  ) {
    return;
  }
  const hostMatch = rawHref.match(/^https?:\/\/([^/?#]+)/i);
  if (!hostMatch) return;
  const host = hostMatch[1].toLowerCase();
  const originMatch = rawHref.match(/^https?:\/\/[^/?#]+/i)?.[0];
  if (window.location?.origin && originMatch && originMatch.toLowerCase() === window.location.origin.toLowerCase()) return;
  const appLink = host === "applink.feishu.cn" || host === "applink.larksuite.com"
    ? rawHref
    : `${host === "larksuite.com" || host.endsWith(".larksuite.com") ? "https://applink.larksuite.com" : "https://applink.feishu.cn"}/client/web_url/open?mode=window&url=${encodeURIComponent(rawHref)}`;
  event?.preventDefault?.();
  window.location.assign(appLink);
}
