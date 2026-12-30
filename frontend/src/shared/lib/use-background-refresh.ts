import { useEffect, useRef } from "react";

import { pollWhileVisible } from "@shared/lib/poll-while-visible";

const REFRESH_INTERVAL_MS = 60_000;

/** Keeps a page's data current: calls `refresh` every minute and on return to the tab. */
export function useBackgroundRefresh(refresh: () => void): void {
  const refreshRef = useRef(refresh);
  refreshRef.current = refresh;

  useEffect(() => pollWhileVisible(() => refreshRef.current(), REFRESH_INTERVAL_MS), []);
}
