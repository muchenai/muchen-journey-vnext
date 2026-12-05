import { useEffect, useRef, useState, type FormEvent } from "react";
import { ModuleIcon, ModulePanel } from "./ModuleShell";
import { formatGrowthCount, parseProfileWallet, parseSettlementStatus, readGrowthPage, watchPendingExchange, XP_PER_MALL_POINT, type ProfileWallet } from "./profileGrowth";

type ExchangeRequest = { key: string; points: number };

function readUnconfirmed(storageKey: string): ExchangeRequest | null {
  if (!storageKey || typeof window === "undefined") return null;
  try {
    const saved = JSON.parse(window.sessionStorage.getItem(storageKey) ?? "null");
    return saved && typeof saved.key === "string" && /^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/i.test(saved.key)
      && Number.isSafeInteger(saved.points) && saved.points > 0 ? saved : null;
  } catch { return null; }
}

function storeUnconfirmed(storageKey: string, order: ExchangeRequest | null) {
  if (!storageKey) return;
  try {
    if (order) window.sessionStorage.setItem(storageKey, JSON.stringify(order));
    else window.sessionStorage.removeItem(storageKey);
  } catch { /* The active form can still retry the same order when tab storage is unavailable. */ }
}

function settlementMessage(status: "credited" | "failed", points: number) {
  return status === "credited" ? `${formatGrowthCount(points)} 商城积分已到账，可在公司商城查看余额。`
    : `本次入账失败，${formatGrowthCount(points * XP_PER_MALL_POINT)} 经验已退回。`;
}

export function ProfileExchange({ wallet, onExchanged, refresh, showHistory, historyOpen = false }: {
  wallet: ProfileWallet | null;
  onExchanged: (updated: ProfileWallet) => void;
  refresh: () => void;
  showHistory: () => void;
  historyOpen?: boolean;
}) {
  const storageKey = wallet?.exchangeAccountId ? `journey.exchange.${wallet.exchangeAccountId}` : "";
  const [unconfirmed, setUnconfirmed] = useState(() => readUnconfirmed(storageKey));
  const [amount, setAmount] = useState("1");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [awaiting, setAwaiting] = useState<{ id: string; points: number } | null>(null);
  const pending = useRef(false);
  const hasTotal = wallet?.mallPoints !== undefined;
  const enabled = hasTotal && (wallet.mallExchangeAvailable === true || unconfirmed !== null);
  const maximum = Math.floor((wallet?.availableXp ?? 0) / XP_PER_MALL_POINT);
  const points = unconfirmed?.points ?? Number(amount);
  const valid = unconfirmed !== null || (Number.isSafeInteger(points) && points > 0 && points <= maximum);

  useEffect(() => {
    if (!awaiting || historyOpen) return;
    let offset = 0;
    return watchPendingExchange(async signal => {
      const page = await readGrowthPage(offset, signal, "mall_exchange");
      if (signal.aborted) return false;
      const order = page.items.find(row => row.kind === "mall_exchange" && row.id === `mall_exchange:${awaiting.id}` && row.mallPoints === awaiting.points);
      if (!order) offset = page.nextOffset ?? 0;
      if (order?.settlementStatus !== "credited" && order?.settlementStatus !== "failed") return true;
      setMessage(settlementMessage(order.settlementStatus, awaiting.points));
      setAwaiting(null);
      refresh();
      return false;
    });
  }, [awaiting, refresh, historyOpen]);

  function remember(order: ExchangeRequest | null) {
    setUnconfirmed(order);
    storeUnconfirmed(storageKey, order);
  }

  async function exchange(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!enabled || !valid || pending.current) return;
    pending.current = true;
    setBusy(true);
    setMessage("");
    setAwaiting(null);
    try {
      const order = unconfirmed ?? { key: crypto.randomUUID(), points };
      remember(order);
      const response = await fetch("/api/learner/experience", {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json", "Idempotency-Key": order.key },
        body: JSON.stringify({ points }),
      });
      const receipt = await response.json();
      if (!response.ok) {
        if (response.status >= 400 && response.status < 500 && ![408, 429].includes(response.status)) {
          // A change of login or permissions cannot confirm an earlier attempt.
          if (!unconfirmed || ![401, 403].includes(response.status)) remember(null);
          setMessage(typeof receipt?.error === "string" ? receipt.error : "请求未获受理，请查看兑换记录。");
          refresh();
          return;
        }
        throw new Error();
      }
      const updated = parseProfileWallet(receipt.wallet);
      const status = parseSettlementStatus(receipt.settlementStatus);
      if (receipt.points !== undefined && receipt.points !== points) throw new Error();
      const quantity = formatGrowthCount(points);
      const result = status === "credited" || status === "failed" ? settlementMessage(status, points)
        : status === "pending" ? `${quantity} 积分待入账，可在兑换记录中查看进度。`
        : updated.mallExchangeMode === "local" ? `本地试兑成功，${quantity} 积分仅记录在本机。`
        : `Journey 已记录本次兑换的 ${quantity} 积分。`;
      remember(null);
      onExchanged(updated);
      if (status === "pending" && typeof receipt.id === "string" && receipt.id && updated.mallExchangeMode !== "local")
        setAwaiting({ id: receipt.id, points });
      setAmount("");
      setMessage(result);
    } catch {
      setMessage("兑换结果尚未确认，请重新确认这笔兑换。");
      refresh();
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  const exchangeControls = <>
    <label>兑换积分数<input type="number" min={1} max={unconfirmed ? undefined : maximum} step={1} value={unconfirmed?.points ?? amount}
      readOnly={!enabled || !!unconfirmed} disabled={enabled && (busy || (!unconfirmed && maximum === 0))}
      onChange={event => { if (!unconfirmed && !pending.current) { setAmount(event.target.value); setMessage(""); } }} /></label>
    <small>{unconfirmed ? "再次确认会沿用本次兑换单号。" : `当前最多可兑换 ${formatGrowthCount(maximum)} 积分`}</small>
    {enabled
      ? <button className="module-primary" disabled={busy || !valid}>{busy ? "正在确认…" : unconfirmed ? "重新确认这笔兑换" : valid ? `使用 ${formatGrowthCount(points * XP_PER_MALL_POINT)} 经验兑换 ${formatGrowthCount(points)} 积分` : "兑换商城积分"}</button>
      : <button type="button" className="module-primary" onClick={() => setMessage("暂未开放")}>经验兑换商城积分</button>}
  </>;
  return <ModulePanel className="profile-mall-points">
    <div className="module-row"><div><span className="badge-eyebrow">MUCHEN REWARDS</span><h3>沐晨商城积分</h3></div><ModuleIcon file="d7bdc" size={28}/></div>
    <div className="profile-mall-number"><strong>{formatGrowthCount(wallet?.mallPoints)}</strong><span>{hasTotal ? "Journey 累计兑换积分" : wallet ? "暂未开放" : "累计兑换积分待读取"}</span></div>
    {hasTotal && <>
      {wallet.mallExchangeMode === "local" && <div className="profile-exchange-rate">本地试兑（仅记录本机积分）</div>}
      <div className="profile-exchange-rate"><span>兑换比例</span><b>{XP_PER_MALL_POINT} 经验 = 1 商城积分</b></div>
      {enabled ? <form onSubmit={exchange} className="xp-exchange-form">{exchangeControls}</form>
        : <div className="xp-exchange-form">{exchangeControls}</div>}
      <button className="profile-exchange-history" onClick={showHistory}>查看成长与兑换记录</button>
    </>}
    {message && <p role="status">{message}</p>}
  </ModulePanel>;
}
