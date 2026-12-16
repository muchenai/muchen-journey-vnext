"use client";

import { useEffect, useRef, useState, type CSSProperties, type ReactNode, type RefObject } from "react";
import { academySpeeds } from "@/lib/academy-media-clock";
import { episodeClock } from "./BilibiliEpisodeList";
import "./bilibiliPlayerControls.css";

const rates = [...academySpeeds].reverse();
const rateLabel = (rate: number) => (Number.isInteger(rate) ? rate.toFixed(1) : String(rate)) + "x";

function SpeedMenu({ speed, onChange }: {speed: number; onChange: (speed: number) => void}) {
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);

  function focusRate(index: number) {
    setOpen(true);
    requestAnimationFrame(() => menu.current?.querySelectorAll("button")[index]?.focus({preventScroll:true}));
  }

  return <div className="bili-speed" onPointerEnter={e => {
    if (e.pointerType === "mouse") setOpen(true);
  }} onPointerLeave={e => {
    if (e.pointerType === "mouse" && !menu.current?.contains(document.activeElement)) setOpen(false);
  }} onBlur={e => {
    if (!e.currentTarget.contains(e.relatedTarget)) setOpen(false);
  }} onKeyDown={e => {
    if (e.key === "Escape") {
      e.preventDefault();
      setOpen(false);
      trigger.current?.focus({preventScroll:true});
      return;
    }
    if (!["ArrowDown","ArrowUp","Home","End"].includes(e.key)) return;
    e.preventDefault();
    const index = Array.from(menu.current?.querySelectorAll("button") ?? []).indexOf(e.target as HTMLButtonElement);
    const step = e.key === "ArrowDown" ? 1 : -1;
    focusRate(e.key === "Home" ? 0 : e.key === "End" ? rates.length - 1 :
      index < 0 ? rates.findIndex(rate => rate === speed) : (index + step + rates.length) % rates.length);
  }}>
    <button ref={trigger} type="button" aria-label="播放倍速" aria-haspopup="menu" aria-expanded={open}
      onClick={e => {
        if (e.detail === 0) focusRate(rates.findIndex(rate => rate === speed));
        else setOpen(window.matchMedia("(hover: hover)").matches || !open);
      }}>{speed === 1 ? "倍速" : rateLabel(speed)}</button>
    <div className="bili-rate-menu" ref={menu} role="menu" aria-label="倍速" hidden={!open}>
      {rates.map(rate => <button key={rate} type="button" role="menuitemradio" aria-checked={speed === rate}
        tabIndex={speed === rate ? 0 : -1} onClick={e => {
          onChange(rate);
          setOpen(false);
          if (e.detail === 0) trigger.current?.focus({preventScroll:true});
        }}>{rateLabel(rate)}</button>)}
    </div>
  </div>;
}

type Props = {
  videoRef: RefObject<HTMLVideoElement | null>;
  children: ReactNode;
  duration: number;
  speed: number;
  onSpeedChange: (speed: number) => void;
  onToggle: () => void;
};

export function BilibiliPlayerControls({videoRef, children, duration, speed, onSpeedChange, onToggle}: Props) {
  const root = useRef<HTMLDivElement>(null);
  const hideDelay = useRef<number | undefined>(undefined);
  const [idle, setIdle] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [position, setPosition] = useState(0);
  const [length, setLength] = useState(0);
  const [buffered, setBuffered] = useState(0);
  const [volume, setVolume] = useState(1);
  const [fullscreen, setFullscreen] = useState(false);
  const total = length || duration;
  const label = (n: number) => episodeClock(n) || "00:00";
  const time = label(position) + " / " + label(duration || Math.ceil(length));

  function showControls() {
    setIdle(false);
    window.clearTimeout(hideDelay.current);
    hideDelay.current = window.setTimeout(() => setIdle(true), 2500);
  }

  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    const syncTime = () => {
      setPosition(video.currentTime);
      setLength(Number.isFinite(video.duration) ? video.duration : 0);
      const ranges = video.buffered;
      for (let i = 0; i < ranges.length; i++) {
        if (ranges.start(i) <= video.currentTime && video.currentTime <= ranges.end(i)) {
          setBuffered(ranges.end(i));
          return;
        }
      }
      setBuffered(0);
    };
    const syncPlaying = () => { setPlaying(!video.paused && !video.ended); showControls(); };
    const syncVolume = () => setVolume(video.muted ? 0 : video.volume);
    const syncScreen = () => setFullscreen(document.fullscreenElement === root.current);
    const events = { timeupdate:syncTime, loadedmetadata:syncTime, progress:syncTime, seeked:syncTime,
      play:syncPlaying, pause:syncPlaying, ended:syncPlaying, volumechange:syncVolume };
    for (const [name,handler] of Object.entries(events)) video.addEventListener(name,handler);
    document.addEventListener("fullscreenchange",syncScreen);
    syncTime();
    syncPlaying();
    syncVolume();
    return () => {
      window.clearTimeout(hideDelay.current);
      for (const [name,handler] of Object.entries(events)) video.removeEventListener(name,handler);
      document.removeEventListener("fullscreenchange",syncScreen);
    };
  }, [videoRef]);

  async function toggleFullscreen() {
    const video = videoRef.current as (HTMLVideoElement & {webkitEnterFullscreen?: () => void}) | null;
    if (document.fullscreenElement === root.current) await document.exitFullscreen();
    else if (root.current?.requestFullscreen && document.fullscreenEnabled) await root.current.requestFullscreen();
    else video?.webkitEnterFullscreen?.();
  }

  return <div ref={root} className="academy-bili-player" data-idle={playing && idle}
    onPointerMove={showControls} onPointerDown={showControls} onKeyDown={showControls}
    onClick={event => { if (event.target === videoRef.current) onToggle(); }}>
    {children}
    <div className="bili-transport">
      <input aria-label="视频播放进度" className="bili-seek" type="range" min={0} max={total || 1}
        step="0.1" disabled={!total} value={position} aria-valuetext={time}
        style={{"--played": (total ? position / total * 100 : 0) + "%",
                "--buffered": (total ? buffered / total * 100 : 0) + "%"} as CSSProperties}
        onChange={event => {
          if (!videoRef.current || !total) return;
          const value = event.currentTarget.valueAsNumber;
          videoRef.current.currentTime = value;
          setPosition(value);
        }}/>
      <div className="bili-row">
        <button type="button" className="bili-play" aria-label={playing ? "暂停视频" : "播放视频"} onClick={onToggle}>
          <svg viewBox="0 0 24 24" aria-hidden="true" fill="currentColor">
            <path d={playing ? "M5 4h5v16H5zm9 0h5v16h-5z" : "M6 4.4a1.2 1.2 0 0 1 1.8-1L21 11a1.2 1.2 0 0 1 0 2L7.8 20.6a1.2 1.2 0 0 1-1.8-1z"}/>
          </svg>
        </button>
        <span className="bili-time">{time}</span>
        <span className="bili-auto" title="自动选择可用播放源">自动</span>
        <SpeedMenu speed={speed} onChange={onSpeedChange}/>
        <div className="bili-volume">
          <button type="button" aria-label={volume ? "静音" : "取消静音"} onClick={() => {
            const video = videoRef.current;
            if (!video) return;
            if (!video.volume) video.volume = 1;
            video.muted = volume > 0;
          }}>
            <svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" strokeLinecap="round">
              <path d="M3 8h4l5-4v16l-5-4H3z"/>
              <path d={volume ? "M15 8a6 6 0 0 1 0 8m3-11a10 10 0 0 1 0 14" : "m16 9 6 6m0-6-6 6"}/>
            </svg>
          </button>
          <div className="bili-volume-slider">
            <input type="range" min="0" max="1" step="0.01" value={volume} aria-label="音量" onChange={e => {
              const video = videoRef.current;
              if (!video) return;
              video.muted = false;
              video.volume = e.currentTarget.valueAsNumber;
            }}/>
          </div>
        </div>
        <button type="button" aria-label={fullscreen ? "退出全屏" : "全屏"} onClick={() => void toggleFullscreen()}>
          <svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round">
            <path d={fullscreen ? "M4 10h6V4m4 16v-6h6" : "M4 12V5h8m8 7v7h-8"}/>
          </svg>
        </button>
      </div>
    </div>
  </div>;
}
