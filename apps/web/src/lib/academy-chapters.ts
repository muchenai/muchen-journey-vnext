export type AcademySection = { id: string; title: string; chapterLevel?: boolean; materialIds: string[] };
export type AcademyAssessment = { id: string; type?: "assignment" | "reflection"; prompt: string; xp: number; feishuQuizSet?: string; materialId?: string; links?: string[]; linkTitles?: Record<string, string>; linkKinds?: Record<string, string>; files?: { id: string; name: string; size: number; url: string }[] };
export type AcademyChapter = {
  id: string;
  title: string;
  sections: AcademySection[];
  assessments?: AcademyAssessment[];
  requiredSeconds?: number;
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
export type ManualWorkStatus = "todo" | "passed" | "returned";
export const manualWorkLabels = { todo: "待完成", passed: "已及格", returned: "未及格" } as const;
export function academyCourseCompleted(course: { completed: boolean; completionStatus?: string | null }, village = false) {
  return course.completed || (!village && course.completionStatus === "approved");
}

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
export type ChapterWork = {
  durationSatisfied?: boolean; assessments?: Record<string, ChapterSubmission>;
  assessmentOverrides?: Record<string, ManualWorkStatus>; exam?: ChapterSubmission; homework?: ChapterSubmission;
};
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

export function assessmentPassed(submission?: ChapterSubmission, manual?: ManualWorkStatus) {
  if (manual) return manual === "passed";
  return !!submission && (!submission.status || submission.status === "passed" || submission.status === "awaiting_xp");
}

// A decision can count towards progress without creating a submission or changing its grade.
export function chapterTaskPassed(row: ChapterWork | undefined, id: string) {
  return assessmentPassed(submittedWork(row, id), row?.assessmentOverrides?.[id]);
}

export function chapterTaskNeedsSubmission(row: ChapterWork | undefined, id: string) {
  const choice = row?.assessmentOverrides?.[id];
  if (choice) return choice !== "passed";
  const submission = submittedWork(row, id);
  return !submission || submission.status === "returned";
}

export function chapterStudiedSeconds(
  chapter: AcademyChapter,
  watches: Readonly<Record<string, { watchedSeconds?: number; studySeconds?: number }>>,
  linkSecondsById?: Readonly<Record<string, number>>,
): number {
  let total = 0;
  for (const section of chapter.sections) {
    for (const id of section.materialIds) {
      if (watches[id]) total += Math.max(0, Math.floor(watches[id].studySeconds ?? watches[id].watchedSeconds ?? 0));
      else total += Math.max(0, Math.floor(linkSecondsById?.[id] ?? 0));
    }
  }
  return total;
}

export function chapterDurationMet(
  chapter: AcademyChapter,
  watches: Readonly<Record<string, { watchedSeconds?: number; studySeconds?: number }>>,
  linkSecondsById?: Readonly<Record<string, number>>,
  row?: ChapterStatus,
  courseCompleted = false,
  learned?: ReadonlySet<string>,
): boolean {
  if (courseCompleted || row?.durationSatisfied) return true;
  const required = Math.max(0, Math.floor(chapter.requiredSeconds ?? 0));
  if (required <= 0) return true;
  const tasks = chapterAssessments(chapter);
  if (
    tasks.length > 0
    && learned
    && chapter.sections.every(section => section.materialIds.every(id => learned.has(id)))
    && tasks.every(item => chapterTaskPassed(row, item.id))
  ) {
    return true;
  }
  return chapterStudiedSeconds(chapter, watches, linkSecondsById) >= required;
}

export function chapterCompleted(chapter: AcademyChapter, row: ChapterStatus | undefined, learned: Set<string>, village = false, durationMet = true) {
  void village;
  return durationMet
    && chapter.sections.every(section => section.materialIds.every(id => learned.has(id)))
    && chapterAssessments(chapter).every(item => chapterTaskPassed(row, item.id));
}

export function academyOverallPercent(materialCount: number, materialPercent: number, chapters: AcademyChapter[], states: Record<string, ChapterStatus>, village = false) {
  void village;
  let total = materialCount;
  let earned = materialCount * materialPercent / 100;
  for (const chapter of chapters) {
    const row = states[chapter.id];
    const assessments = chapterAssessments(chapter);
    total += assessments.length;
    earned += assessments.filter(item => chapterTaskPassed(row, item.id)).length;
  }
  return total ? Math.floor(100 * earned / total + 1e-9) : 0;
}
