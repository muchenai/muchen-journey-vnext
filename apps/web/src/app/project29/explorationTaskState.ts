import type { ExplorationGraduation } from "@/lib/exploration-treasures";
import type { VillageTask } from "./useVillageTasks";

export function explorationTaskProgress(tasks: Pick<VillageTask, "status">[], graduation?: ExplorationGraduation) {
  if (graduation?.completedTasks != null && graduation.totalTasks != null) {
    return { completed: graduation.completedTasks, total: graduation.totalTasks };
  }
  return { completed: tasks.filter(task => task.status === "completed").length, total: tasks.length };
}

export const explorationStatusLabels: Record<string, string> = {
  available: "进行中",
  active: "进行中",
  locked: "待解锁",
  pending: "待审核",
  returned: "待修改",
  revision: "待修改",
  completed: "已完成",
  unavailable: "暂不可用",
};

export function canOpenExplorationTask(task: { status: string }) {
  return task.status !== "locked" && task.status !== "unavailable";
}

export function hasExplorationReferenceFiles(task: Pick<VillageTask, "completionMode" | "taskFiles">) {
  return task.completionMode === "learning" && !!task.taskFiles?.length;
}

export function needsExplorationClaim(task: Pick<VillageTask, "status" | "claimed" | "assignmentId">) {
  return ["active", "available"].includes(task.status)
    && (task.status === "available" || task.claimed === false || task.assignmentId === null);
}
