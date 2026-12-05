export type ProfileWallet = {
  xp: number;
  availableXp: number;
  redeemedXp: number;
  reservedXp?: number;
  mallPoints?: number;
  mallExchangeAvailable?: boolean;
  mallExchangeMode?: "local" | "company" | "closed";
  exchangeAccountId?: string;
  ownedMedalCount: number;
  badgeBalances: Record<string, number>;
};

export type GrowthEntry = {
  id: string;
  kind: "task_reward" | "medal_redemption" | "offline_grant" | "course_reward" | "mall_exchange";
  occurredAt: string;
  module: string;
  title: string;
  taskId?: string;
  xp: number;
  mallPoints?: number;
  settlementStatus?: SettlementStatus;
  spentXp?: number;
  badgePoints: { id: string; points: number }[];
  medal?: { id: string; name: string };
  method: string;
};

export type GrowthPage = {
  items: GrowthEntry[];
  total: number;
  hasMore: boolean;
  nextOffset: number | null;
};

const record = (value: unknown): value is Record<string, unknown> => value !== null && typeof value === "object" && !Array.isArray(value);
const count = (value: unknown): value is number => typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
const integer = (value: unknown): value is number => typeof value === "number" && Number.isSafeInteger(value);

export const XP_PER_GROWTH_LEVEL = 500;
export const XP_PER_MALL_POINT = 10;

type SettlementStatus = "pending" | "credited" | "failed";

export function parseSettlementStatus(value: unknown): SettlementStatus | undefined {
  if (value === undefined || value === "pending" || value === "credited" || value === "failed") return value;
  throw new Error("兑换状态尚未确认。");
}

function validExchangeEntry(item: Record<string, unknown>): boolean {
  const status = parseSettlementStatus(item.settlementStatus);
  if (!count(item.mallPoints) || item.mallPoints < 1) return false;
  const cost = item.mallPoints * XP_PER_MALL_POINT;
  if (!Number.isSafeInteger(cost) || (item.spentXp !== undefined && item.spentXp !== cost)) return false;
  return status === "failed" ? item.xp === 0 && item.spentXp === cost : item.xp === -cost;
}

// Levels use lifetime task rewards, independently of any spendable XP balance.
export function profileGrowthLevel(lifetimeXp: number | undefined) {
  if (!count(lifetimeXp)) return null;
  const level = Math.floor(lifetimeXp / XP_PER_GROWTH_LEVEL) + 1;
  const progress = lifetimeXp % XP_PER_GROWTH_LEVEL;
  return {
    level,
    nextLevel: level + 1,
    title: level <= 2 ? "成长探索者" : "成长实践者",
    progress,
    step: XP_PER_GROWTH_LEVEL,
    remaining: XP_PER_GROWTH_LEVEL - progress,
  };
}

export function parseProfileWallet(value: unknown): ProfileWallet {
  if (!record(value) || !count(value.xp) || !count(value.availableXp) || !count(value.redeemedXp)
    || (value.mallPoints !== undefined && !count(value.mallPoints))
    || (value.reservedXp !== undefined && !count(value.reservedXp))
    || (value.mallExchangeMode !== undefined && value.mallExchangeMode !== "local"
      && value.mallExchangeMode !== "company" && value.mallExchangeMode !== "closed")
    || (value.exchangeAccountId !== undefined && (typeof value.exchangeAccountId !== "string" || !value.exchangeAccountId))
    || !count(value.ownedMedalCount) || !record(value.badgeBalances)
    || !Object.values(value.badgeBalances).every(integer)) {
    throw new Error("成长数据不完整，请重新加载。");
  }
  return value as ProfileWallet;
}

export function parseGrowthPage(value: unknown): GrowthPage {
  if (!record(value) || !count(value.total) || typeof value.hasMore !== "boolean"
    || !(value.nextOffset === null || count(value.nextOffset)) || !Array.isArray(value.items)) {
    throw new Error("成长明细读取失败，请重试。");
  }
  for (const item of value.items) {
    if (!record(item) || typeof item.id !== "string" || !item.id
      || !["task_reward", "medal_redemption", "offline_grant", "course_reward", "mall_exchange"].includes(String(item.kind))
      || (item.kind === "mall_exchange" && !validExchangeEntry(item))
      || typeof item.occurredAt !== "string" || !Number.isFinite(Date.parse(item.occurredAt))
      || typeof item.title !== "string" || typeof item.module !== "string" || typeof item.method !== "string"
      || !integer(item.xp) || !Array.isArray(item.badgePoints)
      || !item.badgePoints.every(point => record(point) && typeof point.id === "string" && integer(point.points))
      || (item.medal !== undefined && (!record(item.medal) || typeof item.medal.id !== "string" || typeof item.medal.name !== "string"))) {
      throw new Error("成长明细数据不完整，请重试。");
    }
  }
  if (value.hasMore && (!count(value.nextOffset) || value.nextOffset === 0)) throw new Error("成长明细分页异常，请重新加载。");
  return value as GrowthPage;
}

export async function readGrowthPage(offset: number, signal: AbortSignal, kind?: "mall_exchange"): Promise<GrowthPage> {
  if (!count(offset)) throw new Error("成长明细分页异常，请重新加载。");
  const response = await fetch(`/api/learner/profile/history?offset=${offset}&limit=20${kind ? "&kind=mall_exchange" : ""}`, {
    credentials: "same-origin", cache: "no-store", signal,
  });
  const data: unknown = await response.json();
  if (!response.ok) throw new Error(record(data) && typeof data.error === "string" ? data.error : "成长明细读取失败，请重试。");
  const page = parseGrowthPage(data);
  if (page.hasMore && page.nextOffset! <= offset) throw new Error("成长明细分页异常，请重新加载。");
  return page;
}

/** Only one foreground read at a time. A prolonged company settlement is checked once per minute. */
export function watchPendingExchange(check: (signal: AbortSignal) => Promise<boolean>) {
  const delays = [2000, 3000, 5000, 10000, 20000, 60000];
  const controller = new AbortController();
  let timer: number | undefined;
  let checks = 0;
  let reading = false;
  let lastRead = 0;
  function stop() {
    controller.abort();
    window.clearTimeout(timer);
    document.removeEventListener("visibilitychange", visibility);
  }
  function schedule(delay: number) {
    window.clearTimeout(timer);
    if (!document.hidden && !controller.signal.aborted && !reading) timer = window.setTimeout(read, delay);
  }
  async function read() {
    if (document.hidden || controller.signal.aborted || reading) return;
    reading = true;
    lastRead = Date.now();
    try {
      if (!await check(controller.signal)) { stop(); return; }
    } catch { /* Read failures leave the exchange pending until the next observation. */ }
    finally { reading = false; }
    checks++;
    schedule(delays[Math.min(checks, delays.length - 1)]);
  }
  function visibility() { schedule(Math.max(0, lastRead + delays[0] - Date.now())); }
  document.addEventListener("visibilitychange", visibility);
  schedule(delays[0]);
  return stop;
}

export const formatGrowthCount = (value: number | undefined) => typeof value === "number" && Number.isFinite(value) ? value.toLocaleString("zh-CN") : "—";
export const formatGrowthDelta = (value: number) => `${value > 0 ? "+" : value < 0 ? "−" : ""}${Math.abs(value).toLocaleString("zh-CN")}`;
