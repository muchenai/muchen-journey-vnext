export type WorkspaceDraft = { body: string };
export function workspaceKey(assignmentId: string, taskVersion: number, revision: number) {
  // Assignment UUID isolates accounts; revision isolates submitted/cancelled edits.
  return `journey:workspace:v1:${assignmentId}:${taskVersion}:${revision}`;
}
export function readWorkspace(storage: Pick<Storage, "getItem">, key: string): WorkspaceDraft | null {
  const raw = storage.getItem(key);
  if (raw === null) return null;
  try {
    const value = JSON.parse(raw);
    return typeof value?.body === "string" && value.body.length <= 100_000
      ? { body: value.body }
      : null;
  } catch { return null; }
}
