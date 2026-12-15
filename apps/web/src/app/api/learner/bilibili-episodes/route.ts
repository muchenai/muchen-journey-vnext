import { NextRequest, NextResponse } from "next/server";
import { SESSION_COOKIE, STAFF_SESSION_COOKIE } from "@/lib/auth/cookies";

export const dynamic = "force-dynamic";

export type BilibiliEpisodeItem = {
  index: number;
  page: number;
  bvid: string;
  aid: string;
  cid: string;
  title: string;
  durationSeconds: number;
};

type EpisodePayload = {
  title: string;
  mode: "single" | "pages" | "season";
  episodes: BilibiliEpisodeItem[];
};

const CACHE_TTL_MS = 10 * 60 * 1000;
const BUVID_TTL_MS = 6 * 60 * 60 * 1000;
const MAX_CACHE_ENTRIES = 200;
const BROWSER_UA =
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36";

const episodeCache = new Map<string, { expiresAt: number; payload: EpisodePayload }>();
let cachedBuvidCookie: { value: string; expiresAt: number; fromSpi: boolean } | null = null;

function hasValidSession(request: NextRequest): boolean {
  if (request.cookies.get(SESSION_COOKIE)?.value || request.cookies.get(STAFF_SESSION_COOKIE)?.value) {
    return true;
  }
  return process.env.APP_ENV === "local" && process.env.ALLOW_FIXTURE_IDENTITY === "true";
}

function sanitizeDigits(raw: unknown): string {
  const text = String(raw ?? "").trim();
  return /^[1-9]\d{0,15}$/.test(text) ? text : "";
}

function sanitizeBvid(raw: unknown): string {
  const text = String(raw ?? "").trim();
  return /^BV[0-9A-Za-z]{10}$/.test(text) ? text : "";
}

function generateUuidUpper(): string {
  if (typeof globalThis.crypto?.randomUUID === "function") {
    return globalThis.crypto.randomUUID().toUpperCase();
  }
  const hex = () => Math.floor((1 + Math.random()) * 0x10000).toString(16).slice(1).toUpperCase();
  return `${hex()}${hex()}-${hex()}-4${hex().slice(1)}-8${hex().slice(1)}-${hex()}${hex()}${hex()}`;
}

function syntheticBuvidCookie(): string {
  const now = Date.now();
  if (cachedBuvidCookie && cachedBuvidCookie.expiresAt > now) {
    return cachedBuvidCookie.value;
  }
  const value = `buvid3=${generateUuidUpper()}infoc; b_nut=${Math.floor(now / 1000)}`;
  cachedBuvidCookie = { value, expiresAt: now + BUVID_TTL_MS, fromSpi: false };
  return value;
}

async function refreshSpiBuvidCookie(): Promise<string> {
  const now = Date.now();
  if (cachedBuvidCookie && cachedBuvidCookie.fromSpi && cachedBuvidCookie.expiresAt > now) {
    return cachedBuvidCookie.value;
  }
  try {
    const res = await fetch("https://api.bilibili.com/x/frontend/finger/spi", {
      method: "GET",
      redirect: "error",
      headers: {
        "Accept": "application/json",
        "Referer": "https://www.bilibili.com/",
        "User-Agent": BROWSER_UA,
      },
      signal: AbortSignal.timeout(3500),
    });
    if (res.ok) {
      const body = await res.json();
      const b3 = typeof body?.data?.b_3 === "string" ? body.data.b_3.trim() : "";
      const b4 = typeof body?.data?.b_4 === "string" ? body.data.b_4.trim() : "";
      if (b3 && /^[A-Za-z0-9._-]+$/.test(b3)) {
        const parts = [`buvid3=${b3}`, `b_nut=${Math.floor(now / 1000)}`];
        if (b4 && /^[A-Za-z0-9._=-]+$/.test(b4)) {
          parts.push(`buvid4=${b4}`);
        }
        const value = parts.join("; ");
        cachedBuvidCookie = { value, expiresAt: now + BUVID_TTL_MS, fromSpi: true };
        return value;
      }
    }
  } catch {
    /* Fall back to synthetic buvid3 cookie if spi endpoint is unreachable. */
  }
  return syntheticBuvidCookie();
}

function buildReferer(bvid: string, aid: string): string {
  if (bvid) return `https://www.bilibili.com/video/${bvid}/`;
  if (aid) return `https://www.bilibili.com/video/av${aid}/`;
  return "https://www.bilibili.com/";
}

function extractPayloadFromViewObject(
  data: Record<string, unknown>,
  fallbackBvid: string,
  fallbackAid: string,
): EpisodePayload | null {
  const canonicalBvid = sanitizeBvid(data.bvid) || fallbackBvid;
  const canonicalAid = sanitizeDigits(data.aid) || fallbackAid;
  const videoTitle = String(data.title ?? "").trim().slice(0, 200);
  const rawPages = Array.isArray(data.pages) ? data.pages : [];
  const ugcSeason = data.ugc_season && typeof data.ugc_season === "object"
    ? (data.ugc_season as { sections?: unknown[] })
    : null;

  let mode: EpisodePayload["mode"] = "single";
  let episodes: BilibiliEpisodeItem[] = [];

  if (rawPages.length > 1) {
    mode = "pages";
    episodes = rawPages.slice(0, 300).map((item: unknown, idx: number) => {
      const row = (item && typeof item === "object" ? item : {}) as Record<string, unknown>;
      const pageNo = Number.isInteger(row.page) && Number(row.page) > 0 ? Number(row.page) : idx + 1;
      return {
        index: idx + 1,
        page: pageNo,
        bvid: canonicalBvid,
        aid: canonicalAid,
        cid: sanitizeDigits(row.cid),
        title: String(row.part ?? "").trim().slice(0, 200) || `第 ${pageNo} 集`,
        durationSeconds: Math.max(0, Math.floor(Number(row.duration) || 0)),
      };
    });
  } else if (Array.isArray(ugcSeason?.sections)) {
    const seasonRaw: Array<Record<string, unknown>> = [];
    for (const rawSec of ugcSeason.sections) {
      const sec = (rawSec && typeof rawSec === "object" ? rawSec : null) as { episodes?: unknown[] } | null;
      if (Array.isArray(sec?.episodes)) {
        for (const ep of sec.episodes) {
          if (ep && typeof ep === "object") seasonRaw.push(ep as Record<string, unknown>);
        }
      }
    }
    if (seasonRaw.length > 1) {
      mode = "season";
      episodes = seasonRaw.slice(0, 300).flatMap((ep, idx) => {
        const epBvid = sanitizeBvid(ep.bvid);
        const epAid = sanitizeDigits(ep.aid);
        if (!epBvid && !epAid) return [];
        const arc = ep.arc && typeof ep.arc === "object" ? (ep.arc as Record<string, unknown>) : null;
        const pageObj = ep.page && typeof ep.page === "object" ? (ep.page as Record<string, unknown>) : null;
        return [{
          index: idx + 1,
          page: 1,
          bvid: epBvid,
          aid: epAid,
          cid: sanitizeDigits(ep.cid),
          title: String(ep.title ?? "").trim().slice(0, 200) || `第 ${idx + 1} 集`,
          durationSeconds: Math.max(0, Math.floor(Number(arc?.duration ?? pageObj?.duration) || 0)),
        }];
      });
    }
  }

  if (!episodes.length && rawPages.length === 1) {
    const first = (rawPages[0] && typeof rawPages[0] === "object" ? rawPages[0] : {}) as Record<string, unknown>;
    episodes = [{
      index: 1,
      page: 1,
      bvid: canonicalBvid,
      aid: canonicalAid,
      cid: sanitizeDigits(first.cid),
      title: String(first.part ?? videoTitle).trim().slice(0, 200) || "第 1 集",
      durationSeconds: Math.max(0, Math.floor(Number(first.duration) || 0)),
    }];
  }

  return episodes.length > 0 ? { title: videoTitle, mode, episodes } : null;
}

function extractPayloadFromPagelist(
  list: unknown[],
  bvid: string,
  aid: string,
): EpisodePayload | null {
  if (!Array.isArray(list) || list.length === 0) return null;
  const episodes: BilibiliEpisodeItem[] = list.slice(0, 300).map((item: unknown, idx: number) => {
    const row = (item && typeof item === "object" ? item : {}) as Record<string, unknown>;
    const pageNo = Number.isInteger(row.page) && Number(row.page) > 0 ? Number(row.page) : idx + 1;
    return {
      index: idx + 1,
      page: pageNo,
      bvid,
      aid,
      cid: sanitizeDigits(row.cid),
      title: String(row.part ?? "").trim().slice(0, 200) || `第 ${pageNo} 集`,
      durationSeconds: Math.max(0, Math.floor(Number(row.duration) || 0)),
    };
  });
  return {
    title: episodes[0]?.title ?? "",
    mode: episodes.length > 1 ? "pages" : "single",
    episodes,
  };
}

function extractInitialStateVideoData(html: string): Record<string, unknown> | null {
  const marker = "window.__INITIAL_STATE__=";
  const start = html.indexOf(marker);
  if (start < 0) return null;
  const jsonStart = html.indexOf("{", start + marker.length);
  if (jsonStart < 0) return null;
  let depth = 0;
  let inString = false;
  let escaped = false;
  const limit = Math.min(html.length, jsonStart + 1_500_000);
  for (let i = jsonStart; i < limit; i++) {
    const ch = html[i];
    if (inString) {
      if (escaped) escaped = false;
      else if (ch === "\\") escaped = true;
      else if (ch === "\"") inString = false;
      continue;
    }
    if (ch === "\"") {
      inString = true;
    } else if (ch === "{") {
      depth++;
    } else if (ch === "}") {
      depth--;
      if (depth === 0) {
        try {
          const parsed = JSON.parse(html.slice(jsonStart, i + 1));
          if (parsed?.videoData && typeof parsed.videoData === "object") {
            return parsed.videoData as Record<string, unknown>;
          }
        } catch {
          return null;
        }
        return null;
      }
    }
  }
  return null;
}

async function fetchJsonEndpoint(url: string, referer: string, cookie: string): Promise<unknown | null> {
  try {
    const res = await fetch(url, {
      method: "GET",
      redirect: "error",
      headers: {
        "Accept": "application/json",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Cookie": cookie,
        "Referer": referer,
        "User-Agent": BROWSER_UA,
      },
      signal: AbortSignal.timeout(5000),
    });
    if (!res.ok) return null;
    return await res.json();
  } catch {
    return null;
  }
}

async function fetchVideoHtmlPayload(bvid: string, aid: string, referer: string, cookie: string): Promise<EpisodePayload | null> {
  const videoPath = bvid ? bvid : `av${aid}`;
  try {
    const res = await fetch(`https://www.bilibili.com/video/${encodeURIComponent(videoPath)}/`, {
      method: "GET",
      redirect: "follow",
      headers: {
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Cookie": cookie,
        "Referer": "https://www.bilibili.com/",
        "User-Agent": BROWSER_UA,
      },
      signal: AbortSignal.timeout(5500),
    });
    if (!res.ok) return null;
    if (res.url) {
      const finalHost = new URL(res.url).hostname.toLowerCase();
      if (finalHost !== "bilibili.com" && !finalHost.endsWith(".bilibili.com")) {
        return null;
      }
    }
    const html = await res.text();
    const videoData = extractInitialStateVideoData(html);
    if (!videoData) return null;
    return extractPayloadFromViewObject(videoData, bvid, aid);
  } catch {
    void referer;
    return null;
  }
}

async function resolveBilibiliEpisodes(bvid: string, aid: string): Promise<EpisodePayload | null> {
  const query = bvid ? `bvid=${encodeURIComponent(bvid)}` : `aid=${encodeURIComponent(aid)}`;
  const referer = buildReferer(bvid, aid);

  // Tier 1: view API with synthetic/cached buvid3 + Referer + full browser User-Agent (1 request in normal path)
  const initialCookie = syntheticBuvidCookie();
  const viewBody1 = (await fetchJsonEndpoint(
    `https://api.bilibili.com/x/web-interface/view?${query}`,
    referer,
    initialCookie,
  )) as { code?: number; data?: Record<string, unknown> } | null;
  if (viewBody1?.code === 0 && viewBody1.data && typeof viewBody1.data === "object") {
    const parsed = extractPayloadFromViewObject(viewBody1.data, bvid, aid);
    if (parsed) return parsed;
  }

  // Tier 2: acquire official spi buvid3/buvid4 cookie for cloud-datacenter IPs and query view/detail + pagelist
  const spiCookie = await refreshSpiBuvidCookie();

  const detailBody = (await fetchJsonEndpoint(
    `https://api.bilibili.com/x/web-interface/view/detail?${query}`,
    referer,
    spiCookie,
  )) as { code?: number; data?: { View?: Record<string, unknown> } } | null;
  if (detailBody?.code === 0 && detailBody.data?.View && typeof detailBody.data.View === "object") {
    const parsed = extractPayloadFromViewObject(detailBody.data.View, bvid, aid);
    if (parsed) return parsed;
  }

  // Tier 3: lightweight embedded-player pagelist endpoint (exempt from view WBI risk-control on multi-P courses)
  let singlePageFallback: EpisodePayload | null = null;
  const pagelistBody = (await fetchJsonEndpoint(
    `https://api.bilibili.com/x/player/pagelist?${query}`,
    referer,
    spiCookie,
  )) as { code?: number; data?: unknown[] } | null;
  if (pagelistBody?.code === 0 && Array.isArray(pagelistBody.data)) {
    const parsed = extractPayloadFromPagelist(pagelistBody.data, bvid, aid);
    if (parsed && parsed.episodes.length > 1) return parsed;
    if (parsed) singlePageFallback = parsed;
  }

  // Tier 4: SSR video page window.__INITIAL_STATE__ (recovers ugc_season episodes even if JSON APIs return -352/-412)
  const htmlPayload = await fetchVideoHtmlPayload(bvid, aid, referer, spiCookie);
  if (htmlPayload) return htmlPayload;

  return singlePageFallback;
}

async function resolveViaInternalApi(request: NextRequest, bvid: string, aid: string): Promise<EpisodePayload | null> {
  const baseUrl = process.env.API_INTERNAL_URL?.trim();
  if (!baseUrl) return null;
  const learnerTok = request.cookies.get(SESSION_COOKIE)?.value;
  const staffTok = request.cookies.get(STAFF_SESSION_COOKIE)?.value;
  const cookieHeader = learnerTok
    ? `${SESSION_COOKIE}=${learnerTok}`
    : staffTok
      ? `${STAFF_SESSION_COOKIE}=${staffTok}`
      : "";
  const scope = learnerTok ? "learner" : "staff";
  const query = bvid ? `bvid=${encodeURIComponent(bvid)}` : `aid=${encodeURIComponent(aid)}`;
  try {
    const res = await fetch(new URL(`/api/v1/internal/bilibili-episodes?${query}`, baseUrl), {
      method: "GET",
      cache: "no-store",
      headers: {
        "Accept": "application/json",
        "X-Journey-Session-Scope": scope,
        ...(cookieHeader ? { "Cookie": cookieHeader } : {}),
      },
      signal: AbortSignal.timeout(9000),
    });
    if (!res.ok) return null;
    const envelope = (await res.json()) as { data?: EpisodePayload } | null;
    const data = envelope?.data;
    if (data && Array.isArray(data.episodes) && data.episodes.length > 0) {
      return data;
    }
  } catch {
    /* Return null if internal API fallback is unavailable. */
  }
  return null;
}

export async function GET(request: NextRequest) {
  if (!hasValidSession(request)) {
    return NextResponse.json(
      { error: "登录已失效，请重新登录。" },
      { status: 401, headers: { "Cache-Control": "private, no-store" } },
    );
  }

  const bvid = sanitizeBvid(request.nextUrl.searchParams.get("bvid"));
  const aid = !bvid ? sanitizeDigits(request.nextUrl.searchParams.get("aid")) : "";
  if (!bvid && !aid) {
    return NextResponse.json(
      { error: "无效的课程视频标识。" },
      { status: 400, headers: { "Cache-Control": "private, no-store" } },
    );
  }

  const cacheKey = bvid ? `bvid:${bvid}` : `aid:${aid}`;
  const now = Date.now();
  const cached = episodeCache.get(cacheKey);
  if (cached && cached.expiresAt > now) {
    return NextResponse.json(cached.payload, {
      headers: { "Cache-Control": "private, no-store" },
    });
  }

  const resolved = (await resolveBilibiliEpisodes(bvid, aid)) ?? (await resolveViaInternalApi(request, bvid, aid));
  if (!resolved) {
    // Never cache empty upstream failures so transient cloud-IP rate limits self-heal on next load.
    return NextResponse.json(
      { title: "", mode: "single", episodes: [] } satisfies EpisodePayload,
      { headers: { "Cache-Control": "private, no-store" } },
    );
  }

  if (episodeCache.size >= MAX_CACHE_ENTRIES) {
    const oldestKey = episodeCache.keys().next().value;
    if (oldestKey) episodeCache.delete(oldestKey);
  }
  episodeCache.set(cacheKey, { expiresAt: now + CACHE_TTL_MS, payload: resolved });
  return NextResponse.json(resolved, {
    headers: { "Cache-Control": "private, no-store" },
  });
}
