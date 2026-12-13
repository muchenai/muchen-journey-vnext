"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { handleExternalAnchorClick } from "@/lib/academy-learning-media";

type Target = {scope: "academy" | "village" | "legacy"; courseId: string; revision: number; materialId: string};
type Reading = {id: string; started: Promise<void>; stopping: boolean; sending: boolean; left: boolean};
type Snapshot = {active: boolean; seconds: number};

export function studyDuration(seconds: number) {
  const total = Math.max(0, Math.floor(seconds || 0));
  return total >= 3600 ? `${Math.floor(total/3600)} 小时 ${Math.floor(total%3600/60)} 分钟`
    : total >= 60 ? `${Math.floor(total/60)} 分 ${total%60} 秒` : `${total} 秒`;
}

export function ExternalLinkStudy({target, href, label, savedSeconds, onOpen, startRef}: {
  target: Target; href: string; label: string; savedSeconds: number; onOpen?: () => void;
  startRef?: React.RefObject<(() => void) | null>;
}) {
  const [seconds, setSeconds] = useState(savedSeconds);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState("");
  const link = useRef<HTMLAnchorElement>(null);
  const reading = useRef<Reading | null>(null);
  const owner = useRef(target);
  const mounted = useRef(true);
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
    document.addEventListener("visibilitychange", visibility);
    return () => {
      mounted.current = false;
      window.clearInterval(ticker);
      window.removeEventListener("blur", blur);
      window.removeEventListener("focus", focus);
      window.removeEventListener("pagehide", end);
      document.removeEventListener("visibilitychange", visibility);
      end();
    };
  }, [send, stop]);

  return <div className="academy-link-actions">
    <a ref={link} href={href} target="_blank" rel="noopener noreferrer" className="module-secondary"
      onClick={event => handleExternalAnchorClick(event, href, start)}>
      {label} ↗
    </a>
    {running && <button type="button" className="module-secondary" onClick={() => void stop()}>
      结束本次计时
    </button>}
    <p>此外链已累计 {studyDuration(Math.max(seconds, savedSeconds))}{running ? " · 计时中" : ""}</p>
    <small>按外链打开时长统计。请保留课程页，返回课程页或长时间断线都会暂停计时。</small>
    {error && <p role="alert" className="academy-error">{error}</p>}
  </div>;
}
