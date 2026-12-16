
export const academyMaterialNames = {
  link: "链接", document: "文档", image: "图片", video: "视频",
} as const;

export type AcademyMedia = {
  id: string;
  kind: "video" | "image" | "document" | "link";
  title: string;
  taskTitle?: string;
  taskXp?: number;
  name?: string;
  url: string;
  assetId?: string;
  size?: number;
  mime?: string;
  durationSeconds?: number;
};

export type AcademyWatchSnapshot = {
  watchedSeconds: number;
  studySeconds?: number;
  positionSeconds: number;
  durationSeconds: number;
  completed: boolean;
  manualStatus?: "completed" | "learning" | "not_started";
  updatedAt: string | null;
};

export function academyWatchPreview(saved: AcademyWatchSnapshot, frontier: number, positionSeconds: number): AcademyWatchSnapshot {
  // A replacement video can have a different duration. Only newly covered seconds count toward study time.
  const preview = { ...saved, watchedSeconds: frontier, positionSeconds };
  if (saved.studySeconds != null) preview.studySeconds = saved.studySeconds + Math.max(0, frontier - saved.watchedSeconds);
  return preview;
}

type VideoCoverage = Pick<AcademyWatchSnapshot, "watchedSeconds" | "durationSeconds" | "completed" | "manualStatus">;

function watchedFraction(watch: VideoCoverage | undefined) {
  if (!watch || watch.manualStatus === "not_started") return 0;
  if (watch.completed) return 1;
  if (!(watch.durationSeconds > 0) || !Number.isFinite(watch.watchedSeconds)) return 0;
  // Only a confirmed completion gives a video its final fraction.
  return Math.max(0, Math.min(0.999, watch.watchedSeconds / watch.durationSeconds));
}

export function academyVideoProgressPercent(watch: VideoCoverage) {
  return Math.floor(100 * watchedFraction(watch) + 1e-9);
}

export function academyMaterialProgressPercent(
  materials: readonly AcademyMedia[],
  openedMaterialIds: readonly string[],
  videoProgressById: Readonly<Record<string, VideoCoverage>>,
) {
  if (!materials.length) return 0;
  const opened = new Set(openedMaterialIds);
  const learnedUnits = materials.reduce((total, material) => {
    if (material.kind !== "video") return total + Number(opened.has(material.id));
    return total + watchedFraction(videoProgressById[material.id]);
  }, 0);
  return Math.floor(100 * learnedUnits / materials.length + 1e-9);
}

export type BilibiliEmbed = {
  embedUrl: string;
  videoLabel: string;
  page: number;
  bvid?: string;
  aid?: string;
};

const BILIBILI_HOSTS = new Set([
  "bilibili.com",
  "www.bilibili.com",
  "m.bilibili.com",
  "player.bilibili.com",
  "b23.tv",
]);

export function parseBilibiliEmbed(rawValue?: string): BilibiliEmbed | null {
  const source = academyMediaSource(rawValue);
  if (!source) return null;
  let parsed: URL;
  try {
    parsed = new URL(source);
  } catch {
    return null;
  }
  const host = parsed.hostname.toLowerCase();
  if (!BILIBILI_HOSTS.has(host)) return null;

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

export function academyMediaSource(value?: string) {
  const trimmed = value?.trim();
  if (!trimmed || /[\\\u0000-\u001f\s]/.test(trimmed)) return undefined;
  if (trimmed.startsWith("/")) return /^\/api\/learner\/course-assets\/[a-f\d-]{36}$/i.test(trimmed) ? trimmed : undefined;
  const candidate = /^https?:\/\//i.test(trimmed)
    ? trimmed
    : /^(?:[a-z\d-]+\.)+[a-z]{2,}(?:[/?#]|$)/i.test(trimmed)
      ? `https://${trimmed}`
      : "";
  if (!candidate) return undefined;
  try {
    const url = new URL(candidate);
    return ["https:", "http:"].includes(url.protocol) && !url.username && !url.password ? url.href : undefined;
  } catch {
    return undefined;
  }
}

export type ExternalAnchorClickEvent = {
  defaultPrevented?: boolean;
  button?: number;
  metaKey?: boolean;
  ctrlKey?: boolean;
  shiftKey?: boolean;
  altKey?: boolean;
  preventDefault?: () => void;
};

export function feishuClientOpenUrl(rawHref?: string): string | null {
  if (!rawHref) return null;
  try {
    const parsed = new URL(rawHref);
    if ((parsed.protocol !== "https:" && parsed.protocol !== "http:") || parsed.username || parsed.password) {
      return null;
    }
    const host = parsed.hostname.toLowerCase();
    if (host === "applink.feishu.cn" || host === "applink.larksuite.com") {
      return parsed.href;
    }
    if (typeof window !== "undefined" && window.location?.origin && parsed.origin === window.location.origin) {
      return null;
    }
    const appLinkHost = host === "larksuite.com" || host.endsWith(".larksuite.com")
      ? "https://applink.larksuite.com"
      : "https://applink.feishu.cn";
    return `${appLinkHost}/client/web_url/open?mode=window&url=${encodeURIComponent(parsed.href)}`;
  } catch {
    return null;
  }
}

export function handleExternalAnchorClick(
  event?: ExternalAnchorClickEvent,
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
  const appLink = feishuClientOpenUrl(rawHref);
  if (!appLink) return;
  event?.preventDefault?.();
  window.location.assign(appLink);
}

export function openExternalUrl(rawHref?: string): boolean {
  if (!rawHref || typeof window === "undefined") return false;
  if (/\b(?:Lark|Feishu)\//i.test(window.navigator?.userAgent ?? "")) {
    const appLink = feishuClientOpenUrl(rawHref);
    if (appLink) {
      window.location.assign(appLink);
      return true;
    }
  }
  const opened = window.open(rawHref, "_blank", "noopener,noreferrer");
  if (!opened) {
    window.location.assign(rawHref);
  }
  return true;
}
