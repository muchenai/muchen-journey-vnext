"use client";

import { useEffect, useRef, useState } from "react";
import { handleExplorationExternalLinkClick, parseExplorationBilibiliEmbed, type ExplorationBilibiliEmbed } from "./explorationTaskState";
import type { VillageTask } from "./useVillageTasks";

type LearningMaterial = VillageTask["materials"][number];
const rasterMimes = new Set(["image/png", "image/jpeg", "image/gif", "image/webp", "image/avif", "image/bmp", "image/x-ms-bmp"]);
const rasterFilename = /\.(?:png|jpe?g|gif|webp|avif|bmp)$/i;
const videoMimes = new Set(["video/mp4", "video/quicktime", "video/webm", "video/ogg"]);

function isInlineVideo(material: LearningMaterial) {
  if (!["file", "video"].includes(material.type)) return false;
  const mime = material.mime?.split(";")[0].trim().toLowerCase() || "";
  return videoMimes.has(mime) || ((!mime || mime === "application/octet-stream") && /\.(?:mp4|m4v|mov|webm|ogv|ogg)$/i.test(material.name.trim()));
}

function isInlineImage(material: LearningMaterial) {
  if (!["file", "image"].includes(material.type)) return false;
  if (/\.(?:svgz?|html?|xhtml)$/i.test(material.name.trim())) return false;
  const mime = material.mime?.split(";")[0].trim().toLowerCase() || "";
  if (rasterMimes.has(mime)) return true;
  // Legacy attachments may only have a filename. A specific non-raster MIME
  // always wins over the name, so SVG/HTML cannot opt into this preview.
  return (!mime || mime === "application/octet-stream") && rasterFilename.test(material.name.trim());
}

function readingUrl(value: string) {
  if (!value) return null;
  try { const parsed = new URL(value, typeof location === "undefined" ? "http://localhost" : location.origin); return ["http:", "https:"].includes(parsed.protocol) ? parsed.href : null; }
  catch { return null; }
}

function formatDuration(seconds: number) {
  const total = Math.max(0, Math.floor(seconds || 0));
  return total >= 3600 ? `${Math.floor(total / 3600)} 小时 ${Math.floor((total % 3600) / 60)} 分钟`
    : total >= 60 ? `${Math.floor(total / 60)} 分 ${total % 60} 秒` : `${total} 秒`;
}

type InlineEpisode = { index: number; page: number; bvid: string; aid: string; cid: string; title: string };

function ExplorationBilibiliPlayer({ name, embed, onOpened }: {
  name: string;
  embed: ExplorationBilibiliEmbed;
  onOpened: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [seconds, setSeconds] = useState(0);
  const [focused, setFocused] = useState(true);
  const [reloadKey, setReloadKey] = useState(0);
  const [episodes, setEpisodes] = useState<InlineEpisode[]>([]);
  const [lookupUnavailable, setLookupUnavailable] = useState(false);
  const [selectedIndex, setSelectedIndex] = useState(Math.max(1, embed.page || 1));

  useEffect(() => {
    if (!open || typeof fetch !== "function") return;
    const query = embed.bvid
      ? `bvid=${encodeURIComponent(embed.bvid)}`
      : embed.aid
        ? `aid=${encodeURIComponent(embed.aid)}`
        : "";
    if (!query) return;
    let cancelled = false;
    void (async () => {
      try {
        const res = await fetch(`/api/learner/bilibili-episodes?${query}`, { credentials: "same-origin", cache: "no-store" });
        if (!res || !res.ok) {
          if (!cancelled) setLookupUnavailable(true);
          return;
        }
        const payload = await res.json();
        if (cancelled) return;
        const list = Array.isArray(payload?.episodes) ? (payload.episodes as InlineEpisode[]) : [];
        if (list.length === 0) {
          setLookupUnavailable(true);
          return;
        }
        setLookupUnavailable(false);
        if (list.length > 1) setEpisodes(list);
      } catch {
        if (!cancelled) setLookupUnavailable(true);
      }
    })();
    return () => { cancelled = true; };
  }, [embed.aid, embed.bvid, open]);

  useEffect(() => {
    if (!open || typeof document === "undefined" || typeof window === "undefined" || typeof window.setInterval !== "function") return;
    const timer = window.setInterval(() => {
      const active = !document.hidden && (typeof document.hasFocus !== "function" || document.hasFocus());
      setFocused(active);
      if (active) setSeconds(prev => prev + 1);
    }, 1000);
    return () => {
      if (typeof window.clearInterval === "function") window.clearInterval(timer);
    };
  }, [open]);

  const currentEp = episodes.length > 1 ? (episodes.find(ep => ep.index === selectedIndex) ?? episodes[0]) : null;
  const fallbackPager = episodes.length <= 1 && lookupUnavailable && Boolean(embed.bvid || embed.aid);
  const activeSrc = currentEp
    ? `https://player.bilibili.com/player.html?${currentEp.bvid ? `bvid=${encodeURIComponent(currentEp.bvid)}` : `aid=${encodeURIComponent(currentEp.aid)}`}${currentEp.cid ? `&cid=${encodeURIComponent(currentEp.cid)}` : ""}&page=${currentEp.page || 1}&high_quality=1&danmaku=0&autoplay=1`
    : fallbackPager && selectedIndex !== Math.max(1, embed.page || 1)
      ? `https://player.bilibili.com/player.html?${embed.bvid ? `bvid=${encodeURIComponent(embed.bvid)}` : `aid=${encodeURIComponent(embed.aid || "")}`}&page=${selectedIndex}&high_quality=1&danmaku=0&autoplay=1`
      : embed.embedUrl;
  const fallbackMax = fallbackPager ? Math.min(300, Math.max(50, selectedIndex + 20)) : 0;

  return <div className="village-bilibili-embed">
    <button type="button" className="ex-material-mark" onClick={() => {
      const next = !open;
      setOpen(next);
      if (next) onOpened();
    }} aria-expanded={open}>
      {open ? `收起内置视频：${name}` : `${name} · 内置观看 ▶`}
    </button>
    {open && <div className="village-bilibili-panel">
      <div className="village-bilibili-toolbar">
        <span className="village-bilibili-status" data-active={focused}>
          {focused ? "专注学习计时中" : "已切出学习窗口 · 计时暂停"}
        </span>
        <span className="village-bilibili-time">本次专注 <strong>{formatDuration(seconds)}</strong></span>
        <span className="village-bilibili-lock">
          锁定 {currentEp ? `P${currentEp.index}/${episodes.length}` : fallbackPager ? `${embed.bvid || `av${embed.aid}`} · P${selectedIndex}` : embed.videoLabel}
        </span>
        {episodes.length > 1 && currentEp && (
          <select
            className="village-bilibili-select"
            aria-label="选择课程集数"
            value={currentEp.index}
            onChange={event => setSelectedIndex(Number(event.target.value))}
          >
            {episodes.map(ep => (
              <option key={ep.index} value={ep.index}>{`P${ep.index} · ${ep.title}`}</option>
            ))}
          </select>
        )}
        {fallbackPager && (
          <select
            className="village-bilibili-select"
            aria-label="选择课程集数"
            value={selectedIndex}
            onChange={event => setSelectedIndex(Math.max(1, Number(event.target.value) || 1))}
          >
            {Array.from({ length: fallbackMax }, (_, i) => i + 1).map(p => (
              <option key={p} value={p}>{`第 ${p} 集 (P${p})`}</option>
            ))}
          </select>
        )}
        <button type="button" className="module-secondary village-bilibili-reset" onClick={() => setReloadKey(v => v + 1)}>
          重置视频
        </button>
      </div>
      <div className="village-bilibili-stage">
        <iframe
          key={`${reloadKey}:${activeSrc}`}
          className="village-bilibili-frame"
          src={activeSrc}
          title={`${name}（${embed.videoLabel}）`}
          sandbox="allow-scripts allow-same-origin"
          allow="fullscreen; autoplay"
          allowFullScreen
          referrerPolicy="strict-origin-when-cross-origin"
        />
      </div>
      <small className="village-bilibili-hint">内置受控学习框：已拦截跳往规定视频以外页面的操作；切出当前窗口自动暂停计时。</small>
    </div>}
  </div>;
}

export function ExplorationLearningMaterial({ taskId, index, material, group = "learning", previewMedia = true, opened = false, onOpened }: {
  taskId: string;
  index: number;
  material: LearningMaterial;
  group?: "learning" | "task";
  previewMedia?: boolean;
  opened?: boolean;
  onOpened?: () => Promise<VillageTask | null>;
}) {
  const [loaded, setLoaded] = useState(false);
  const [failed, setFailed] = useState(false);
  const [recording, setRecording] = useState(false);
  const [recordError, setRecordError] = useState(false);
  const opening = useRef(false);
  const file = ["file", "image", "video"].includes(material.type);
  const image = previewMedia && isInlineImage(material);
  const video = previewMedia && isInlineVideo(material);
  const name = material.name || `${group === "task" ? "任务文件" : "学习材料"} ${index + 1}`;
  const downloadUrl = `/api/learner/exploration?task=${encodeURIComponent(taskId)}&material=${index}${group === "task" ? "&group=task" : ""}`;
  const url = file ? null : readingUrl(material.url);
  const bilibiliEmbed = previewMedia && url ? parseExplorationBilibiliEmbed?.(url) ?? null : null;
  async function markOpened() {
    if (!onOpened || opened || opening.current) return;
    opening.current = true; setRecording(true); setRecordError(false);
    try {
      if (!await onOpened()) { opening.current = false; setRecordError(true); }
    } catch { opening.current = false; setRecordError(true); }
    finally { setRecording(false); }
  }
  return <li className={image || video || bilibiliEmbed ? "ex-material-image-item" : undefined}>
    <span className="ex-material-icon" aria-hidden="true">{video || bilibiliEmbed ? "▷" : image ? "▧" : file ? "↓" : "↗"}</span>
    <div>
      {image ? <>
        <div className="ex-material-image-heading"><strong>{name}</strong>{!failed && <a href={downloadUrl} download onClick={() => void markOpened()}>下载原图 ↓</a>}</div>
        <figure className="ex-material-image" data-loaded={loaded}>
          {failed ? <div className="ex-material-image-fallback" role="status"><p>图片暂时无法展示，你可以下载原图后查看。</p><a href={downloadUrl} download onClick={() => void markOpened()}>下载原图 ↓</a></div> : <>
            {!loaded && <p className="ex-material-image-loading" role="status">正在加载图片…</p>}
            <img src={`${downloadUrl}&inline=1`} alt={name} loading="lazy" decoding="async" onLoad={() => { setLoaded(true); void markOpened(); }} onError={() => setFailed(true)} />
          </>}
        </figure>
      </> : video ? <>
        <div className="ex-material-image-heading"><strong>{name}</strong><a href={downloadUrl} download onClick={() => void markOpened()}>下载视频 ↓</a></div>
        {failed ? <div className="ex-material-image-fallback" role="status"><p>视频暂时无法播放，请下载后使用本地播放器观看。</p><a href={downloadUrl} download onClick={() => void markOpened()}>下载视频 ↓</a></div> : <video poster={material.poster || undefined} className="ex-material-video" src={`${downloadUrl}&inline=1`} controls playsInline preload="metadata" onPlay={() => void markOpened()} onError={() => setFailed(true)}>当前浏览器不支持播放这份视频，请下载后观看。</video>}
      </> : file ? <a href={downloadUrl} download onClick={() => void markOpened()}>{name}<span>下载文件 ↓</span></a> : bilibiliEmbed ? <ExplorationBilibiliPlayer name={name} embed={bilibiliEmbed} onOpened={() => void markOpened()} /> : url ? <a href={url} target="_blank" rel="noopener noreferrer" onClick={event => handleExplorationExternalLinkClick(event, url, () => void markOpened())}>{name}<span>打开阅读 ↗</span></a> : <strong>{name}</strong>}
      {material.text && !file && <p>{material.text}</p>}
      {onOpened && !file && !url && material.text && <button type="button" className="ex-material-mark" disabled={opened || recording} onClick={() => void markOpened()}>{opened ? "已确认阅读" : recording ? "正在保存…" : "我已阅读这份材料"}</button>}
      {onOpened && <div className="ex-material-read-state" data-opened={opened} aria-live="polite">{recordError && !opened ? <><span>打开记录暂未保存。</span><button type="button" disabled={recording} onClick={() => void markOpened()}>重试记录</button></> : recording ? "正在保存打开记录…" : opened ? "✓ 已打开" : "尚未打开"}</div>}
    </div>
  </li>;
}
