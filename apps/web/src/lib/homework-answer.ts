type UploadedFile = { name: string; data: string };
export type HomeworkAnswer = { text: string; links: string[]; files: (UploadedFile | { id: string })[] };

type AssignmentTarget = { id: string } & (
  { revision: number; chapterId: string; assessmentId: string } |
  { workId: string; workRevision: number }
);

export function recordAssignmentOpen(target: AssignmentTarget) {
  // Leaving for a form must not wait for activity reporting or count as a submission.
  void fetch("/api/learner/academy", {
    method: "POST", credentials: "same-origin", keepalive: true,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ command: "openAssignment", ...target }),
  }).catch(() => undefined);
}

export function readFile(file: File): Promise<UploadedFile> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve({ name: file.name, data: String(reader.result).split(",")[1] });
    reader.onerror = () => reject(new Error(`无法读取「${file.name}」，请重新选择文件。`));
    reader.readAsDataURL(file);
  });
}

export function validLink(value: string) {
  if (value.length > 4000 || !/^https?:\/\//i.test(value) || /[\s\\]/.test(value)) return false;
  for (const char of value) {
    if (char.charCodeAt(0) < 32 || char.charCodeAt(0) === 127) return false;
  }
  try {
    const url = new URL(value);
    return Boolean(url.hostname) && !url.username && !url.password;
  } catch { return false; }
}

function answerLinks(value: string) {
  const links = new Set<string>();
  for (const line of value.split(/\r?\n/)) {
    if (validLink(line.trim())) {
      links.add(line.trim());
      continue;
    }
    for (const match of line.matchAll(/https?:\/\/[^\s<>"`，。；！？、（）【】]+/gi)) {
      const url = match[0].replace(/[.,;!?:]+$/, "").replace(/\)$/, s => match[0].includes("(") ? s : "");
      if (validLink(url)) links.add(url);
    }
  }
  return [...links];
}

export function initialAnswer(text: string, links: string[]) {
  const present = new Set(answerLinks(text));
  return [text,...links.filter(link => !present.has(link))].filter(Boolean).join("\n");
}

export function answerContent(value: string) {
  const links = answerLinks(value).slice(0, 8);
  let text = value.trim();
  if (Array.from(text).length > 8000) {
    // Older submissions could store 8000 characters of prose plus separate URL fields.
    text = text.split(/\r?\n/).filter(line => !links.includes(line.trim())).join("\n").trim();
    if (Array.from(text).length > 8000) throw new Error("作业正文最多可填写 8000 字，较长的内容可以作为附件提交。");
  }
  return { text, links };
}

export function handleHomeworkLinkClick(
  event?: {
    defaultPrevented?: boolean;
    button?: number;
    metaKey?: boolean;
    ctrlKey?: boolean;
    shiftKey?: boolean;
    altKey?: boolean;
    preventDefault?: () => void;
  },
  rawHref?: string,
) {
  if (
    !rawHref ||
    event?.defaultPrevented ||
    (event?.button ?? 0) !== 0 ||
    event?.metaKey ||
    event?.ctrlKey ||
    event?.shiftKey ||
    event?.altKey ||
    typeof window === "undefined"
  ) {
    return;
  }
  if (!/\b(?:Lark|Feishu)\//i.test(window.navigator?.userAgent ?? "")) return;
  try {
    const parsed = new URL(rawHref);
    if ((parsed.protocol !== "https:" && parsed.protocol !== "http:") || parsed.username || parsed.password) return;
    const host = parsed.hostname.toLowerCase();
    if (window.location?.origin && parsed.origin === window.location.origin) return;
    const appLink = host === "applink.feishu.cn" || host === "applink.larksuite.com"
      ? parsed.href
      : `${host === "larksuite.com" || host.endsWith(".larksuite.com") ? "https://applink.larksuite.com" : "https://applink.feishu.cn"}/client/web_url/open?mode=window&url=${encodeURIComponent(parsed.href)}`;
    event?.preventDefault?.();
    window.location.assign(appLink);
  } catch {
    /* Fall back to standard anchor navigation. */
  }
}
