type NotificationRecord = {
  id: string;
  taskTitle: string;
  reviewedAt: string;
  readAt: string | null;
};

type ReviewNotification = NotificationRecord & {
  assignmentId: string;
  decision: "PASS" | "REVISION_REQUIRED";
  source?: "AI" | "HUMAN";
};

type AcademyNotification = NotificationRecord & {
  source: "ACADEMY";
  eventType: "SUBMITTED" | "APPROVED" | "RETURNED" | "XP_APPROVED";
  courseId: string;
  courseTitle: string;
  feedback?: string;
  awardedXp?: number;
} & ({ workId: string; chapterId?: string } | { chapterId: string; assessmentId: string; learningRevision: number });

export type ExperienceNotification = NotificationRecord & {
  source: "EXPERIENCE";
  eventType: "XP_CREDITED";
  kind?: "COURSE_XP";
  scope?: "academy" | "village";
  courseId?: string;
  courseTitle?: string;
  awardKey?: string;
  batch: string;
  awardedXp: number;
  points?: number;
  issuerName?: string;
};

export type LearnerNotification = AcademyNotification | ExperienceNotification | ReviewNotification;

export function learnerNotificationHref(item: LearnerNotification) {
  if (item.source === "EXPERIENCE") {
    return "/app?" + new URLSearchParams({ view: "village", section: "profile", growth: "1" });
  }
  if (item.source !== "ACADEMY") return `/app/tasks/${encodeURIComponent(item.assignmentId)}?view=review`;
  const params = new URLSearchParams({view:"academy", course:item.courseId});
  if ("workId" in item) {
    params.set("studyTab","academy-course-assignments");
    params.set("studyWork",item.workId);
  } else {
    params.set("studyTab","academy-chapter-assignments");
    params.set("studyChapter",item.chapterId);
    params.set("studyAssessment",item.assessmentId);
    params.set("studyRevision",String(item.learningRevision));
  }
  return "/app?" + params;
}

export function notificationStatus(item: LearnerNotification) {
  if (item.source === "EXPERIENCE") {
    return `经验已到账 · +${(item.awardedXp ?? 0).toLocaleString("zh-CN")} 经验`;
  }
  if (item.source !== "ACADEMY") return item.decision === "PASS" ? (item.source === "AI" ? "AI 评测已通过" : "审核已通过") : "已退回，请修改";
  switch (item.eventType) {
    case "SUBMITTED": return "作业提交成功 · 待审核";
    case "APPROVED": return "作业审核通过";
    case "RETURNED": return "审核未通过 · 需修改";
    case "XP_APPROVED": return `经验审核通过 · 已发放 ${item.awardedXp ?? 0} 经验`;
  }
}

export const homeworkNotificationEvent = "journey-homework-submitted";
export const xpArrivalNotificationEvent = "journey-xp-credited";

export type LearnerNotificationPage = {
  items: LearnerNotification[];
  unreadCount: number;
  nextCursor: string | null;
};
