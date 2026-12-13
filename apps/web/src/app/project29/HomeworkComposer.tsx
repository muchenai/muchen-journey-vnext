"use client";

import { useRef, useState, type FormEvent } from "react";
import { answerContent, initialAnswer, readFile, type HomeworkAnswer } from "@/lib/homework-answer";
import { homeworkNotificationEvent } from "@/lib/learner-notifications";
import "./homeworkComposer.css";

type SavedFile = { id: string; name: string; size?: number };
type Props = {
  initialText?: string;
  initialLinks?: string[];
  initialFiles?: SavedFile[];
  disabled?: boolean;
  submitDisabled?: boolean;
  onSubmit: (answer: HomeworkAnswer) => Promise<void>;
};

export function HomeworkComposer({ initialText = "", initialLinks = [], initialFiles = [], disabled = false, submitDisabled = false, onSubmit }: Props) {
  const [value, setValue] = useState(() => initialAnswer(initialText, initialLinks));
  const [files, setFiles] = useState<(File | SavedFile)[]>(initialFiles);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);
  const picker = useRef<HTMLInputElement>(null);

  function attach(selected: File[]) {
    if (!selected.length) return;
    const next = [...files, ...selected];
    if (next.length > 8 || next.reduce((total, file) => total + (file.size ?? 0), 0) > 4 * 1024 * 1024) {
      setError("每份作业最多可添加 8 个附件，合计不超过 4 MB。");
      return;
    }
    setFiles(next);
    setError("");
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (pending.current || disabled || submitDisabled || (!value.trim() && !files.length)) return;
    pending.current = true;
    setBusy(true);
    setError("");
    try {
      const content = answerContent(value);
      const attachments = await Promise.all(files.map(file => "id" in file ? { id: file.id } : readFile(file)));
      await onSubmit({ ...content, files: attachments });
      window.dispatchEvent(new Event(homeworkNotificationEvent));
    } catch (cause) {
      const reason = cause instanceof Error ? cause.message : "";
      setError(`提交未确认，已保留填写内容，可重试。${reason}`);
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  return <form className="homework-composer" onSubmit={submit}>
    <fieldset className="homework-answer-box" disabled={disabled || busy} aria-label="作业回复">
      <textarea aria-label="作业答案" placeholder="输入作业内容或粘贴链接…" rows={4}
        value={value} onChange={event => { setValue(event.target.value); setError(""); }} />
      {files.length > 0 && <ul className="homework-answer-files" aria-label="已添加的附件">
        {files.map((file, index) => <li key={index}><span>{file.name}</span>
          <button type="button" aria-label={`移除 ${file.name}`} onClick={() => {
            setFiles(current => current.filter((_, i) => i !== index)); setError("");
          }}>×</button></li>)}
      </ul>}
      {error && <p className="academy-error" role="alert">{error}</p>}
      <div className="homework-answer-actions">
        <input hidden aria-label="选择作业附件" ref={picker} type="file" multiple onChange={event => {
          attach(Array.from(event.target.files ?? [])); event.target.value = "";
        }} />
        <button className="homework-attach" type="button" onClick={() => picker.current?.click()}>添加附件</button>
        <button className="homework-submit" type="submit" disabled={busy || submitDisabled || (!value.trim() && !files.length)}>
          {busy ? "正在提交…" : "提交作业"}
        </button>
      </div>
    </fieldset>
  </form>;
}
