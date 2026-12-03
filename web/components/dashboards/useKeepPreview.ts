"use client";

/**
 * The person's picture of an app, taken as they see it once every piece has been read (2026-12-03, the user: "I want a
 * preview of the actual dashboards here inside each dashboard tile.."): once per version in a session, a moment after
 * the last piece settles, and only while nothing is chosen or filtered — the picture is the app as it opens.
 */
import { useEffect, type RefObject } from "react";

import { keepDashboardPreview } from "@/lib/api";
import { snapshot } from "@/lib/dashboards/snapshot";

const taken = new Set<string>();
/** How long the page is left to settle after its last piece is read: a chart's own drawing finishes after its rows. */
const SETTLE_MS = 2500;

export function useKeepPreview(el: RefObject<HTMLElement | null>, connectionId: string, appId: string, version: number | null,
  ready: boolean): void {
  useEffect(() => {
    if (!ready || !connectionId || !appId) return;
    const key = `${connectionId}:${appId}:${version ?? ""}`;
    if (taken.has(key)) return;
    const timer = window.setTimeout(() => {
      const at = el.current;
      if (!at || taken.has(key)) return;
      taken.add(key);
      void snapshot(at).then(picture => (picture ? keepDashboardPreview(connectionId, appId, picture) : undefined))
        .catch(() => { taken.delete(key); });
    }, SETTLE_MS);
    return () => window.clearTimeout(timer);
  }, [el, connectionId, appId, version, ready]);
}
