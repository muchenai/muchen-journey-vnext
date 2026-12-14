import { useEffect, useState } from "react";
import type { GraduationWindow } from "@/lib/exploration-treasures";

// The server decides eligibility. A timer may hide an old code, but can never grant access.
export function useGraduationWindow(clock: GraduationWindow | undefined, refresh: () => void) {
  const [expired, setExpired] = useState<string>();
  const { serverNow, nextTimeChangeAt, timeOpen } = clock ?? {};
  useEffect(() => {
    if (!serverNow || !nextTimeChangeAt) return;
    const delay = Date.parse(nextTimeChangeAt) - Date.parse(serverNow);
    if (!Number.isFinite(delay) || delay <= 0) return;
    const timer = window.setTimeout(() => {
      if (timeOpen) setExpired(nextTimeChangeAt);
      refresh();
    }, delay);
    return () => window.clearTimeout(timer);
  }, [serverNow, nextTimeChangeAt, timeOpen, refresh]);
  return timeOpen === true && (!nextTimeChangeAt || expired !== nextTimeChangeAt);
}
