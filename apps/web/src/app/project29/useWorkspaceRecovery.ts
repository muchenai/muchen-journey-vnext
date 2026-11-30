"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { saveSubmissionDraft } from "../actions";
import type { ProjectExperienceData } from "../project-ui/types";
import { readWorkspace, workspaceKey } from "./workspace-recovery";

export function useWorkspaceRecovery(experience: ProjectExperienceData | null, enabled: boolean) {
  const canSubmit = Boolean(experience?.allowedCommands.some(command => command.startsWith("submit")));
  const initialBody = canSubmit ? experience?.draftBody || experience?.latestSubmissionBody || "" : experience?.latestSubmissionBody || "";
  const key = experience ? workspaceKey(experience.assignmentId, experience.taskVersion, experience.revision) : "";
  const [record, setRecord] = useState(initialBody);
  const [readyKey, setReadyKey] = useState("");
  const savedBody = useRef(experience?.draftBody ?? "");
  const [saveError, setSaveError] = useState("");
  const persist = useCallback((body: string) => {
    if (!key || !canSubmit) return;
    try { localStorage.setItem(key, JSON.stringify({ body })); }
    catch { setSaveError("浏览器暂时无法保存草稿，正在尝试保存到服务器。"); }
  }, [key, canSubmit]);
  const updateRecord = useCallback((body: string) => {
    setRecord(body);
    persist(body); // Synchronous: a quick Back/refresh must not lose new input.
  }, [persist]);

  useEffect(() => {
    let cached = null;
    try { cached = key && canSubmit ? readWorkspace(localStorage, key) : null; } catch { /* Server draft remains available. */ }
    const body = cached ? cached.body : initialBody;
    // Hydrate browser-only persisted input after SSR; this is external storage,
    // not state derived from the current render's props.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setRecord(body);
    savedBody.current = experience?.draftBody ?? "";
    setReadyKey(key);
    // Only reset on entering a different task/edit revision, not on draft revalidation.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, canSubmit]);

  useEffect(() => {
    if (!experience || !enabled || readyKey !== key || !canSubmit || record === savedBody.current) return;
    let cancelled = false;
    const timer = window.setTimeout(async () => {
      const data = new FormData();
      data.set("assignment_id", experience.assignmentId);
      data.set("revision", String(experience.revision));
      data.set("draft_idempotency_key", crypto.randomUUID());
      data.set("body", record);
      data.set("evidence_url", "");
      try {
        const result = await saveSubmissionDraft({}, data);
        if (cancelled) return;
        if (result.error) setSaveError(`草稿已保留在本机，服务器保存失败：${result.error}`);
        else { savedBody.current = record; setSaveError(""); }
      } catch { if (!cancelled) setSaveError("草稿已保留在本机，服务器保存暂未成功。"); }
    }, 1200);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [record, key, readyKey, canSubmit, enabled, experience]);

  return { record, updateRecord, workspaceMessage: saveError };
}
