export type AcademySection = { id: string; title: string; chapterLevel?: boolean; materialIds: string[] };
export type AcademyAssessment = { id: string; type?: "assignment" | "reflection"; prompt: string; xp: number; feishuQuizSet?: string; materialId?: string; links?: string[]; linkTitles?: Record<string, string>; linkKinds?: Record<string, string>; files?: { id: string; name: string; size: number; url: string }[] };
export type AcademyChapter = {
  id: string;
  title: string;
  sections: AcademySection[];
  assessments?: AcademyAssessment[];
  exam?: string;
  homework?: string;
  homeworkXp?: number;
};
export type ChapterSubmission = {
  text: string; time: string; awardedXp: number; links?: string[];
  revision?: number; status?: ReviewStatus; feedback?: string; xpFeedback?: string;
  feishuResult?: { result: string; score?: number; correctCount?: number };
  files?: { id: string; name: string; size: number; url: string }[];
};
export const reviewLabels = { sync_pending: "等待飞书结果", submitted: "待作业审核", returned: "待修改", awaiting_xp: "作业已通过", passed: "已完成" } as const;
export type ReviewStatus = keyof typeof reviewLabels;
export function completionStageLabel(status?: "pending" | "approved" | "assignments" | null) {
  if (status === "pending") return "待课程完成审核";
  if (status === "assignments") return "待完成课后作业";
  return "";
}

export const DEFAULT_SERIES_XP = 20;
export const EXAM_XP = 10;
export function defaultChapter(materials: { id: string }[]): AcademyChapter {
  return { id: "chapter-1", title: "课程学习", sections: [{ id: "section-1", title: "学习材料", materialIds: materials.map(m => m.id) }], exam: "", homework: "", homeworkXp: 0 };
}
export type ChapterWork = { assessments?: Record<string, ChapterSubmission>; exam?: ChapterSubmission; homework?: ChapterSubmission };
type ChapterStatus = ChapterWork & { reflection?: { text: string } | null };

export function chapterAssessments(chapter: AcademyChapter): AcademyAssessment[] {
  if (chapter.assessments) return chapter.assessments;
  const assessments: AcademyAssessment[] = [];
  if (chapter.exam) assessments.push({ id: "exam", prompt: chapter.exam, xp: EXAM_XP });
  if (chapter.homework) assessments.push({ id: "homework", prompt: chapter.homework, xp: chapter.homeworkXp ?? 0 });
  return assessments;
}

export function submittedWork(row: ChapterWork | undefined, id: string) {
  return row?.assessments?.[id] ?? ((id === "exam" || id === "homework") ? row?.[id] : undefined);
}

export function assessmentPassed(submission?: ChapterSubmission) {
  return !!submission && (!submission.status || submission.status === "passed" || submission.status === "awaiting_xp");
}

export function chapterCompleted(chapter: AcademyChapter, row: ChapterStatus | undefined, learned: Set<string>, village = false) {
  void village;
  return chapter.sections.every(section => section.materialIds.every(id => learned.has(id)))
    && chapterAssessments(chapter).every(item => assessmentPassed(submittedWork(row, item.id)));
}

export function academyOverallPercent(materialCount: number, materialPercent: number, chapters: AcademyChapter[], states: Record<string, ChapterStatus>, village = false) {
  void village;
  let total = materialCount;
  let earned = materialCount * materialPercent / 100;
  for (const chapter of chapters) {
    const row = states[chapter.id];
    const assessments = chapterAssessments(chapter);
    total += assessments.length;
    earned += assessments.filter(item => assessmentPassed(submittedWork(row, item.id))).length;
  }
  return total ? Math.floor(100 * earned / total + 1e-9) : 0;
}
