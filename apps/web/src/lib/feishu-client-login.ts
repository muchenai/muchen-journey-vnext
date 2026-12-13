// Pinned official SDK, served with Journey so client login does not depend on
// a second network connection to a third-party CDN. See vendor/feishu/SOURCE.md.
const SDK_URL = "/vendor/feishu/h5-js-sdk-1.5.26.csp.js";
let loginInFlight: Promise<void> | undefined;
type Authorization = { code: string; state?: string };
type FeishuWindow = Window & {
  h5sdk?: { ready(callback: () => void): void; error(callback: () => void): void };
  tt?: { requestAccess(options: {
    appID: string; scopeList: string[]; state: string;
    success(result: Authorization): void; fail(result?: { errCode?: number; errno?: number }): void;
  }): void };
};

class ClientLoginError extends Error {
  constructor(readonly stage: string, readonly detail: string) { super(detail); }
}

async function atStage<T>(stage: string, action: () => Promise<T>): Promise<T> {
  try { return await action(); }
  catch (error) {
    const message = error instanceof Error ? error.message : "";
    // Never display raw SDK errors: they may contain authorization data.
    const detail = /^(?:SDK_[A-Z_]+|AUTH_[A-Z_]+(?::\d{1,12})?|OAUTH_[A-Z_]+|IDENTITY_[A-Z_]+|FORBIDDEN|VALIDATION_FAILED)$/.test(message)
      ? message : "UNAVAILABLE";
    throw new ClientLoginError(stage, detail);
  }
}

export function clientLoginErrorMessage(error: unknown): string {
  const labels: Record<string, string> = {
    sdk: "飞书登录组件加载失败", ready: "飞书客户端连接未就绪",
    start: "登录准备请求失败", authorize: "飞书客户端未完成授权", complete: "授权后的登录验证失败",
  };
  if (!(error instanceof ClientLoginError)) return "飞书登录未完成，请重新打开页面后重试。（诊断：unknown）";
  if (error.detail === "SDK_CONTAINER_UNAVAILABLE") {
    return "飞书登录组件未完成初始化，请反馈此诊断信息。（诊断：sdk/SDK_CONTAINER_UNAVAILABLE）";
  }
  return `${labels[error.stage]}。请将此提示反馈给管理员。（诊断：${error.stage}/${error.detail}）`;
}

export function isFeishuClient(userAgent: string): boolean {
  return /\b(?:Lark|Feishu)\//i.test(userAgent);
}

export function openExternalUrl(rawHref?: string): boolean {
  if (!rawHref || typeof window === "undefined") return false;
  if (isFeishuClient(window.navigator?.userAgent ?? "")) {
    try {
      const parsed = new URL(rawHref);
      if ((parsed.protocol === "https:" || parsed.protocol === "http:") && !parsed.username && !parsed.password) {
        const host = parsed.hostname.toLowerCase();
        if (!window.location?.origin || parsed.origin !== window.location.origin) {
          const appLink = host === "applink.feishu.cn" || host === "applink.larksuite.com"
            ? parsed.href
            : `${host === "larksuite.com" || host.endsWith(".larksuite.com") ? "https://applink.larksuite.com" : "https://applink.feishu.cn"}/client/web_url/open?mode=window&url=${encodeURIComponent(parsed.href)}`;
          window.location.assign(appLink);
          return true;
        }
      }
    } catch {
      /* Fall back to standard browser window opening. */
    }
  }
  const opened = window.open(rawHref, "_blank", "noopener,noreferrer");
  if (!opened) {
    window.location.assign(rawHref);
  }
  return true;
}

// A Feishu browser window is not necessarily an H5 application container.
// Match the pinned SDK's desktop gate, including its legacy-client exception.
export function isFeishuAppContainer(userAgent: string): boolean {
  if (!isFeishuClient(userAgent)) return false;
  if (/(Android|Mobile|iPhone|iPad|iPod|iOS)/i.test(userAgent)) return true;
  const version = userAgent.match(/(?:Lark|Feishu)\/(\d+)\.(\d+)/i);
  const legacy = version && (Number(version[1]) < 3 || (Number(version[1]) === 3 && Number(version[2]) < 46));
  return Boolean(legacy || userAgent.includes("WebApp"));
}

function authorizeInCurrentPage(): void {
  // Navigation-bar web tabs are not necessarily H5 application containers.
  // Use the normal server-bound OAuth redirect in THIS tab instead of an
  // AppLink, which would create another application tab or desktop window.
  // The server creates state/cookies and uses the same configured identity
  // provider and callback as browser login. Never forward the incoming query.
  window.location.assign("/auth/feishu?return_to=%2Fapp");
}

async function loadSdk(target: FeishuWindow): Promise<void> {
  if (target.h5sdk && target.tt?.requestAccess) return;
  await new Promise<void>((resolve, reject) => {
    const script = document.createElement("script");
    script.src = SDK_URL;
    script.async = true;
    const nonce = document.querySelector<HTMLScriptElement>("script[nonce]")?.nonce;
    if (nonce) script.nonce = nonce;
    const timer = window.setTimeout(() => { script.remove(); reject(new Error("SDK_TIMEOUT")); }, 15000);
    script.onload = () => { window.clearTimeout(timer); resolve(); };
    script.onerror = () => { window.clearTimeout(timer); script.remove(); reject(new Error("SDK_LOAD_FAILED")); };
    // Preserve the per-page CSP nonce; do not loosen the global script policy.
    document.head.appendChild(script);
  });
  if (!target.h5sdk || !target.tt?.requestAccess) throw new Error("SDK_CONTAINER_UNAVAILABLE");
}

async function clientRequest(body: Record<string, string>) {
  const response = await fetch("/auth/feishu/client", {
    method: "POST", credentials: "same-origin", cache: "no-store",
    headers: { "Content-Type": "application/json", "X-Journey-Client-Login": "1" },
    body: JSON.stringify(body), signal: AbortSignal.timeout(15000),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.error === "string" ? data.error : "LOGIN_FAILED");
  return data;
}

async function performClientLogin(): Promise<void> {
  const target = window as FeishuWindow;
  if (!isFeishuClient(window.navigator.userAgent)) {
    throw new ClientLoginError("sdk", "SDK_NOT_FEISHU_CLIENT");
  }
  if (!(target.h5sdk && target.tt?.requestAccess) && !isFeishuAppContainer(window.navigator.userAgent)) {
    return authorizeInCurrentPage();
  }
  try {
    await atStage("sdk", () => loadSdk(target));
  } catch (error) {
    if (error instanceof ClientLoginError && error.detail === "SDK_CONTAINER_UNAVAILABLE") {
      return authorizeInCurrentPage();
    }
    throw error;
  }
  await atStage("ready", () => new Promise<void>((resolve, reject) => {
    const timer = window.setTimeout(() => reject(new Error("SDK_TIMEOUT")), 15000);
    target.h5sdk!.error(() => { window.clearTimeout(timer); reject(new Error("SDK_UNAVAILABLE")); });
    target.h5sdk!.ready(() => { window.clearTimeout(timer); resolve(); });
  }));
  const { appId, state } = await atStage("start", () => clientRequest({ step: "start" }));
  const authorization = await atStage("authorize", () => new Promise<Authorization>((resolve, reject) => {
    const timer = window.setTimeout(() => reject(new Error("AUTH_TIMEOUT")), 90000);
    target.tt!.requestAccess({
      appID: appId, scopeList: [], state,
      success: (result) => { window.clearTimeout(timer); resolve(result); },
      fail: (error) => {
        window.clearTimeout(timer);
        const code = error?.errno ?? error?.errCode;
        reject(new Error(`AUTH_DENIED${typeof code === "number" && Number.isSafeInteger(code) && code >= 0 ? `:${code}` : ""}`));
      },
    });
  }));
  if (!authorization.code || (authorization.state && authorization.state !== state)) throw new ClientLoginError("authorize", "AUTH_INVALID");
  const result = await atStage("complete", () => clientRequest({ step: "complete", code: authorization.code, state }));
  if (result.entry !== "/app") throw new ClientLoginError("complete", "AUTH_INVALID");
  window.location.assign("/app");
}

// React's development remount and a simultaneous retry must share one OAuth
// attempt; a second start would replace the browser-binding cookie.
export function loginInsideFeishu(): Promise<void> {
  if (!loginInFlight) {
    loginInFlight = performClientLogin().catch(error => {
      loginInFlight = undefined;
      throw error;
    });
  }
  return loginInFlight;
}
