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
const MAX_CACHE_ENTRIES = 200;
const episodeCache = new Map<string, { expiresAt: number; payload: EpisodePayload }>();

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

  const query = bvid ? `bvid=${encodeURIComponent(bvid)}` : `aid=${encodeURIComponent(aid)}`;
  try {
    const upstream = await fetch(`https://api.bilibili.com/x/web-interface/view?${query}`, {
      method: "GET",
      redirect: "error",
      headers: {
        "Accept": "application/json",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
      },
      signal: AbortSignal.timeout(6000),
    });
    if (!upstream.ok) {
      return NextResponse.json(
        { title: "", mode: "single", episodes: [] } satisfies EpisodePayload,
        { headers: { "Cache-Control": "private, no-store" } },
      );
    }
    const body = await upstream.json();
    const data = body?.code === 0 && body?.data && typeof body.data === "object" ? body.data : null;
    if (!data) {
      return NextResponse.json(
        { title: "", mode: "single", episodes: [] } satisfies EpisodePayload,
        { headers: { "Cache-Control": "private, no-store" } },
      );
    }

    const canonicalBvid = sanitizeBvid(data.bvid) || bvid;
    const canonicalAid = sanitizeDigits(data.aid) || aid;
    const videoTitle = String(data.title ?? "").trim().slice(0, 200);
    const rawPages = Array.isArray(data.pages) ? data.pages : [];

    let mode: EpisodePayload["mode"] = "single";
    let episodes: BilibiliEpisodeItem[] = [];

    if (rawPages.length > 1) {
      mode = "pages";
      episodes = rawPages.slice(0, 300).map((item: Record<string, unknown>, idx: number) => {
        const pageNo = Number.isInteger(item.page) && Number(item.page) > 0 ? Number(item.page) : idx + 1;
        return {
          index: idx + 1,
          page: pageNo,
          bvid: canonicalBvid,
          aid: canonicalAid,
          cid: sanitizeDigits(item.cid),
          title: String(item.part ?? "").trim().slice(0, 200) || `第 ${pageNo} 集`,
          durationSeconds: Math.max(0, Math.floor(Number(item.duration) || 0)),
        };
      });
    } else if (Array.isArray(data.ugc_season?.sections)) {
      const seasonRaw: Array<Record<string, unknown>> = [];
      for (const sec of data.ugc_season.sections) {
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
          return [{
            index: idx + 1,
            page: 1,
            bvid: epBvid,
            aid: epAid,
            cid: sanitizeDigits(ep.cid),
            title: String(ep.title ?? "").trim().slice(0, 200) || `第 ${idx + 1} 集`,
            durationSeconds: Math.max(0, Math.floor(Number(arc?.duration) || 0)),
          }];
        });
      }
    }

    if (!episodes.length && rawPages.length === 1) {
      const first = rawPages[0] as Record<string, unknown>;
      episodes = [{
        index: 1,
        page: 1,
        bvid: canonicalBvid,
        aid: canonicalAid,
        cid: sanitizeDigits(first?.cid),
        title: String(first?.part ?? videoTitle).trim().slice(0, 200) || "第 1 集",
        durationSeconds: Math.max(0, Math.floor(Number(first?.duration) || 0)),
      }];
    }

    const payload: EpisodePayload = { title: videoTitle, mode, episodes };
    if (episodeCache.size >= MAX_CACHE_ENTRIES) {
      const oldestKey = episodeCache.keys().next().value;
      if (oldestKey) episodeCache.delete(oldestKey);
    }
    episodeCache.set(cacheKey, { expiresAt: now + CACHE_TTL_MS, payload });
    return NextResponse.json(payload, {
      headers: { "Cache-Control": "private, no-store" },
    });
  } catch {
    return NextResponse.json(
      { title: "", mode: "single", episodes: [] } satisfies EpisodePayload,
      { headers: { "Cache-Control": "private, no-store" } },
    );
  }
}
