"use client";

/**
 * The counts behind the rail's badges, from reads that change nothing:
 *
 *   runningRuns     deep runs and conversations answering now (GET /investigations, status "running") — the Agent
 *                   runs row's own count
 *   runningNow      what is running now: the kernel's jobs on this workspace's connections (GET /jobs?state=active&
 *                   workspace_id=…) — Now's "Running now" and the status strip, one rule (audit R11)
 *   needsYou        the one "Needs you" list's count (GET /needs-you/count): every row this person has not opened of
 *                   what waits on them — to decide, alerts, what the platform's pages hold to look after, and the review
 *                   of the Areas they answer for. Amber: each one waits on a human. The Inbox row carries it.
 *
 * ONE amber count since the audit's R9 (2026-12-09; the owner: "one Needs you list with one count"). The rail carried
 * three of its own until then — open monitor alerts on Monitors, decisions/inquiries/sends due on Now, the Inbox's — each
 * a different number for "what needs me". The alerts and Now's queues are rows of the one list now, so its count holds
 * them; the five reads that made the other two are gone.
 *
 * Agent Ops' needs-human count is deliberately absent. Its route (GET …/needs-human) runs the
 * expiry and parked-run sweeps on every call, so polling it from the shell would run those sweeps
 * from every screen; it stays on the Agent Ops workspace, which already polls it while open.
 *
 * Refresh rides the shared kernel event stream (monitor.alert, investigation.*), throttled, with
 * a slow fallback interval — acknowledging an alert emits no event, so the interval catches it.
 *
 * One reading for every tab, and none from a hidden one (R8, 2026-12-08): the tabs take turns (`lib/acrossTabs.ts`): the
 * first that needs the counts reads them, and the others take its reading when it is recent enough — under a minute old
 * for the minute's tick, made after the event for an event. A hidden tab notes that its counts are due and reads them
 * when it is shown again (`whenShown`).
 */
import { useEffect, useRef, useState } from "react";

import { getApiBase } from "@/lib/config";
import { subscribeKernelEvents } from "@/lib/events";
import { WAITING_CHANGED_EVENT } from "@/lib/record";
import { NEEDS_COUNT_EVENT, readNeedsYouCount } from "@/lib/needsYou";
import { whenIdle } from "@/lib/whenIdle";
import { whenShown } from "@/lib/whenShown";
import { onAcrossTabs, readAcrossTabs } from "@/lib/acrossTabs";

export interface NavCounts {
  runningRuns: number;
  runningNow: number;
  needsYou: number;
}

const NONE: NavCounts = { runningRuns: 0, runningNow: 0, needsYou: 0 };

/** What is running now on this workspace's connections: the kernel's active jobs, the one rule Now reads too. */
export async function readRunningNow(workspaceId?: string): Promise<number> {
  const ws = workspaceId || undefined;
  const r = await fetch(`${getApiBase()}/jobs?state=active${ws ? `&workspace_id=${encodeURIComponent(ws)}` : ""}`);
  if (!r.ok) throw new Error(String(r.status));
  const rows: unknown = await r.json();
  return Array.isArray(rows) ? rows.length : 0;
}

/** The two reads behind the shared counts, side by side; a count whose read failed is left out (it keeps what it
 *  showed). What is running now is read on its own (`readRunningNow`): it changes in seconds, so each tab reads it. */
export async function readNavCounts(workspaceId?: string): Promise<Partial<NavCounts>> {
  const ws = workspaceId || undefined;
  const [runs, needs] = await Promise.allSettled([
    fetch(`${getApiBase()}/investigations${ws ? `?workspace_id=${encodeURIComponent(ws)}` : ""}`)
      .then(r => (r.ok ? r.json() : []))
      .then((rows: unknown) => Array.isArray(rows)
        ? rows.filter(r => (r as { status?: string }).status === "running").length : 0),
    readNeedsYouCount(ws).then(n => n.badge),
  ]);
  const got: Partial<NavCounts> = {};
  if (runs.status === "fulfilled") got.runningRuns = runs.value;
  if (needs.status === "fulfilled") got.needsYou = needs.value;
  return got;
}

/** `ready` is false while the shell is still finding the person's workspace: read before it, every count was read twice on
 *  a cold load, once for no workspace and again for theirs (2026-11-23). */
export function useNavCounts(workspaceId?: string, ready = true): NavCounts {
  const [counts, setCounts] = useState<NavCounts>(NONE);
  const pending = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    if (!ready) return;
    let alive = true;
    const name = `navCounts:${getApiBase()}:${workspaceId || ""}`;
    const show = (got: Partial<NavCounts>) => { if (alive) setCounts(c => ({ ...c, ...got })); };
    // `newerThan`: how recent another tab's reading must be to stand for this one (`lib/acrossTabs.ts`).
    const loadNewerThan = (newerThan: number) => {
      readAcrossTabs(name, () => readNavCounts(workspaceId), newerThan).then(show).catch(() => {});
    };
    // A minute's tick, or a first look: a reading less than a minute old, from any tab, will do.
    const load = () => loadNewerThan(Date.now() - 55_000);
    // Something happened (an event, this person's own act): only a reading made after it.
    const loadAfterNow = () => loadNewerThan(Date.now());
    const offOthers = onAcrossTabs<Partial<NavCounts>>(name, show);
    // the frame's counts wait for the page's own first reads (`lib/whenIdle.ts`)
    const cancelFirst = whenIdle(load);
    // A hidden tab reads nothing; it reads once when it is shown again, if anything fell due meanwhile.
    const shown = whenShown(load);
    const afterEvent = whenShown(loadAfterNow);
    window.addEventListener(WAITING_CHANGED_EVENT, loadAfterNow);
    // The one list read whole in this tab (Home, Now, the Inbox) is the newest reading of the count: the badge takes it,
    // so the list's head and the badge always say the same number (R9).
    const fromList = (e: Event) => {
      const d = (e as CustomEvent<{ badge: number; workspaceId: string }>).detail;
      if (d && (d.workspaceId || "") === (workspaceId || "")) show({ needsYou: d.badge });
    };
    window.addEventListener(NEEDS_COUNT_EVENT, fromList);
    const throttled = () => {
      if (pending.current) return;
      pending.current = setTimeout(() => { pending.current = null; afterEvent.due(); }, 5_000);
    };
    const unsub = subscribeKernelEvents(throttled, { kinds: ["monitor.alert", "investigation.", "inquiry.", "outcome."] });
    // A job starting or ending re-reads only what is running — one small read, never the whole Needs-you count — so the
    // strip follows a person's own answer as Now does, not a minute behind it (audit R11). Read once on a first look
    // too: another tab's reading of the counts may be up to a minute old, and a job ends in seconds.
    let jobsPending: ReturnType<typeof setTimeout> | null = null;
    const jobsNow = whenShown(() => { readRunningNow(workspaceId).then(n => show({ runningNow: n })).catch(() => {}); });
    const cancelJobsFirst = whenIdle(() => jobsNow.due());
    const offJobs = subscribeKernelEvents(() => {
      if (jobsPending) return;
      jobsPending = setTimeout(() => { jobsPending = null; jobsNow.due(); }, 1_500);
    }, { kinds: ["job.state"] });
    const iv = setInterval(() => { shown.due(); jobsNow.due(); }, 60_000);
    return () => {
      alive = false;
      cancelFirst();
      shown.stop();
      afterEvent.stop();
      offOthers();
      window.removeEventListener(WAITING_CHANGED_EVENT, loadAfterNow);
      window.removeEventListener(NEEDS_COUNT_EVENT, fromList);
      unsub();
      offJobs();
      cancelJobsFirst();
      jobsNow.stop();
      if (jobsPending) clearTimeout(jobsPending);
      clearInterval(iv);
      if (pending.current) clearTimeout(pending.current);
      pending.current = null;
    };
  }, [workspaceId, ready]);

  return counts;
}
