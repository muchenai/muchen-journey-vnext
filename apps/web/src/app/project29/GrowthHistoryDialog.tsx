import { useCallback, useEffect, useId, useRef, useState } from "react";
import { JourneyDialogSurface } from "./JourneyDialogSurface";
import { pointNames } from "./VillageTaskCard";
import { formatGrowthCount, formatGrowthDelta, readGrowthPage, watchPendingExchange, type GrowthEntry, type GrowthPage } from "./profileGrowth";

export function GrowthHistoryContent({ page, loading, error, onRetry, onMore }: {
  page: GrowthPage | null;
  loading: boolean;
  error: string;
  onRetry: () => void;
  onMore: () => void;
}) {
  const [expandedId, setExpandedId] = useState<string | null>(null);
  return <div className="profile-growth-content" aria-busy={loading}>
    {page && <p className="profile-growth-count">共 {page.total.toLocaleString("zh-CN")} 条记录 · 按时间倒序</p>}
    <div className="profile-growth-scroll" role="region" aria-label="成长记录，可上下滚动" tabIndex={0}>
    {error && <div className="profile-growth-error" role="alert"><p>{error}</p><button className="module-secondary" disabled={loading} onClick={onRetry}>重新读取</button></div>}
    {!page && loading && <p className="profile-growth-empty" role="status">正在读取成长明细…</p>}
    {page && page.items.length === 0 && !error && <div className="profile-growth-empty"><h3>还没有成长记录</h3><p>获得学习奖励、兑换商城积分或徽章后，相关记录会显示在这里。</p></div>}
    {page && page.items.length > 0 && <>
      <ol className="profile-growth-list">{page.items.map(item => <GrowthHistoryRow key={item.id} item={item}
        expanded={expandedId === item.id} onToggle={() => setExpandedId(current => current === item.id ? null : item.id)} />)}</ol>
      <div className="profile-growth-pagination">
        {page.hasMore ? <button className="module-secondary" disabled={loading} onClick={onMore}>{loading ? "正在读取…" : "加载更多"}</button>
          : <span>已显示全部成长记录</span>}
      </div>
    </>}
    </div>
  </div>;
}

function GrowthHistoryRow({ item, expanded, onToggle }: { item: GrowthEntry; expanded: boolean; onToggle: () => void }) {
  const detailId = useId();
  const at = new Date(item.occurredAt).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
  const pointTypes = new Set(item.badgePoints.filter(point => point.points !== 0).map(point => point.id)).size;
  const exchangeLabel = item.settlementStatus === "pending" ? "待入账"
    : item.settlementStatus === "credited" ? "已入账"
    : item.settlementStatus === "failed" ? "入账失败，经验已退回" : "Journey 兑换记录";
  const exchangePoints = item.settlementStatus === "credited" ? formatGrowthDelta(item.mallPoints!) : formatGrowthCount(item.mallPoints);
  const summary = item.kind === "medal_redemption"
    ? `获得 1 枚徽章${pointTypes ? ` · 消耗 ${pointTypes} 类徽章点` : ""}`
    : [item.xp ? `${formatGrowthDelta(item.xp)} XP` : "", item.kind === "mall_exchange" ? `${exchangePoints} 积分 · ${exchangeLabel}` : "", pointTypes ? `${pointTypes} 类徽章点` : ""].filter(Boolean).join(" · ");
  return <li className="profile-growth-entry">
    <button type="button" className="profile-growth-toggle" aria-expanded={expanded} aria-controls={detailId} onClick={onToggle}>
      <span className="profile-growth-entry-heading"><span className="module-tag">{item.module} · {{ task_reward: "学习奖励", medal_redemption: "获得徽章", offline_grant: "经验发放", course_reward: "学习奖励", mall_exchange: "积分兑换" }[item.kind]}</span><time dateTime={item.occurredAt}>{at}</time></span>
      <span className="profile-growth-summary"><strong>{item.title}</strong><span className="profile-growth-chevron" aria-hidden="true">{expanded ? "−" : "+"}</span></span>
      <span className="profile-growth-overview">{summary || "查看奖励明细"}<span>{expanded ? "收起详情" : "展开详情"}</span></span>
    </button>
    <div id={detailId} className="profile-growth-details" hidden={!expanded}>
    <p className="profile-growth-method">{item.method}{item.medal ? ` · 已获得「${item.medal.name}」` : ""}</p>
    <div className="profile-growth-changes">
      {item.xp !== 0 && <span data-direction={item.xp > 0 ? "gain" : "cost"}><b>{formatGrowthDelta(item.xp)} XP</b><small>{item.settlementStatus === "pending" ? "兑换暂占经验" : "经验值"}</small></span>}
      {item.settlementStatus === "failed" && <span><b>{formatGrowthCount(item.spentXp)} XP</b><small>已退回经验</small></span>}
      {item.kind === "mall_exchange" && <span data-direction={item.settlementStatus === "credited" ? "gain" : undefined}><b>{exchangePoints} 积分</b><small>{exchangeLabel}</small></span>}
      {item.badgePoints.filter(point => point.points !== 0).map(point => <span key={point.id} data-direction={point.points > 0 ? "gain" : "cost"}><b>{formatGrowthDelta(point.points)} 点</b><small>{pointNames[point.id] || point.id}徽章点</small></span>)}
    </div>
    </div>
  </li>;
}

export function GrowthHistoryDialog({ onClose, onRefreshSummary }: { onClose: () => void; onRefreshSummary?: () => void }) {
  const modal = useRef<HTMLDialogElement>(null);
  const pending = useRef<AbortController | null>(null);
  const [page, setPage] = useState<GrowthPage | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const nextOffset = useRef(0);
  const requestedOffset = useRef(0);
  const load = useCallback(async (offset: number) => {
    if (pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    requestedOffset.current = offset;
    setLoading(true); setError("");
    try {
      const result = await readGrowthPage(offset, controller.signal);
      if (controller.signal.aborted) return;
      nextOffset.current = result.nextOffset ?? offset;
      setPage(previous => offset === 0 || !previous ? result : {
        ...result,
        items: [...previous.items, ...result.items.filter(item => !previous.items.some(old => old.id === item.id))],
      });
    } catch (failure) {
      if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : "成长明细读取失败，请重试。");
    } finally {
      if (!controller.signal.aborted) { pending.current = null; setLoading(false); }
    }
  }, []);
  useEffect(() => {
    const element = modal.current;
    element?.showModal();
    const initial = window.setTimeout(() => void load(0), 0);
    return () => { window.clearTimeout(initial); pending.current?.abort(); pending.current = null; element?.close(); };
  }, [load]);
  const pendingIds = page?.items.filter(item => item.settlementStatus === "pending").map(item => item.id).join("|") ?? "";
  useEffect(() => {
    if (!pendingIds) return;
    const watched = new Set(pendingIds.split("|"));
    let offset = 0;
    return watchPendingExchange(async signal => {
      if (pending.current) return true;
      const result = await readGrowthPage(offset, signal, "mall_exchange");
      if (signal.aborted) return false;
      const matches = result.items.filter(item => watched.has(item.id) && item.kind === "mall_exchange");
      for (const item of matches) watched.delete(item.id);
      offset = watched.size ? result.nextOffset ?? 0 : 0;
      if (!offset) for (const id of pendingIds.split("|")) watched.add(id);
      const settled = new Map(matches.filter(item => item.settlementStatus === "credited" || item.settlementStatus === "failed")
        .map(item => [item.id, item]));
      if (settled.size) {
        setPage(previous => previous && { ...previous, items: previous.items.map(item =>
          item.settlementStatus === "pending" ? settled.get(item.id) ?? item : item) });
        onRefreshSummary?.();
      }
      return true;
    });
  }, [pendingIds, onRefreshSummary]);
  const refresh = () => { if (pending.current) return; onRefreshSummary?.(); void load(0); };
  return <dialog ref={modal} className="module-dialog journey-dialog profile-growth-dialog" aria-labelledby="profile-growth-title" aria-describedby="profile-growth-description" onCancel={onClose}>
    <JourneyDialogSurface>
      <div className="module-dialog-heading"><span className="badge-eyebrow">MY GROWTH RECORDS</span><button onClick={onClose} aria-label="关闭成长明细">关闭 ×</button></div>
      <div className="profile-growth-heading"><h2 id="profile-growth-title">成长明细</h2><button className="module-secondary" disabled={loading} onClick={refresh}>刷新记录</button></div>
      <p id="profile-growth-description">查看经验和徽章点的来源，以及商城积分和徽章的兑换记录。</p>
      <GrowthHistoryContent page={page} loading={loading} error={error} onRetry={() => void load(requestedOffset.current)} onMore={() => void load(nextOffset.current)} />
    </JourneyDialogSurface>
  </dialog>;
}
