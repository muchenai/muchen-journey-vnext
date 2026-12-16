"use client";

import { useEffect, useRef, useState, type RefObject } from "react";
import type { BilibiliEmbed } from "@/lib/academy-learning-media";
import { AcademyMediaTimer, supportedSpeed, type MediaPhase, type PlaybackTarget } from "@/lib/academy-media-clock";
import { BilibiliPlayerControls } from "./BilibiliPlayerControls";
import { BilibiliEpisodeList, BilibiliFallbackPager, buildEpisodeEmbedUrl, buildFallbackPageEmbedUrl, episodeClock, studyDuration, type BilibiliEpisode } from "./BilibiliEpisodeList";

type Props = {
  target: PlaybackTarget;
  embed: BilibiliEmbed;
  label: string;
  savedSeconds: number;
  chapterRequiredSeconds?: number;
  otherChapterSeconds?: number;
  onOpen?: () => void;
  onElapsedChange?: (seconds: number) => void;
  startRef?: RefObject<(() => void) | null>;
};
type Playlist = {
  index: number; mode: "single" | "pages" | "season";
  episodes: BilibiliEpisode[]; sources: string[];
};
const phases: Record<MediaPhase, string> = {
  ready: "等待播放 · 未计时", playing: "专注学习计时中", paused: "视频已暂停 · 计时暂停",
  waiting: "正在缓冲 · 计时暂停", away: "已切出学习窗口 · 计时暂停",
  ended: "本集已结束 · 计时停止", interrupted: "计时中断 · 请重新播放",
};

export function AcademyBilibiliStudy({target, embed, label, savedSeconds, chapterRequiredSeconds = 0,
  otherChapterSeconds = 0, onOpen, onElapsedChange, startRef}: Props) {
  const {courseId, materialId, revision, scope} = target;
  const [selection, setSelection] = useState<{index?: number; retry?: boolean}>({});
  const [fallbackPage, setFallbackPage] = useState(Math.max(1, embed.page || 1));
  const [playlist, setPlaylist] = useState<Playlist | null>(null);
  const [sourceIndex, setSourceIndex] = useState(0);
  const [loading, setLoading] = useState(true);
  const [failure, setFailure] = useState("");
  const [phase, setPhase] = useState<MediaPhase>("ready");
  const [manualPause, setManualPause] = useState(false);
  const [seconds, setSeconds] = useState(savedSeconds);
  const [speed, setSpeed] = useState(1);
  const [timerError, setTimerError] = useState("");
  const stage = useRef<HTMLDivElement>(null);
  const player = useRef<HTMLVideoElement>(null);
  const timer = useRef<AcademyMediaTimer | null>(null);
  const opened = useRef(false);
  const initialPosition = useRef(Number(new URL(embed.embedUrl).searchParams.get("t")) || 0);
  const desiredRate = useRef(1);
  const requestPlay = useRef(false);
  const latest = useRef({onOpen, onElapsedChange, savedSeconds, chapterRequiredSeconds, otherChapterSeconds});
  useEffect(() => {
    latest.current = {onOpen, onElapsedChange, savedSeconds, chapterRequiredSeconds, otherChapterSeconds};
  }, [onOpen, onElapsedChange, savedSeconds, chapterRequiredSeconds, otherChapterSeconds]);

  const episodes = playlist?.episodes ?? [];
  const current = episodes.find(ep => ep.index === playlist?.index) ?? null;
  const source = loading ? undefined : playlist?.sources[sourceIndex];
  const running = phase === "playing" && !!source;
  const displayed = Math.max(savedSeconds, seconds);
  const chapterSeconds = otherChapterSeconds + displayed;
  const remaining = Math.max(0, chapterRequiredSeconds - chapterSeconds);
  const multi = episodes.length > 1;

  useEffect(() => {
    let active = true;
    const clock = new AcademyMediaTimer({
      target:{courseId, materialId, revision, scope}, initialSeconds:latest.current.savedSeconds,
      required:() => latest.current.chapterRequiredSeconds - latest.current.otherChapterSeconds,
      onStart:() => {
        if (!active) return;
        setTimerError("");
        if (!opened.current) { opened.current = true; latest.current.onOpen?.(); }
      },
      onTime:value => { if (active) setSeconds(value); },
      onPhase:value => {
        if (!active) return;
        setPhase(value);
        if (value === "interrupted") player.current?.pause();
      },
      onFailure:message => { if (active) setTimerError(message); },
    });
    timer.current = clock;
    return () => { active = false; timer.current = null; };
  }, [courseId, materialId, revision, scope]);

  useEffect(() => { latest.current.onElapsedChange?.(displayed); }, [displayed]);
  useEffect(() => {
    const controller = new AbortController();
    const query = new URLSearchParams({scope, courseId, revision:String(revision), materialId});
    if (selection.index) query.set("episode",String(selection.index));
    void (async () => {
      try {
        const response = await fetch("/api/learner/academy/bilibili-playback?" + query, {
          signal:controller.signal, credentials:"same-origin", cache:"no-store",
        });
        const result = await response.json();
        if (!response.ok || !Array.isArray(result.sources) || !Array.isArray(result.episodes)) {
          throw new Error(result.error || "暂时无法加载课程视频。");
        }
        if (controller.signal.aborted) return;
        setPhase("ready");
        setPlaylist(result);
        setSourceIndex(0);
        setFailure("");
      } catch (error) {
        if (!controller.signal.aborted) setFailure(error instanceof Error ? error.message : "课程视频加载失败。");
      } finally { if (!controller.signal.aborted) setLoading(false); }
    })();
    return () => controller.abort();
  }, [selection, courseId, materialId, revision, scope]);

  useEffect(() => {
    const video = player.current;
    if (!video || !source || failure) return;
    return timer.current?.attach(video);
  }, [source, failure, courseId, materialId, revision, scope]);

  function play(video: HTMLVideoElement) {
    if (document.hidden) return;
    void video.play().catch(error => {
      if (player.current === video && error.name !== "AbortError") {
        setTimerError(error.name === "NotAllowedError" ? "请点击播放继续观看。" : "视频暂时无法播放，请重试。");
      }
    });
  }
  useEffect(() => {
    if (!startRef) return;
    startRef.current = () => {
      stage.current?.scrollIntoView({block:"center",behavior:"smooth"});
      if (player.current) play(player.current);
      else requestPlay.current = true;
    };
    return () => { startRef.current = null; };
  }, [startRef]);

  function selectEpisode(index?: number, autoplay = true) {
    player.current?.pause();
    if (manualPause && player.current) timer.current?.setManualPause(player.current, false);
    setManualPause(false);
    initialPosition.current = 0;
    requestPlay.current = autoplay;
    setLoading(true);
    setFailure("");
    setTimerError("");
    setPhase("ready");
    setSelection({index});
  }
  function toggleTimer() {
    const video = player.current;
    if (!video) return;
    setManualPause(running);
    timer.current?.setManualPause(video, running);
    if (!running && !manualPause && video.paused) play(video);
  }
  function restore(video: HTMLVideoElement) {
    video.defaultPlaybackRate = video.playbackRate = desiredRate.current;
    if (initialPosition.current > 0 && initialPosition.current < video.duration) video.currentTime = initialPosition.current;
    if (requestPlay.current) play(video);
  }
  function unavailable(video: HTMLVideoElement) {
    if (video !== player.current) return;
    if (video.currentTime > 0) initialPosition.current = video.currentTime;
    // After trying the public backup sources, renew an expired or unavailable
    // address once. A restricted episode must stay in the official player.
    if (!playlist?.sources[sourceIndex + 1] && !selection.retry) {
      setLoading(true);
      setSelection({index:playlist?.index, retry:true});
    } else setSourceIndex(value => value + 1);
    setPhase("ready");
  }
  const fallback = !loading && !source && !failure;
  const manualPaging = fallback && episodes.length === 0;
  const episodeLabel = current && multi ? `P${current.index}/${episodes.length}` : manualPaging ? `P${fallbackPage}` : null;
  const fallbackUrl = current ? buildEpisodeEmbedUrl(current, false) : fallbackPage !== embed.page
    ? buildFallbackPageEmbedUrl(embed, fallbackPage, false) : embed.embedUrl;
  const badge = loading ? "正在加载 · 未计时" : failure || fallback ? "计时已暂停"
    : manualPause ? "已手动暂停计时" : phases[phase];

  return <div ref={stage} className="academy-embedded-study" data-running={running} data-has-episodes={multi}>
    <div className="academy-embedded-toolbar">
      <div className="academy-embedded-meta">
        <span className="academy-embedded-badge" data-running={running} role="status">{badge}</span>
        <span className="academy-embedded-duration">本节累计学习 <strong>{studyDuration(displayed)}</strong></span>
        {episodeLabel && <span className="academy-embedded-lock">{episodeLabel}</span>}
      </div>
      <div className="academy-embedded-controls">
        {manualPaging && <BilibiliFallbackPager page={fallbackPage} onChange={setFallbackPage}/>}
        {multi && current && <>
          <button type="button" className="module-secondary" disabled={current.index <= 1} onClick={() => selectEpisode(current.index-1)}>← 上一集</button>
          <button type="button" className="module-secondary" disabled={current.index >= episodes.length} onClick={() => selectEpisode(current.index+1)}>下一集 →</button>
        </>}
        <button type="button" className="module-secondary" disabled={!source || !!failure} onClick={toggleTimer}>
          {manualPause ? "继续学习计时" : running ? "暂停计时" : "恢复计时"}
        </button>
        <button type="button" className="module-secondary" disabled={loading}
          onClick={() => selectEpisode(manualPaging ? fallbackPage : failure ? undefined : selection.index, false)}>
          重置当前集
        </button>
      </div>
    </div>
    {chapterRequiredSeconds > 0 && <div className="academy-embedded-gate" data-unlocked={remaining === 0}>
      <span>{remaining === 0 ? `✓ 已达到本章要求学习时长（${studyDuration(chapterRequiredSeconds)}），课后任务已解锁`
        : `解锁课后任务需学满 ${studyDuration(chapterRequiredSeconds)} · 当前本章已学 ${studyDuration(chapterSeconds)}（还需 ${studyDuration(remaining)}）`}</span>
    </div>}
    {current && multi && <div className="academy-embedded-nowplaying">
      <span>正在播放：<strong>第 {current.index} 集 · {current.title}</strong></span>
      {current.durationSeconds > 0 && <small>时长 {episodeClock(current.durationSeconds)}</small>}
    </div>}
    <div className={multi ? "academy-embedded-layout has-episodes" : "academy-embedded-layout"}>
      <div className="academy-embedded-stage">
        {loading ? <div className="academy-video-loading-message">{selection.retry ? "正在重新连接视频，计时已暂停…" : "正在加载课程视频…"}</div>
          : failure ? <div className="academy-video-loading-message" role="alert">{failure}</div>
          : source ? <BilibiliPlayerControls key={source} videoRef={player} duration={current?.durationSeconds ?? 0}
            speed={speed} onSpeedChange={rate => {
              if (!player.current) return;
              desiredRate.current = rate;
              player.current.defaultPlaybackRate = player.current.playbackRate = rate;
              setSpeed(rate);
            }} onToggle={() => {
              const video = player.current;
              if (video) { if (video.paused) play(video); else video.pause(); }
            }}>
            <video ref={player} className="academy-embedded-frame" aria-label={current?.title || label}
            src={source} playsInline preload="metadata" controlsList="nodownload noremoteplayback"
            disablePictureInPicture disableRemotePlayback
            onPlay={() => { requestPlay.current = true; }}
            onPause={event => {
              if (player.current === event.currentTarget && !event.currentTarget.error) requestPlay.current = false;
            }}
            onLoadedMetadata={event => restore(event.currentTarget)} onError={event => unavailable(event.currentTarget)}
            onRateChange={event => {
              const video = event.currentTarget;
              if (!supportedSpeed(video.playbackRate)) { video.playbackRate = desiredRate.current; return; }
              desiredRate.current = video.playbackRate;
              setSpeed(video.playbackRate);
            }}/>
          </BilibiliPlayerControls>
          : <iframe className="academy-embedded-frame" title={label+"（备用播放器）"}
            src={fallbackUrl}
            sandbox="allow-scripts allow-same-origin" allow="fullscreen; autoplay" allowFullScreen
            referrerPolicy="strict-origin-when-cross-origin"/>}
      </div>
      {multi && playlist && <BilibiliEpisodeList episodes={episodes} activeEpisode={current}
        episodeMode={playlist.mode} selectEpisode={selectEpisode}/>}
    </div>
    {fallback ? <p role="alert" className="academy-error">当前使用哔哩哔哩备用播放器，无法读取播放状态，暂不计时。请重置当前集重试。</p>
      : <p className="academy-embedded-hint">内置受控学习模式：仅限在当前规定课程（及本课选集）内观看，跳往其他无关页面的操作均已拦截；切出本页面或切换标签页会自动暂停学习计时。</p>}
    {timerError && <p role="alert" className="academy-error">{timerError}</p>}
  </div>;
}
