"use client";

import { useId, useRef, useState, type FormEvent } from "react";
import { reviewLabels, type AcademyAssessment, type ChapterSubmission } from "@/lib/academy-chapters";

import { validLink, readFile, type HomeworkAnswer } from "@/lib/homework-answer";
import { HomeworkComposer } from "./HomeworkComposer";

type SavedFile = NonNullable<ChapterSubmission["files"]>[number];
const maxBytes = 4 * 1024 * 1024;

type Props = {
  number: number;
  assessment: AcademyAssessment;
  anchorId?: string;
  materialTitle?: string;
  submission?: ChapterSubmission;
  unlocked: boolean;
  village?: boolean;
  onSubmit: (answer: HomeworkAnswer) => Promise<void>;
};

function SubmittedAnswer({submission}: {submission: ChapterSubmission}) {
  return <details>
    <summary>查看已提交的作业{submission.awardedXp > 0 && ` · 已获得 ${submission.awardedXp} 经验`}</summary>
    {submission.text && <p className="academy-study-content">{submission.text}</p>}
    {!!submission.links?.length && <ul>{submission.links.filter(validLink).map((url, i) =>
      <li key={i}><a href={url} target="_blank" rel="noopener noreferrer">{url}</a></li>)}</ul>}
    {!!submission.files?.length && <ul>{submission.files.map(file =>
      <li key={file.id}><a href={file.url} download={file.name}>{file.name}</a></li>)}</ul>}
  </details>;
}

export function CourseworkSubmission(props: Props) {
  return props.village ? <VillageCoursework {...props} /> : <AcademyCoursework {...props} />;
}

function AcademyCoursework({number, assessment, submission, unlocked, onSubmit, anchorId}: Props) {
  const promptId = useId();
  const returned = submission?.status === "returned";
  const links = assessment.links?.filter(validLink) ?? [];
  return <article id={anchorId} tabIndex={-1} className="homework-question" aria-labelledby={assessment.prompt ? promptId : undefined}
    aria-label={assessment.prompt ? undefined : `作业 ${number}`}>
    {assessment.prompt && <p className="homework-prompt" id={promptId}>{assessment.prompt}</p>}
    {(links.length > 0 || !!assessment.files?.length) && <ul className="homework-materials" aria-label="老师布置的作业材料">
      {links.map((url,i) => <li key={i}><a href={url} target="_blank" rel="noopener noreferrer">{url}</a></li>)}
      {assessment.files?.map(file => <li key={file.id}><a href={file.url} download={file.name}>{file.name}</a></li>)}
    </ul>}
    {submission && <div className="homework-review">
      <p role="status">{reviewLabels[submission.status ?? "passed"]}</p>
      {submission.feedback && <p className="academy-study-content">{submission.feedback}</p>}
      {submission.xpFeedback && <p className="academy-study-content">{submission.xpFeedback}</p>}
      {!returned && <SubmittedAnswer submission={submission} />}
    </div>}
    {assessment.feishuQuizSet ? <p className="homework-review">关联套题：{assessment.feishuQuizSet}。完成飞书表单后，结果会自动同步至「作业反馈」，无需在此重复提交。</p> : (!submission || returned) && <>
      {!unlocked && <p className="homework-review">学完本章材料后可提交作业。</p>}
      <HomeworkComposer initialText={submission?.text} initialLinks={submission?.links}
        initialFiles={submission?.files} disabled={!unlocked} onSubmit={onSubmit} />
    </>}
  </article>;
}

function VillageCoursework({ number, assessment, materialTitle, submission, unlocked, onSubmit }: Props) {
  const returned = submission?.status === "returned";
  const editable = !submission || returned;
  const [answer, setAnswer] = useState(returned ? submission.text : "");
  const [linkText, setLinkText] = useState(returned ? submission.links?.join("\n") || "" : "");
  const [files, setFiles] = useState<(File | SavedFile)[]>(returned ? submission.files || [] : []);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const sending = useRef(false);
  const hasAnswer = Boolean(answer.trim() || linkText.trim() || files.length);

  function addFiles(selected: File[]) {
    const next = [...files, ...selected];
    if (next.length > 8 || next.reduce((total, file) => total + file.size, 0) > maxBytes) {
      setError("每份作业最多附 8 个文件，总大小上限 4 MiB。可改为提交文档或网盘链接。");
      return;
    }
    setFiles(next);
    setError("");
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (sending.current || !editable || !unlocked || !hasAnswer) return;
    const links = linkText.split(/\r?\n/).map(value => value.trim()).filter(Boolean);
    if (links.length > 8 || links.some(value => !validLink(value))) {
      setError("请每行填写一个完整的 http 或 https 链接，最多 8 个。");
      return;
    }
    sending.current = true;
    setSaving(true);
    setError("");
    try { await onSubmit({ text: answer.trim(), links, files: await Promise.all(files.map(f=>f instanceof File ? readFile(f) : {id:f.id})) }); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "作业提交失败，请重试。"); }
    finally { sending.current = false; setSaving(false); }
  }

  return <div className="academy-study-result">
    <h3>{assessment.type==="reflection" ? "心得" : "作业"} {number} <small>· {assessment.xp} 经验</small></h3>
    {materialTitle && <p>对应学习材料 · {materialTitle}</p>}
    {assessment.prompt && <p className="academy-study-content">{assessment.prompt}</p>}
    {(!!assessment.links?.length || !!assessment.files?.length) && <section aria-label="老师布置的作业材料">
      <h4>作业材料</h4><ul>
        {assessment.links?.filter(validLink).map((url,i) => <li key={i}>云文档 · <a href={url} target="_blank" rel="noopener noreferrer">{url}</a></li>)}
        {assessment.files?.map(file => <li key={file.id}>附件 · <a href={file.url} download={file.name}>{file.name}</a></li>)}
      </ul>
    </section>}
    {submission?.feedback && <p className="academy-study-content"><strong>作业审核意见　</strong>{submission.feedback}</p>}
    {submission?.xpFeedback && <p className="academy-study-content"><strong>经验审核意见　</strong>{submission.xpFeedback}</p>}
    {submission && <SubmittedAnswer submission={submission} />}
    {editable && <form onSubmit={submit}>
      <fieldset disabled={!unlocked || saving} className="coursework-fields">
        <legend>{unlocked ? "提交文字、链接或附件，可组合使用" : "学完本章材料后可提交作业"}</legend>
        <label className="module-field">文字答案<textarea value={answer} onChange={e => setAnswer(e.target.value)} maxLength={8000} rows={3} /></label>
        <label className="module-field">文档或作品链接<textarea value={linkText} onChange={e => setLinkText(e.target.value)} rows={2}
          placeholder="每行一个 http 或 https 链接" /></label>
        <label className="module-field">上传附件<input type="file" multiple onChange={e => {
          addFiles(Array.from(e.target.files ?? []));
          e.target.value = "";
        }} /><small>支持任意文件格式，最多 8 个，共 4 MiB。</small></label>
        {!!files.length && <ul>{files.map((file, i) => <li key={i}>{file.name}{" "}
          <button type="button" onClick={() => setFiles(previous => previous.filter((_, index) => index !== i))}
            aria-label={`移除 ${file.name}`}>移除</button></li>)}</ul>}
        <button className="module-secondary" type="submit" disabled={!hasAnswer}>{saving ? "正在提交…" : returned ? "重新提交作业" : `提交作业 ${number}`}</button>
      </fieldset>
    </form>}
    {error && <p role="alert" className="academy-error">{error}</p>}
  </div>;
}
