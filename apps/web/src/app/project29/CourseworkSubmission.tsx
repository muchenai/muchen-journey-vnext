"use client";

import { useId } from "react";
import { manualWorkLabels, reviewLabels, type AcademyAssessment, type ChapterSubmission, type ManualWorkStatus } from "@/lib/academy-chapters";

import { handleHomeworkLinkClick, validLink, type HomeworkAnswer } from "@/lib/homework-answer";
import "./homeworkComposer.css";

type Props = {
  number: number;
  assessment: AcademyAssessment;
  anchorId?: string;
  materialTitle?: string;
  submission?: ChapterSubmission;
  manualStatus?: ManualWorkStatus;
  onOpen?: () => void;
  unlocked: boolean;
  village?: boolean;
  onSubmit: (answer: HomeworkAnswer) => Promise<void>;
};

function SubmittedAnswer({submission}: {submission: ChapterSubmission}) {
  return <details>
    <summary>查看已提交的作业{submission.awardedXp > 0 && ` · 已获得 ${submission.awardedXp} 经验`}</summary>
    {submission.text && <p className="academy-study-content">{submission.text}</p>}
    {!!submission.links?.length && <ul>{submission.links.filter(validLink).map((url, i) =>
      <li key={i}><a href={url} target="_blank" rel="noopener noreferrer" onClick={event => handleHomeworkLinkClick(event, url)}>{url}</a></li>)}</ul>}
    {!!submission.files?.length && <ul>{submission.files.map(file =>
      <li key={file.id}><a href={file.url} download={file.name}>{file.name}</a></li>)}</ul>}
  </details>;
}

export function CourseworkSubmission(props: Props) {
  return <AcademyCoursework {...props} />;
}

function statusToneOf(status?: string) {
  if (status === "returned") return "warn";
  if (status === "todo" || status === "submitted" || status === "sync_pending") return "pending";
  return "pass";
}

function AcademyCoursework({number, assessment, submission, manualStatus, anchorId, onOpen}: Props) {
  const promptId = useId();
  const returned = !manualStatus && submission?.status === "returned";
  const links = assessment.links?.filter(validLink) ?? [];
  const hasMaterials = links.length > 0 || !!assessment.files?.length;
  const hasPlatformAnswer = Boolean(submission && !submission.feishuResult && (submission.text || submission.links?.length || submission.files?.length));
  const statusText = manualStatus ? `管理员设置 · ${manualWorkLabels[manualStatus]}` : submission?.feishuResult && submission.status === "returned"
    ? "未合格"
    : reviewLabels[submission?.status ?? "passed"];
  const hasReviewNotes = Boolean(submission && (submission.feedback || submission.xpFeedback || (!returned && hasPlatformAnswer)));
  return <article id={anchorId} tabIndex={-1} className="homework-question" aria-labelledby={assessment.prompt ? promptId : undefined}
    aria-label={assessment.prompt ? undefined : `作业 ${number}`}>
    {(assessment.prompt || submission || manualStatus) && <div className="homework-card-top">
      {assessment.prompt ? <p className="homework-prompt" id={promptId}>{assessment.prompt}</p> : <span />}
      {(submission || manualStatus) && <span role="status" className="homework-status-pill" data-tone={statusToneOf(manualStatus ?? submission?.status)}>{statusText}</span>}
    </div>}
    {hasMaterials && <ul className="homework-materials" data-divided={Boolean(assessment.prompt || submission || manualStatus) || undefined} aria-label="老师布置的作业材料"
      onClickCapture={event => { if ((event.target as Element).closest("a")) onOpen?.(); }}>
      {links.map((url,i) => <li key={i}><a className="homework-material-btn" href={url} target="_blank" rel="noopener noreferrer" onClick={event => handleHomeworkLinkClick(event, url)}><span className="homework-btn-label">{assessment.linkTitles?.[url]?.trim() || url}</span></a></li>)}
      {assessment.files?.map(file => <li key={file.id}><a className="homework-material-btn" href={file.url} download={file.name}><span className="homework-btn-label">{file.name}</span></a></li>)}
    </ul>}
    {hasReviewNotes && submission && <div className="homework-review">
      {submission.feedback && <p className="academy-study-content">{submission.feedback}</p>}
      {submission.xpFeedback && <p className="academy-study-content">{submission.xpFeedback}</p>}
      {!returned && hasPlatformAnswer && <SubmittedAnswer submission={submission} />}
    </div>}
  </article>;
}
