type UploadedFile = { name: string; data: string };
export type HomeworkAnswer = { text: string; links: string[]; files: (UploadedFile | { id: string })[] };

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
