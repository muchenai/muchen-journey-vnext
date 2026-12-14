const uuid = /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i;

function downloadName(disposition: string): string {
  const encoded = disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
  let name = disposition.match(/filename="([^"]*)"/i)?.[1] || "学习材料";
  if (encoded) {
    try { name = decodeURIComponent(encoded.trim()); } catch { /* Use a safe fallback. */ }
  }
  return name.replace(/[\\/\u0000-\u001f\u007f]/g, "_").replace(/^\.+/, "").trim().slice(0, 200) || "学习材料";
}

export async function requestVillageMaterial(taskId: string, index: number, signal: AbortSignal): Promise<{ blob: Blob; name: string }> {
  if (!uuid.test(taskId) || !Number.isInteger(index) || index < 0 || index > 99) throw new Error("学习材料参数无效，请重新打开任务。");
  let response: Response;
  try {
    // Keep authentication in the current browser/WebView. Never send a session
    // token in a URL or navigate another browser to this protected endpoint.
    response = await fetch(`/api/learner/village?task=${taskId}&material=${index}`, {
      credentials: "same-origin", cache: "no-store", redirect: "error", signal,
    });
  } catch (error) {
    if (signal.aborted) throw error;
    throw new Error("文件读取失败，请检查网络后重试。");
  }
  if (response.status === 401) throw new Error("登录已失效，请在当前页面重新登录后再下载。");
  if (response.status === 403) throw new Error("当前账号无权下载这份材料。");
  if (response.status === 404) throw new Error("没有找到这份学习材料，请重新打开任务。");
  if (!response.ok) throw new Error("文件读取失败，请稍后重试。");
  const disposition = response.headers.get("Content-Disposition") || "";
  if (!/^attachment(?:;|$)/i.test(disposition)) throw new Error("未收到有效文件，请重新打开任务后重试。");
  let blob: Blob;
  try { blob = await response.blob(); }
  catch (error) {
    if (signal.aborted) throw error;
    throw new Error("文件未完整读取，请重试。");
  }
  if (!blob.size) throw new Error("文件内容为空，请联系任务发布者。");
  return { blob, name: downloadName(disposition) };
}

export function startVillageMaterialDownload(url: string, name: string, parent: HTMLElement): void {
  if (!url.startsWith("blob:")) throw new Error("文件尚未准备好，请重试。");
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = name;
  // A modal dialog makes body siblings inert. Keep the temporary link inside
  // the current dialog; do not open a new window or navigate the task form.
  parent.appendChild(anchor);
  try { anchor.click(); } finally { anchor.remove(); }
}

export function normalizeVillageExternalUrl(value?: string): string {
  const trimmed = value?.trim() ?? "";
  if (!trimmed || /[\\\u0000-\u001f\s]/.test(trimmed) || trimmed.startsWith("/")) return "";
  const candidate = /^https?:\/\//i.test(trimmed)
    ? trimmed
    : /^(?:[a-z\d-]+\.)+[a-z]{2,}(?:[/?#]|$)/i.test(trimmed)
      ? `https://${trimmed}`
      : "";
  if (!candidate) return "";
  try {
    const parsed = new URL(candidate);
    return (parsed.protocol === "https:" || parsed.protocol === "http:") && !parsed.username && !parsed.password
      ? parsed.href
      : "";
  } catch {
    return "";
  }
}

export type VillageBilibiliEmbed = {
  embedUrl: string;
  videoLabel: string;
  page: number;
  bvid?: string;
  aid?: string;
};

const VILLAGE_BILIBILI_HOSTS = new Set([
  "bilibili.com",
  "www.bilibili.com",
  "m.bilibili.com",
  "player.bilibili.com",
  "b23.tv",
]);

export function parseVillageBilibiliEmbed(rawValue?: string): VillageBilibiliEmbed | null {
  const source = normalizeVillageExternalUrl(rawValue);
  if (!source) return null;
  let parsed: URL;
  try {
    parsed = new URL(source);
  } catch {
    return null;
  }
  if (!VILLAGE_BILIBILI_HOSTS.has(parsed.hostname.toLowerCase())) return null;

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

export function splitTextWithExternalUrls(text: string): Array<{ type: "text" | "link"; value: string; href?: string }> {
  const parts: Array<{ type: "text" | "link"; value: string; href?: string }> = [];
  let cursor = 0;
  for (const match of text.matchAll(/https?:\/\/[^\s<>"`，。；！？、（）【】]+/gi)) {
    const start = match.index ?? 0;
    const raw = match[0].replace(/[.,;!?:]+$/, "").replace(/\)$/, s => match[0].includes("(") ? s : "");
    const href = normalizeVillageExternalUrl(raw);
    if (!href) continue;
    if (start > cursor) parts.push({ type: "text", value: text.slice(cursor, start) });
    parts.push({ type: "link", value: raw, href });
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
    /* Let standard anchor navigation proceed if URL parsing fails. */
  }
}
