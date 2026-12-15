import { useEffect, useRef, useState } from "react";
import type { VillageTask } from "./useVillageTasks";
import * as materialDownload from "./villageMaterialDownload";

const { requestVillageMaterial, startVillageMaterialDownload } = materialDownload;
const normalizeExternalUrl = materialDownload.normalizeVillageExternalUrl ?? ((value?: string) => {
  const trimmed = value?.trim() ?? "";
  if (!trimmed || trimmed.startsWith("/")) return "";
  try {
    const parsed = new URL(/^https?:\/\//i.test(trimmed) ? trimmed : "");
    return parsed.protocol === "https:" || parsed.protocol === "http:" ? parsed.href : "";
  } catch {
    return "";
  }
});
const splitExternalUrls = materialDownload.splitTextWithExternalUrls ?? ((text: string) => [{ type: "text" as const, value: text }]);
const onExternalClick = materialDownload.handleVillageExternalLinkClick ?? (() => {});
const parseBilibili = materialDownload.parseVillageBilibiliEmbed ?? (() => null);

function formatFocusDuration(seconds: number) {
  const total = Math.max(0, Math.floor(seconds || 0));
  return total >= 3600 ? `${Math.floor(total / 3600)} 小时 ${Math.floor((total % 3600) / 60)} 分钟`
    : total >= 60 ? `${Math.floor(total / 60)} 分 ${total % 60} 秒` : `${total} 秒`;
}

type InlineEpisode = { index: number; page: number; bvid: string; aid: string; cid: string; title: string };

function VillageBilibiliPlayer({ name, embedUrl, videoLabel, bvid, aid, initialPage = 1, onOpened }: {
  name: string;
  embedUrl: string;
  videoLabel: string;
  bvid?: string;
  aid?: string;
  initialPage?: number;
  onOpened?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [seconds, setSeconds] = useState(0);
  const [focused, setFocused] = useState(true);
  const [reloadKey, setReloadKey] = useState(0);
  const [episodes, setEpisodes] = useState<InlineEpisode[]>([]);
  const [lookupUnavailable, setLookupUnavailable] = useState(false);
  const [selectedIndex, setSelectedIndex] = useState(Math.max(1, initialPage));
  const openedOnce = useRef(false);

  useEffect(() => {
    if (!open || typeof fetch !== "function") return;
    const query = bvid ? `bvid=${encodeURIComponent(bvid)}` : aid ? `aid=${encodeURIComponent(aid)}` : "";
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
  }, [aid, bvid, open]);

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

  function toggleOpen() {
    const next = !open;
    setOpen(next);
    if (next && !openedOnce.current) {
      openedOnce.current = true;
      onOpened?.();
    }
  }

  const currentEp = episodes.length > 1 ? (episodes.find(ep => ep.index === selectedIndex) ?? episodes[0]) : null;
  const fallbackPager = episodes.length <= 1 && lookupUnavailable && Boolean(bvid || aid);
  const activeSrc = currentEp
    ? `https://player.bilibili.com/player.html?${currentEp.bvid ? `bvid=${encodeURIComponent(currentEp.bvid)}` : `aid=${encodeURIComponent(currentEp.aid)}`}${currentEp.cid ? `&cid=${encodeURIComponent(currentEp.cid)}` : ""}&page=${currentEp.page || 1}&high_quality=1&danmaku=0&autoplay=1`
    : fallbackPager && selectedIndex !== Math.max(1, initialPage)
      ? `https://player.bilibili.com/player.html?${bvid ? `bvid=${encodeURIComponent(bvid)}` : `aid=${encodeURIComponent(aid || "")}`}&page=${selectedIndex}&high_quality=1&danmaku=0&autoplay=1`
      : embedUrl;
  const fallbackMax = fallbackPager ? Math.min(300, Math.max(50, selectedIndex + 20)) : 0;

  return <div className="village-bilibili-embed">
    <button type="button" className="module-cyan village-material-button" onClick={toggleOpen} aria-expanded={open}>
      {open ? `收起内置视频：${name}` : `内置观看：${name}`} <span aria-hidden="true">{open ? "▴" : "▶"}</span>
    </button>
    {open && <div className="village-bilibili-panel">
      <div className="village-bilibili-toolbar">
        <span className="village-bilibili-status" data-active={focused}>
          {focused ? "专注学习计时中" : "已切出学习窗口 · 计时暂停"}
        </span>
        <span className="village-bilibili-time">本次专注 <strong>{formatFocusDuration(seconds)}</strong></span>
        <span className="village-bilibili-lock">
          锁定 {currentEp ? `P${currentEp.index}/${episodes.length}` : fallbackPager ? `${bvid || `av${aid}`} · P${selectedIndex}` : videoLabel}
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
          title={`${name}（${videoLabel}）`}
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

function MaterialDownload({ taskId, index, name, onOpened }: { taskId: string; index: number; name: string; onOpened?: () => void }) {
  const host = useRef<HTMLDivElement>(null);
  const request = useRef<AbortController | null>(null);
  const prepared = useRef<{ url: string; name: string } | null>(null);
  const [file, setFile] = useState<{ url: string; name: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [failed, setFailed] = useState(false);
  useEffect(() => () => {
    request.current?.abort();
    // Give a just-started download time to consume the Blob if the task closes.
    const url = prepared.current?.url;
    if (url) window.setTimeout(() => URL.revokeObjectURL(url), 60000);
  }, []);

  async function download() {
    if (request.current) return;
    const controller = new AbortController();
    request.current = controller;
    setBusy(true); setFailed(false); setMessage("正在读取文件…");
    try {
      let ready = prepared.current;
      if (!ready) {
        const result = await requestVillageMaterial(taskId, index, controller.signal);
        if (controller.signal.aborted) return;
        ready = { url: URL.createObjectURL(result.blob), name: result.name };
        prepared.current = ready; setFile(ready);
      }
      onOpened?.();
      if (host.current) {
        try {
          startVillageMaterialDownload(ready.url, ready.name, host.current);
          setMessage("已发起下载；如未开始，请点击“下载文件”。");
        } catch {
          setMessage("文件已准备好，请点击“下载文件”保存。");
        }
      }
    } catch (error) {
      if (!controller.signal.aborted) {
        setFailed(true);
        setMessage(error instanceof Error ? error.message : "下载未能开始，请重试。");
      }
    } finally {
      if (!controller.signal.aborted) { request.current = null; setBusy(false); }
    }
  }

  return <div ref={host} className="village-material-download">
    <button type="button" className="module-cyan village-material-button" disabled={busy} onClick={() => void download()} aria-label={`下载学习材料：${name}`}>
      {name} <span aria-hidden="true">↓</span>
    </button>
    <div className={`village-material-feedback${failed ? " is-error" : ""}`} role={failed ? "alert" : "status"} aria-live={failed ? "assertive" : "polite"} aria-atomic="true">
      {message && <span>{message}</span>}
      {file && !busy && <a className="module-cyan" href={file.url} download={file.name}>下载文件 ↓</a>}
    </div>
  </div>;
}

export function VillageTaskMaterials({ task, onOpenMaterial }: { task: VillageTask; onOpenMaterial?: (index: number) => void }) {
  if (!task.materials.length) return <p className="module-small module-muted">本任务未配置额外学习材料。</p>;
  const trackReading = task.completionMode === "learning" && task.status !== "available";
  const opened = task.openedMaterials ?? [];
  return <ul className="village-task-materials">{task.materials.map((material, index) => {
    const externalUrl = material.type === "file" || material.type === "image"
      ? ""
      : normalizeExternalUrl(material.url) || normalizeExternalUrl(material.name);
    const bilibiliEmbed = externalUrl ? parseBilibili(externalUrl) : null;
    const textParts = material.text ? splitExternalUrls(material.text) : [];
    const isRead = opened.includes(index);
    const markRead = () => onOpenMaterial?.(index);
    return <li key={`${task.id}:${task.versionId}:${index}`}>
      {material.type === "file" || material.type === "image"
        ? material.url.endsWith("&stream=1")
          ? <div className="village-material-download">
              <video poster={material.poster || undefined} controls playsInline preload="none" style={{maxWidth:"100%"}} src={material.url + "&inline=1"} aria-label={material.name} onPlay={markRead} />
              <a className="module-cyan" href={material.url} download={material.name} onClick={markRead}>{material.name} ↓</a>
            </div>
          : <MaterialDownload taskId={task.id} index={index} name={material.name} onOpened={markRead} />
        : bilibiliEmbed
          ? <VillageBilibiliPlayer name={material.name || bilibiliEmbed.videoLabel} embedUrl={bilibiliEmbed.embedUrl} videoLabel={bilibiliEmbed.videoLabel} bvid={bilibiliEmbed.bvid} aid={bilibiliEmbed.aid} initialPage={bilibiliEmbed.page} onOpened={markRead} />
          : externalUrl
            ? <a className="module-cyan" href={externalUrl} target="_blank" rel="noopener noreferrer"
                onClick={event => { markRead(); onExternalClick(event, externalUrl); }}>{material.name} ↗</a>
            : <strong onClick={markRead}>{material.name}</strong>}
      {trackReading && <span className={`village-material-read-pill${isRead ? " is-read" : ""}`}>{isRead ? "已阅读" : "待阅读"}</span>}
      {material.text && <p style={{ whiteSpace: "pre-wrap" }}>{textParts.map((part, partIndex) => {
        if (part.type === "link" && part.href) {
          const inlineBili = parseBilibili(part.href);
          if (inlineBili) {
            return <VillageBilibiliPlayer key={partIndex} name={inlineBili.videoLabel} embedUrl={inlineBili.embedUrl} videoLabel={inlineBili.videoLabel} bvid={inlineBili.bvid} aid={inlineBili.aid} initialPage={inlineBili.page} onOpened={markRead} />;
          }
          return <a key={partIndex} className="module-cyan" href={part.href} target="_blank" rel="noopener noreferrer"
            onClick={event => { markRead(); onExternalClick(event, part.href); }}>{part.value}</a>;
        }
        return part.value;
      })}</p>}
    </li>;
  })}</ul>;
}
