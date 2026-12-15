"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import * as learningMedia from "@/lib/academy-learning-media";
import type { BilibiliEmbed } from "@/lib/academy-learning-media";

type Target = {scope: "academy" | "village" | "legacy"; courseId: string; revision: number; materialId: string};
type Reading = {id: string; started: Promise<void>; stopping: boolean; sending: boolean; left: boolean};
type Snapshot = {active: boolean; seconds: number};

type BilibiliEpisode = {
  index: number;
  page: number;
  bvid: string;
  aid: string;
  cid: string;
  title: string;
  durationSeconds: number;
};

const MAX_EMBED_IDLE_MS = 45 * 60 * 1000;
const HEARTBEAT_INTERVAL_MS = 15 * 1000;

const FALLBACK_BILIBILI_HOSTS = new Set([
  "bilibili.com",
  "www.bilibili.com",
  "m.bilibili.com",
  "player.bilibili.com",
  "b23.tv",
]);

function fallbackParseBilibiliEmbed(rawValue?: string): BilibiliEmbed | null {
  const trimmed = rawValue?.trim();
  if (!trimmed || /[\\\u0000-\u001f\s]/.test(trimmed) || trimmed.startsWith("/")) return null;
  const candidate = /^https?:\/\//i.test(trimmed)
    ? trimmed
    : /^(?:[a-z\d-]+\.)+[a-z]{2,}(?:[/?#]|$)/i.test(trimmed)
      ? `https://${trimmed}`
      : "";
  if (!candidate) return null;
  let parsed: URL;
  try {
    parsed = new URL(candidate);
  } catch {
    return null;
  }
  if (!["https:", "http:"].includes(parsed.protocol) || parsed.username || parsed.password) return null;
  if (!FALLBACK_BILIBILI_HOSTS.has(parsed.hostname.toLowerCase())) return null;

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

export function resolveBilibiliEmbed(rawValue?: string): BilibiliEmbed | null {
  const parser = learningMedia?.parseBilibiliEmbed ?? fallbackParseBilibiliEmbed;
  return parser(rawValue);
}

export function studyDuration(seconds: number) {
  const total = Math.max(0, Math.floor(seconds || 0));
  return total >= 3600 ? `${Math.floor(total/3600)} 小时 ${Math.floor(total%3600/60)} 分钟`
    : total >= 60 ? `${Math.floor(total/60)} 分 ${total%60} 秒` : `${total} 秒`;
}

function episodeClock(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds || 0));
  if (!total) return "";
  const hrs = Math.floor(total / 3600);
  const mins = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  const pad = (n: number) => String(n).padStart(2, "0");
  return hrs > 0 ? `${hrs}:${pad(mins)}:${pad(secs)}` : `${pad(mins)}:${pad(secs)}`;
}

function buildEpisodeEmbedUrl(episode: BilibiliEpisode, autoplay = true): string {
  const params = new URLSearchParams();
  if (episode.bvid) params.set("bvid", episode.bvid);
  else if (episode.aid) params.set("aid", episode.aid);
  if (episode.cid) params.set("cid", episode.cid);
  params.set("page", String(episode.page || 1));
  params.set("high_quality", "1");
  params.set("danmaku", "0");
  params.set("autoplay", autoplay ? "1" : "0");
  return `https://player.bilibili.com/player.html?${params.toString()}`;
}

function buildFallbackPageEmbedUrl(base: BilibiliEmbed, page: number, autoplay = true): string {
  const params = new URLSearchParams();
  if (base.bvid) params.set("bvid", base.bvid);
  else if (base.aid) params.set("aid", base.aid);
  params.set("page", String(Math.max(1, page)));
  params.set("high_quality", "1");
  params.set("danmaku", "0");
  params.set("autoplay", autoplay ? "1" : "0");
  return `https://player.bilibili.com/player.html?${params.toString()}`;
}

function EmbeddedBilibiliStudy({
  target,
  embed,
  label,
  savedSeconds,
  chapterRequiredSeconds = 0,
  otherChapterSeconds = 0,
  onOpen,
  onElapsedChange,
  startRef,
}: {
  target: Target;
  embed: BilibiliEmbed;
  label: string;
  savedSeconds: number;
  chapterRequiredSeconds?: number;
  otherChapterSeconds?: number;
  onOpen?: () => void;
  onElapsedChange?: (seconds: number) => void;
  startRef?: React.RefObject<(() => void) | null>;
}) {
  const [serverSeconds, setServerSeconds] = useState(savedSeconds);
  const [pendingSeconds, setPendingSeconds] = useState(0);
  const [running, setRunning] = useState(false);
  const [pauseReason, setPauseReason] = useState<"" | "blur" | "manual" | "idle">("");
  const [reloadKey, setReloadKey] = useState(0);
  const [error, setError] = useState("");
  const [episodes, setEpisodes] = useState<BilibiliEpisode[]>([]);
  const [episodeMode, setEpisodeMode] = useState<"single" | "pages" | "season">("single");
  const [episodeLookupUnavailable, setEpisodeLookupUnavailable] = useState(false);
  const [selectedIndex, setSelectedIndex] = useState<number>(Math.max(1, embed.page || 1));
  const [episodeAutoplay, setEpisodeAutoplay] = useState(false);

  const stageRef = useRef<HTMLDivElement>(null);
  const iframeRef = useRef<HTMLIFrameElement>(null);
  const readingRef = useRef<Reading | null>(null);
  const ownerRef = useRef(target);
  const onOpenRef = useRef(onOpen);
  const onElapsedRef = useRef(onElapsedChange);
  const openedOnceRef = useRef(false);
  const unlockedFlushedRef = useRef(false);
  const mountedRef = useRef(true);
  const manualPauseRef = useRef(false);
  const lastInteractionRef = useRef(0);
  const lastCheckpointRef = useRef(0);
  const lastHeartbeatRef = useRef(0);

  useEffect(() => {
    ownerRef.current = target;
    onOpenRef.current = onOpen;
    onElapsedRef.current = onElapsedChange;
  }, [target, onOpen, onElapsedChange]);

  useEffect(() => {
    const queryParam = embed.bvid
      ? `bvid=${encodeURIComponent(embed.bvid)}`
      : embed.aid
        ? `aid=${encodeURIComponent(embed.aid)}`
        : "";
    if (!queryParam || typeof fetch !== "function") return;
    let cancelled = false;
    void (async () => {
      try {
        const res = await fetch(`/api/learner/bilibili-episodes?${queryParam}`, {
          method: "GET",
          credentials: "same-origin",
          cache: "no-store",
        });
        if (!res || !res.ok) {
          if (!cancelled) setEpisodeLookupUnavailable(true);
          return;
        }
        if (cancelled) return;
        const payload = await res.json();
        if (cancelled) return;
        const rawList = Array.isArray(payload?.episodes) ? (payload.episodes as BilibiliEpisode[]) : [];
        if (rawList.length === 0) {
          setEpisodeLookupUnavailable(true);
          return;
        }
        setEpisodeLookupUnavailable(false);
        if (rawList.length <= 1) return;
        const loaded = rawList;
        const mode = payload.mode === "season" ? "season" : "pages";
        setEpisodes(loaded);
        setEpisodeMode(mode);
        const match = mode === "season" && embed.bvid
          ? loaded.find(ep => ep.bvid === embed.bvid)
          : loaded.find(ep => ep.page === embed.page);
        if (match) setSelectedIndex(match.index);
      } catch {
        if (!cancelled) setEpisodeLookupUnavailable(true);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [embed.aid, embed.bvid, embed.page]);

  const send = useCallback(async (session: Reading, action: "start" | "heartbeat" | "stop") => {
    const response = await fetch("/api/learner/course-link-time", {
      method: "POST",
      credentials: "same-origin",
      cache: "no-store",
      keepalive: true,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...ownerRef.current, sessionId: session.id, action }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.error === "string" ? data.error : "学习计时暂时不可用。");
    const snapshot: Snapshot = data;
    if (action !== "start" && typeof window !== "undefined" && typeof Event === "function" && typeof window.dispatchEvent === "function") {
      window.dispatchEvent(new Event("course-link-time-saved"));
    }
    if (mountedRef.current) {
      setServerSeconds(previous => Math.max(previous, snapshot.seconds));
      if (readingRef.current === session) {
        lastCheckpointRef.current = Date.now();
        setPendingSeconds(0);
        if (!snapshot.active) {
          readingRef.current = null;
          setRunning(false);
        }
      }
    }
  }, []);

  const stopSession = useCallback(async () => {
    const session = readingRef.current;
    if (!session || session.stopping) return;
    session.stopping = true;
    if (mountedRef.current) {
      setRunning(false);
      setPendingSeconds(0);
    }
    try {
      await session.started;
      await send(session, "stop");
    } catch {
      if (mountedRef.current) setError("暂时无法同步最后一段计时，已保存的时长会继续保留。");
    } finally {
      if (readingRef.current === session) readingRef.current = null;
    }
  }, [send]);

  const startSession = useCallback(() => {
    if (!openedOnceRef.current) {
      openedOnceRef.current = true;
      onOpenRef.current?.();
    }
    if (readingRef.current) return;
    const now = Date.now();
    const session: Reading = {
      id: crypto.randomUUID(),
      started: Promise.resolve(),
      stopping: false,
      sending: false,
      left: false,
    };
    readingRef.current = session;
    lastCheckpointRef.current = now;
    lastHeartbeatRef.current = now;
    setError("");
    setPendingSeconds(0);
    setRunning(true);
    session.started = send(session, "start").catch(err => {
      if (mountedRef.current && readingRef.current === session) {
        setError(err instanceof Error ? err.message : "计时启动失败，请刷新页面重试。");
        readingRef.current = null;
        setRunning(false);
        setPendingSeconds(0);
      }
    });
  }, [send]);

  const evaluateFocus = useCallback(() => {
    if (typeof document === "undefined" || !mountedRef.current) return;
    const now = Date.now();
    if (manualPauseRef.current) {
      setPauseReason("manual");
      if (readingRef.current && !readingRef.current.stopping) void stopSession();
      return;
    }
    const pageFocused = !document.hidden && (typeof document.hasFocus !== "function" || document.hasFocus());
    if (!pageFocused) {
      setPauseReason("blur");
      if (readingRef.current && !readingRef.current.stopping) void stopSession();
      return;
    }
    if (lastInteractionRef.current > 0 && now - lastInteractionRef.current >= MAX_EMBED_IDLE_MS) {
      setPauseReason("idle");
      if (readingRef.current && !readingRef.current.stopping) void stopSession();
      return;
    }
    setPauseReason("");
    const session = readingRef.current;
    if (!session) {
      startSession();
      return;
    }
    if (session.stopping) return;
    const delta = Math.min(90, Math.max(0, Math.floor((now - lastCheckpointRef.current) / 1000)));
    setPendingSeconds(delta);
    const liveTotal = Math.max(savedSeconds, serverSeconds) + delta;
    const justUnlocked =
      chapterRequiredSeconds > 0 &&
      !unlockedFlushedRef.current &&
      otherChapterSeconds + Math.max(savedSeconds, serverSeconds) < chapterRequiredSeconds &&
      otherChapterSeconds + liveTotal >= chapterRequiredSeconds;
    if (justUnlocked) unlockedFlushedRef.current = true;
    if (!session.sending && (justUnlocked || now - lastHeartbeatRef.current >= HEARTBEAT_INTERVAL_MS)) {
      session.sending = true;
      lastHeartbeatRef.current = now;
      void (async () => {
        try {
          await session.started;
          if (!session.stopping && readingRef.current === session) {
            await send(session, "heartbeat");
          }
        } catch {
          if (mountedRef.current) setError("计时同步中断，返回当前页面后会自动恢复。");
          void stopSession();
        } finally {
          session.sending = false;
        }
      })();
    }
  }, [chapterRequiredSeconds, otherChapterSeconds, savedSeconds, send, serverSeconds, startSession, stopSession]);

  useEffect(() => {
    if (!startRef) return;
    startRef.current = () => {
      manualPauseRef.current = false;
      lastInteractionRef.current = Date.now();
      stageRef.current?.scrollIntoView({ block: "center", behavior: "smooth" });
      evaluateFocus();
    };
    return () => {
      startRef.current = null;
    };
  }, [evaluateFocus, startRef]);

  useEffect(() => {
    mountedRef.current = true;
    const now = Date.now();
    lastInteractionRef.current = now;
    if (!openedOnceRef.current) {
      openedOnceRef.current = true;
      onOpenRef.current?.();
    }

    const markInteraction = () => {
      const wasIdle = lastInteractionRef.current > 0 && Date.now() - lastInteractionRef.current >= MAX_EMBED_IDLE_MS;
      lastInteractionRef.current = Date.now();
      if (wasIdle && !manualPauseRef.current) evaluateFocus();
    };

    const scheduleCheck = () => {
      window.setTimeout(() => {
        if (!mountedRef.current) return;
        if (document.activeElement === iframeRef.current && !document.hidden) {
          lastInteractionRef.current = Date.now();
        }
        evaluateFocus();
      }, 0);
    };

    const onPageHide = () => {
      void stopSession();
    };

    const initialCheck = window.setTimeout(() => {
      if (!mountedRef.current) return;
      evaluateFocus();
    }, 0);
    const ticker = window.setInterval(evaluateFocus, 1000);
    window.addEventListener("focus", scheduleCheck);
    window.addEventListener("blur", scheduleCheck);
    window.addEventListener("pagehide", onPageHide);
    window.addEventListener("pointerdown", markInteraction, { passive: true });
    window.addEventListener("keydown", markInteraction, { passive: true });
    window.addEventListener("wheel", markInteraction, { passive: true });
    window.addEventListener("touchstart", markInteraction, { passive: true });
    document.addEventListener("visibilitychange", scheduleCheck);
    document.addEventListener("fullscreenchange", markInteraction);

    return () => {
      mountedRef.current = false;
      window.clearTimeout(initialCheck);
      window.clearInterval(ticker);
      window.removeEventListener("focus", scheduleCheck);
      window.removeEventListener("blur", scheduleCheck);
      window.removeEventListener("pagehide", onPageHide);
      window.removeEventListener("pointerdown", markInteraction);
      window.removeEventListener("keydown", markInteraction);
      window.removeEventListener("wheel", markInteraction);
      window.removeEventListener("touchstart", markInteraction);
      document.removeEventListener("visibilitychange", scheduleCheck);
      document.removeEventListener("fullscreenchange", markInteraction);
      void stopSession();
    };
  }, [evaluateFocus, stopSession]);

  function toggleManualPause() {
    manualPauseRef.current = !manualPauseRef.current;
    lastInteractionRef.current = Date.now();
    evaluateFocus();
  }

  function resetLockedVideo() {
    lastInteractionRef.current = Date.now();
    setReloadKey(value => value + 1);
    if (manualPauseRef.current) {
      manualPauseRef.current = false;
    }
    evaluateFocus();
  }

  function selectEpisode(index: number) {
    lastInteractionRef.current = Date.now();
    setSelectedIndex(index);
    setEpisodeAutoplay(true);
    if (manualPauseRef.current) {
      manualPauseRef.current = false;
    }
    evaluateFocus();
  }

  const hasMultipleEpisodes = episodes.length > 1;
  const showFallbackEpisodePager = !hasMultipleEpisodes && episodeLookupUnavailable && Boolean(embed.bvid || embed.aid);
  const activeEpisode = hasMultipleEpisodes
    ? (episodes.find(ep => ep.index === selectedIndex) ?? episodes[0])
    : null;
  const activeEmbedUrl = activeEpisode
    ? buildEpisodeEmbedUrl(activeEpisode, episodeAutoplay)
    : showFallbackEpisodePager && (episodeAutoplay || selectedIndex !== Math.max(1, embed.page || 1))
      ? buildFallbackPageEmbedUrl(embed, selectedIndex, episodeAutoplay)
      : embed.embedUrl;
  const activeVideoLabel = activeEpisode
    ? `${activeEpisode.bvid || embed.videoLabel.split(" · ")[0]} · P${activeEpisode.index}/${episodes.length}`
    : showFallbackEpisodePager
      ? `${embed.bvid || embed.videoLabel.split(" · ")[0]} · P${selectedIndex}`
      : embed.videoLabel;
  const fallbackOptionMax = showFallbackEpisodePager ? Math.min(300, Math.max(50, selectedIndex + 20)) : 0;

  const displayedSeconds = Math.max(savedSeconds, serverSeconds) + (running ? pendingSeconds : 0);
  useEffect(() => {
    onElapsedRef.current?.(displayedSeconds);
  }, [displayedSeconds]);

  const chapterElapsed = otherChapterSeconds + displayedSeconds;
  const remainingToUnlock = chapterRequiredSeconds > 0 ? Math.max(0, chapterRequiredSeconds - chapterElapsed) : 0;
  const statusLabel = running
    ? "专注学习计时中"
    : pauseReason === "manual"
      ? "已手动暂停计时"
      : pauseReason === "idle"
        ? "长时间未操作 · 计时已暂停"
        : "已切出学习窗口 · 计时已暂停";

  return (
    <div ref={stageRef} className="academy-embedded-study" data-running={running} data-has-episodes={hasMultipleEpisodes}>
      <div className="academy-embedded-toolbar">
        <div className="academy-embedded-meta">
          <span className="academy-embedded-badge" data-running={running}>{statusLabel}</span>
          <span className="academy-embedded-duration">
            本节累计学习 <strong>{studyDuration(displayedSeconds)}</strong>
          </span>
          <span className="academy-embedded-lock" title="当前学习框已锁定规定课程视频，已拦截外部跳转">
            受控学习框 · 锁定 {activeVideoLabel}
          </span>
        </div>
        <div className="academy-embedded-controls">
          {hasMultipleEpisodes && activeEpisode && (
            <>
              <button
                type="button"
                className="module-secondary"
                disabled={activeEpisode.index <= 1}
                onClick={() => selectEpisode(activeEpisode.index - 1)}
              >
                ← 上一集
              </button>
              <button
                type="button"
                className="module-secondary"
                disabled={activeEpisode.index >= episodes.length}
                onClick={() => selectEpisode(activeEpisode.index + 1)}
              >
                下一集 →
              </button>
            </>
          )}
          {showFallbackEpisodePager && (
            <>
              <button
                type="button"
                className="module-secondary"
                disabled={selectedIndex <= 1}
                onClick={() => selectEpisode(Math.max(1, selectedIndex - 1))}
              >
                ← 上一集
              </button>
              <select
                className="academy-embedded-fallback-select"
                aria-label="快速选集"
                value={selectedIndex}
                onChange={event => selectEpisode(Math.max(1, Number(event.target.value) || 1))}
              >
                {Array.from({ length: fallbackOptionMax }, (_, i) => i + 1).map(p => (
                  <option key={p} value={p}>{`第 ${p} 集 (P${p})`}</option>
                ))}
              </select>
              <button
                type="button"
                className="module-secondary"
                disabled={selectedIndex >= 300}
                onClick={() => selectEpisode(Math.min(300, selectedIndex + 1))}
              >
                下一集 →
              </button>
            </>
          )}
          <button type="button" className="module-secondary" onClick={toggleManualPause}>
            {pauseReason === "manual" || pauseReason === "idle" ? "继续学习计时" : running ? "暂停计时" : "恢复计时"}
          </button>
          <button type="button" className="module-secondary" onClick={resetLockedVideo}>
            重置当前集
          </button>
        </div>
      </div>

      {chapterRequiredSeconds > 0 && (
        <div className="academy-embedded-gate" data-unlocked={remainingToUnlock === 0}>
          <span>
            {remainingToUnlock === 0
              ? `✓ 已达到本章要求学习时长（${studyDuration(chapterRequiredSeconds)}），课后任务已解锁`
              : `解锁课后任务需学满 ${studyDuration(chapterRequiredSeconds)} · 当前本章已学 ${studyDuration(chapterElapsed)}（还需 ${studyDuration(remainingToUnlock)}）`}
          </span>
        </div>
      )}

      {activeEpisode && (
        <div className="academy-embedded-nowplaying">
          <span>正在播放：<strong>第 {activeEpisode.index} 集 · {activeEpisode.title}</strong></span>
          {activeEpisode.durationSeconds > 0 && <small>时长 {episodeClock(activeEpisode.durationSeconds)}</small>}
        </div>
      )}

      <div className={hasMultipleEpisodes ? "academy-embedded-layout has-episodes" : "academy-embedded-layout"}>
        <div className="academy-embedded-stage">
          <iframe
            key={`${reloadKey}:${activeEmbedUrl}`}
            ref={iframeRef}
            className="academy-embedded-frame"
            src={activeEmbedUrl}
            title={`${label || "哔哩哔哩课程视频"}（${activeVideoLabel}）`}
            sandbox="allow-scripts allow-same-origin"
            allow="fullscreen; autoplay"
            allowFullScreen
            referrerPolicy="strict-origin-when-cross-origin"
          />
        </div>

        {hasMultipleEpisodes && (
          <aside className="academy-embedded-episodes" aria-label="课程选集列表">
            <header className="academy-embedded-episodes-head">
              <strong>{episodeMode === "season" ? "课程合集选集" : "课程视频选集"}</strong>
              <span>{activeEpisode?.index ?? 1} / {episodes.length} 集</span>
            </header>
            <div className="academy-embedded-episodes-list" role="listbox" aria-label="选择课程集数">
              {episodes.map(ep => {
                const current = ep.index === activeEpisode?.index;
                const durationText = episodeClock(ep.durationSeconds);
                return (
                  <button
                    key={`${ep.bvid || ep.aid}:${ep.cid || ep.index}`}
                    type="button"
                    role="option"
                    aria-selected={current}
                    className="academy-embedded-episode-btn"
                    data-active={current}
                    onClick={() => selectEpisode(ep.index)}
                  >
                    <span className="academy-embedded-episode-no">P{ep.index}</span>
                    <span className="academy-embedded-episode-title">{ep.title}</span>
                    {durationText && <span className="academy-embedded-episode-time">{durationText}</span>}
                  </button>
                );
              })}
            </div>
          </aside>
        )}
      </div>

      <p className="academy-embedded-hint">
        内置受控学习模式：仅限在当前规定课程（及本课选集）内观看，跳往其他无关页面的操作均已拦截；切出本页面或切换标签页会自动暂停学习计时。
      </p>
      {error && <p role="alert" className="academy-error">{error}</p>}
    </div>
  );
}

function LegacyExternalAnchorStudy({target, href, label, savedSeconds, chapterRequiredSeconds = 0, otherChapterSeconds = 0, onOpen, onElapsedChange, startRef}: {
  target: Target; href: string; label: string; savedSeconds: number;
  chapterRequiredSeconds?: number; otherChapterSeconds?: number;
  onOpen?: () => void; onElapsedChange?: (seconds: number) => void;
  startRef?: React.RefObject<(() => void) | null>;
}) {
  const [seconds, setSeconds] = useState(savedSeconds);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState("");
  const link = useRef<HTMLAnchorElement>(null);
  const reading = useRef<Reading | null>(null);
  const owner = useRef(target);
  const onElapsedRef = useRef(onElapsedChange);
  const mounted = useRef(true);
  useEffect(() => {
    owner.current = target;
    onElapsedRef.current = onElapsedChange;
  }, [target, onElapsedChange]);

  const totalSeconds = Math.max(seconds, savedSeconds);
  useEffect(() => {
    onElapsedRef.current?.(totalSeconds);
  }, [totalSeconds]);

  useEffect(() => {
    if (!startRef) return;
    startRef.current = () => link.current?.click();
    return () => { startRef.current = null; };
  }, [startRef]);

  const send = useCallback(async (session: Reading, action: "start" | "heartbeat" | "stop") => {
    const response = await fetch("/api/learner/course-link-time", {
      method: "POST", credentials: "same-origin", cache: "no-store", keepalive: true,
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({...owner.current, sessionId:session.id, action}),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.error === "string" ? data.error : "学习计时暂时不可用。");
    const snapshot: Snapshot = data;
    if (action === "stop") window.dispatchEvent(new Event("course-link-time-saved"));
    if (mounted.current && reading.current === session) {
      setSeconds(snapshot.seconds);
      if (!snapshot.active) { reading.current = null; setRunning(false); }
    }
  }, []);

  const stop = useCallback(async () => {
    const session = reading.current;
    if (!session || session.stopping) return;
    session.stopping = true;
    try { await session.started; await send(session, "stop"); }
    catch { if (mounted.current) setError("暂时无法同步最后一段计时，已保存的时长可以继续使用。"); }
    finally {
      if (reading.current === session) reading.current = null;
      if (mounted.current) setRunning(false);
    }
  }, [send]);

  function start() {
    onOpen?.();
    if (reading.current) return;
    const session = {id:crypto.randomUUID(), started:Promise.resolve(), stopping:false,
      sending:false, left:document.hidden || !document.hasFocus()};
    reading.current = session;
    setError(""); setRunning(true);
    session.started = send(session, "start").catch(err => {
      if (mounted.current && reading.current === session) {
        setError(err instanceof Error ? err.message : "计时启动失败，请重新打开材料。");
        reading.current = null;
        setRunning(false);
      }
    });
  }

  useEffect(() => {
    mounted.current = true;
    const blur = () => { if (reading.current) reading.current.left = true; };
    const focus = () => { if (reading.current?.left && !document.hidden && document.hasFocus()) void stop(); };
    const visibility = () => { if (document.hidden) blur(); else focus(); };
    const end = () => { void stop(); };
    const ticker = window.setInterval(async () => {
      const session = reading.current;
      if (!session || session.stopping || session.sending) return;
      if (document.hasFocus() && !document.hidden) { end(); return; }
      session.sending = true;
      try { await session.started; if (!session.stopping && reading.current === session) await send(session, "heartbeat"); }
      catch { if (mounted.current) setError("计时同步中断，请返回课程页后重新打开外链。"); void stop(); }
      finally { session.sending = false; }
    }, 15000);
    window.addEventListener("blur", blur);
    window.addEventListener("focus", focus);
    window.addEventListener("pagehide", end);
    window.addEventListener("visibilitychange", visibility);
    return () => {
      mounted.current = false;
      window.clearInterval(ticker);
      window.removeEventListener("blur", blur);
      window.removeEventListener("focus", focus);
      window.removeEventListener("pagehide", end);
      window.removeEventListener("visibilitychange", visibility);
      end();
    };
  }, [send, stop]);

  const onAnchorClick = learningMedia?.handleExternalAnchorClick;

  return <div className="academy-link-actions">
    <a ref={link} href={href} target="_blank" rel="noopener noreferrer" className="module-secondary"
      onClick={event => onAnchorClick ? onAnchorClick(event, href, start) : start()}>
      {label} ↗
    </a>
    {running && <button type="button" className="module-secondary" onClick={() => void stop()}>
      结束本次计时
    </button>}
    <p>此外链已累计 {studyDuration(totalSeconds)}{running ? " · 计时中" : ""}</p>
    {chapterRequiredSeconds > 0 && (
      <p className="academy-link-gate" data-unlocked={otherChapterSeconds + totalSeconds >= chapterRequiredSeconds}>
        {otherChapterSeconds + totalSeconds >= chapterRequiredSeconds
          ? `✓ 已达到本章要求学习时长（${studyDuration(chapterRequiredSeconds)}），课后任务已解锁`
          : `需累计学习满 ${studyDuration(chapterRequiredSeconds)} 才可去做任务（当前已学 ${studyDuration(otherChapterSeconds + totalSeconds)}）`}
      </p>
    )}
    <small>按外链打开时长统计。请保留课程页，返回课程页或长时间断线都会暂停计时。</small>
    {error && <p role="alert" className="academy-error">{error}</p>}
  </div>;
}

export function ExternalLinkStudy({target, href, label, savedSeconds, chapterRequiredSeconds, otherChapterSeconds, onOpen, onElapsedChange, startRef}: {
  target: Target; href: string; label: string; savedSeconds: number;
  chapterRequiredSeconds?: number; otherChapterSeconds?: number;
  onOpen?: () => void; onElapsedChange?: (seconds: number) => void;
  startRef?: React.RefObject<(() => void) | null>;
}) {
  const embed = resolveBilibiliEmbed(href);
  if (embed) {
    return (
      <EmbeddedBilibiliStudy
        target={target}
        embed={embed}
        label={label}
        savedSeconds={savedSeconds}
        chapterRequiredSeconds={chapterRequiredSeconds}
        otherChapterSeconds={otherChapterSeconds}
        onOpen={onOpen}
        onElapsedChange={onElapsedChange}
        startRef={startRef}
      />
    );
  }
  return (
    <LegacyExternalAnchorStudy
      target={target}
      href={href}
      label={label}
      savedSeconds={savedSeconds}
      chapterRequiredSeconds={chapterRequiredSeconds}
      otherChapterSeconds={otherChapterSeconds}
      onOpen={onOpen}
      onElapsedChange={onElapsedChange}
      startRef={startRef}
    />
  );
}
