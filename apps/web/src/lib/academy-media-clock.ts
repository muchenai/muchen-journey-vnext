export const academySpeeds = [0.5, 0.75, 1, 1.25, 1.5, 2] as const;
export function supportedSpeed(rate: number) {
  return academySpeeds.some(speed => speed === rate);
}

// Media movement is evidence of viewing, time spent on the page alone is not.
export class MediaClock {
  private position: number;
  private rate: number;
  private stamp: number;
  private measured = 0;
  private readonly started: number;

  constructor(position: number, rate: number, now: number) {
    this.position = position;
    this.rate = rate;
    this.stamp = this.started = now;
  }

  sample(position: number, rate: number, now: number) {
    const elapsed = Math.max(0, now - this.stamp);
    const movement = position - this.position;
    if (movement > 0 && supportedSpeed(this.rate) && movement <= elapsed / 1000 * this.rate + 0.35) {
      this.measured += Math.min(movement * 1000 / this.rate, elapsed + 60);
    }
    this.position = position;
    this.stamp = now;
    this.rate = rate;
    return Math.floor(Math.max(0, Math.min(this.measured, now - this.started)));
  }
}

export type PlaybackTarget = {scope: "academy" | "legacy" | "village"; courseId: string; revision: number; materialId: string};
export type MediaPhase = "ready" | "playing" | "paused" | "waiting" | "away" | "ended" | "interrupted";
type Checkpoint = { active: boolean; totalMs: number; sessionMs: number };
type Interval = { id: string; clock: MediaClock; base: number; played: number; reported: number; finished: boolean };
type Observer = {
  target: PlaybackTarget;
  initialSeconds: number;
  // This value changes as other tasks in the same chapter are studied.
  required: () => number;
  onStart: () => void;
  onTime: (seconds: number) => void;
  onPhase: (phase: MediaPhase) => void;
  onFailure: (message: string) => void;
};

export class AcademyMediaTimer {
  private pending = Promise.resolve();
  private total: number;
  private confirmed: number;
  private current: Interval | null = null;
  private latest: Interval | null = null;
  private manualPause = false;
  private lastDisplayed: number;

  constructor(private readonly observer: Observer) {
    this.confirmed = this.total = observer.initialSeconds * 1000;
    this.lastDisplayed = observer.initialSeconds;
  }

  private show(ms: number) {
    // A live estimate must not unlock an assignment until the API saved it.
    const required = this.observer.required();
    const next = required > 0 && this.confirmed < required * 1000
      ? Math.min(required - 1, Math.floor(ms / 1000)) : Math.floor(ms / 1000);
    if (this.lastDisplayed === next) return;
    this.lastDisplayed = next;
    this.observer.onTime(next);
  }

  // Keep start/stop ordered even when the user resumes or switches episodes
  // before the previous request has come back.
  private send(interval: Interval, action: "start" | "heartbeat" | "stop") {
    const playedMs = interval.played;
    interval.reported = playedMs;
    this.pending = this.pending.then(async () => {
      if (interval.finished) return;
      const response = await fetch("/api/learner/course-link-time", {
        method:"POST", credentials:"same-origin", cache:"no-store", keepalive:true,
        headers:{"Content-Type":"application/json"},
        body:JSON.stringify({...this.observer.target, sessionId:interval.id, action, playedMs}),
      });
      const result: Checkpoint & {error?: string} = await response.json();
      if (!response.ok || !Number.isFinite(result.totalMs) || !Number.isFinite(result.sessionMs)) {
        throw new Error(result.error || "无法保存视频学习时长。");
      }
      interval.base = result.totalMs - result.sessionMs;
      this.confirmed = result.totalMs;
      if (action === "start" && result.active) this.observer.onStart();
      // A delayed start or heartbeat must not rewind a paused or newer episode.
      if (this.latest !== interval || (!this.current && action !== "stop")) return;
      if (this.current === interval && !result.active) {
        this.current = null;
        this.observer.onPhase("interrupted");
        this.observer.onFailure("学习计时已中断，请重新播放。已保存的时长会保留。");
      }
      this.total = result.totalMs;
      this.show(this.current ? interval.base + interval.played : result.totalMs);
      if (action !== "start") window.dispatchEvent(new Event("course-link-time-saved"));
    }).catch(() => {
      interval.finished = true;
      if (this.latest !== interval) return;
      this.total = this.confirmed;
      this.show(this.total);
      if (this.current === interval) {
        this.current = null;
        this.observer.onPhase("interrupted");
      }
      this.observer.onFailure("学习计时同步中断，请检查网络后重新播放。已保存的时长会保留。");
    });
  }

  setManualPause(video: HTMLVideoElement, paused: boolean) {
    this.manualPause = paused;
    if (paused) this.stop(video, "paused");
    else this.start(video);
  }

  private start(video: HTMLVideoElement) {
    if (this.current || this.manualPause || document.hidden || !document.hasFocus() ||
        video.paused || video.ended || video.seeking || video.readyState < 3) return;
    this.current = this.latest = {
      id:crypto.randomUUID(), base:this.total, played:0, reported:0, finished:false,
      clock:new MediaClock(video.currentTime, video.playbackRate, performance.now()),
    };
    this.observer.onPhase("playing");
    this.send(this.current, "start");
  }

  private sample(video: HTMLVideoElement, final = false) {
    const interval = this.current;
    if (!interval || video.seeking) return;
    interval.played = interval.clock.sample(video.currentTime, video.playbackRate, performance.now());
    const actual = interval.base + interval.played;
    this.show(actual);
    const required = this.observer.required() * 1000;
    const crossesGate = this.confirmed < required && actual >= required &&
      (interval.base + interval.reported < required || interval.played - interval.reported >= 1000);
    if (!final && (crossesGate || interval.played - interval.reported >= 10000)) this.send(interval, "heartbeat");
  }

  private stop(video: HTMLVideoElement, phase: MediaPhase) {
    const interval = this.current;
    if (interval) {
      this.sample(video, true);
      this.total = interval.base + interval.played;
      this.current = null;
      this.send(interval, "stop");
    }
    this.observer.onPhase(phase);
  }

  attach(video: HTMLVideoElement) {
    const away = () => document.hidden || !document.hasFocus();
    const leave = () => {
      if (video.paused && !this.current) return;
      this.stop(video, "away");
      video.pause();
    };
    const resume = () => {
      if (away()) { leave(); return; }
      this.start(video);
    };
    const paused = () => this.stop(video, video.ended ? "ended" : away() ? "away" : "paused");
    const buffering = () => { if (!video.paused) this.stop(video, "waiting"); };
    const update = () => {
      if (!this.current) return;
      if (away()) leave();
      else if (video.paused || video.ended) paused();
      else if (video.seeking || video.readyState < 3) buffering();
      else this.sample(video);
    };
    const visibility = () => { if (document.hidden) leave(); };
    const events: Record<string, () => void> = {
      playing:resume, pause:paused, ended:paused, waiting:buffering, seeking:buffering,
      seeked:resume, timeupdate:update, ratechange:update, error:paused, emptied:paused,
      stalled:() => { if (video.readyState < 3) buffering(); },
    };
    for (const [name, handler] of Object.entries(events)) video.addEventListener(name, handler);
    document.addEventListener("visibilitychange", visibility);
    window.addEventListener("pagehide", leave);
    window.addEventListener("blur", leave);
    const ticker = window.setInterval(update, 250);
    resume();
    return () => {
      window.clearInterval(ticker);
      for (const [name, handler] of Object.entries(events)) video.removeEventListener(name, handler);
      document.removeEventListener("visibilitychange", visibility);
      window.removeEventListener("pagehide", leave);
      window.removeEventListener("blur", leave);
      if (this.current) this.stop(video, "paused");
      video.pause();
    };
  }
}
