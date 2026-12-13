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
        : externalUrl
          ? <a className="module-cyan" href={externalUrl} target="_blank" rel="noopener noreferrer"
              onClick={event => { markRead(); onExternalClick(event, externalUrl); }}>{material.name} ↗</a>
          : <strong onClick={markRead}>{material.name}</strong>}
      {trackReading && <span className={`village-material-read-pill${isRead ? " is-read" : ""}`}>{isRead ? "已阅读" : "待阅读"}</span>}
      {material.text && <p style={{ whiteSpace: "pre-wrap" }}>{textParts.map((part, partIndex) =>
        part.type === "link" && part.href
          ? <a key={partIndex} className="module-cyan" href={part.href} target="_blank" rel="noopener noreferrer"
              onClick={event => { markRead(); onExternalClick(event, part.href); }}>{part.value}</a>
          : part.value)}</p>}
    </li>;
  })}</ul>;
}
