import type { BilibiliEmbed } from "@/lib/academy-learning-media";

export type BilibiliEpisode = {
  index: number;
  page: number;
  bvid: string;
  aid: string;
  cid: string;
  title: string;
  durationSeconds: number;
};

export function studyDuration(seconds: number) {
  const total = Math.max(0, Math.floor(seconds || 0));
  return total >= 3600 ? `${Math.floor(total/3600)} 小时 ${Math.floor(total%3600/60)} 分钟`
    : total >= 60 ? `${Math.floor(total/60)} 分 ${total%60} 秒` : `${total} 秒`;
}

export function episodeClock(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds || 0));
  if (!total) return "";
  const hrs = Math.floor(total / 3600);
  const mins = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  const pad = (n: number) => String(n).padStart(2, "0");
  return hrs > 0 ? `${hrs}:${pad(mins)}:${pad(secs)}` : `${pad(mins)}:${pad(secs)}`;
}

export function buildEpisodeEmbedUrl(episode: Pick<BilibiliEpisode, "bvid" | "aid" | "cid" | "page">, autoplay = true): string {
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

export function buildFallbackPageEmbedUrl(base: BilibiliEmbed, page: number, autoplay = true): string {
  return buildEpisodeEmbedUrl({ bvid:base.bvid || "", aid:base.aid || "", cid:"", page:Math.max(1, page) }, autoplay);
}

export function BilibiliFallbackPager({page, onChange}: {page:number; onChange:(page: number) => void}) {
  const max = Math.min(300, Math.max(50, page + 20));
  return <>
    <button type="button" className="module-secondary" disabled={page <= 1}
      onClick={() => onChange(page - 1)}>← 上一集</button>
    <select className="academy-embedded-fallback-select" aria-label="快速选集" value={page}
      onChange={event => onChange(Number(event.target.value))}>
      {Array.from({length:max}, (_, i) => i + 1).map(p =>
        <option key={p} value={p}>{`第 ${p} 集 (P${p})`}</option>)}
    </select>
    <button type="button" className="module-secondary" disabled={page >= 300}
      onClick={() => onChange(page + 1)}>下一集 →</button>
  </>;
}

export function BilibiliEpisodeList({episodes,activeEpisode,episodeMode,selectEpisode}: {
  episodes: BilibiliEpisode[]; activeEpisode: BilibiliEpisode | null;
  episodeMode: "single" | "pages" | "season"; selectEpisode: (index: number) => void;
}) {
  return <aside className="academy-embedded-episodes" aria-label="课程选集列表">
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
  </aside>;
}
