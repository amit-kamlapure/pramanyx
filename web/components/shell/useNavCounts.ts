"use client";

/**
 * The counts behind the rail's badges, from reads that change nothing:
 *
 *   unackedAlerts   open monitor alerts (GET /alerts) — not acknowledged and not closed by a recovery (`isOpen`) —
 *                   amber: each one waits on a human
 *   runningRuns     agent runs in flight (GET /investigations, status "running") — neutral: a count
 *   decisionsDue    decisions whose review date has come with no outcome booked (GET /record/decisions?due)
 *   inquiriesDue    waiting inquiries whose check date has come (GET /record/inquiries?due)
 *   departuresOwed  sends held for a person's mark or answer (GET /departures/summary)
 *   needsYou        what waits in the Inbox that this person has not opened (GET /needs-you/count, 2026-11-26) — to
 *                   decide, alerts, and the review of the Areas they answer for; a read, never the sweep Agent Ops runs
 *
 * The last three are what the Now page lists under "Waiting on you"; their sum is its badge, amber
 * like the alerts: each one waits on a human. What a person set aside on that page until a later
 * day (GET /record/set-aside) is left out of each, as it is left off the page's list.
 *
 * Agent Ops' needs-human count is deliberately absent. Its route (GET …/needs-human) runs the
 * expiry and parked-run sweeps on every call, so polling it from the shell would run those sweeps
 * from every screen; it stays on the Agent Ops workspace, which already polls it while open.
 *
 * Refresh rides the shared kernel event stream (monitor.alert, investigation.*), throttled, with
 * a slow fallback interval — acknowledging an alert emits no event, so the interval catches it.
 *
 * One reading for every tab, and none from a hidden one (R8, 2026-12-08). Every open tab re-read all
 * seven every minute and on every event, so ten tabs made seventy reads a minute — the Inbox count
 * among them rebuilding the whole Inbox each time. Now the tabs take turns (`lib/acrossTabs.ts`): the
 * first that needs the counts reads them, and the others take its reading when it is recent enough —
 * under a minute old for the minute's tick, made after the event for an event. A hidden tab notes that
 * its counts are due and reads them when it is shown again (`whenShown`).
 */
import { useEffect, useRef, useState } from "react";

import { getAllAlerts, getDepartureSummary, getDepartures } from "@/lib/api";
import { isOpen } from "@/lib/monitorSummary";
import { getApiBase } from "@/lib/config";
import { owes } from "@/lib/departures";
import { subscribeKernelEvents } from "@/lib/events";
import { WAITING_CHANGED_EVENT, getSetAside, listDecisions, listInquiries } from "@/lib/record";
import { readNeedsYouCount } from "@/lib/needsYou";
import { whenIdle } from "@/lib/whenIdle";
import { whenShown } from "@/lib/whenShown";
import { onAcrossTabs, readAcrossTabs } from "@/lib/acrossTabs";

export interface NavCounts {
  unackedAlerts: number;
  runningRuns: number;
  decisionsDue: number;
  inquiriesDue: number;
  departuresOwed: number;
  needsYou: number;
}

const NONE: NavCounts = { unackedAlerts: 0, runningRuns: 0, decisionsDue: 0, inquiriesDue: 0, departuresOwed: 0, needsYou: 0 };

/** What the Now page holds for a person — its badge. */
export function waitingOnAPerson(c: NavCounts): number {
  return c.decisionsDue + c.inquiriesDue + c.departuresOwed;
}

/** The seven reads behind the counts, side by side; a count whose read failed is left out (it keeps what it showed). */
export async function readNavCounts(workspaceId?: string): Promise<Partial<NavCounts>> {
  const ws = workspaceId || undefined;
  // What a person set aside is off the count as it is off the list. An older API has no such read, and then nothing
  // is set aside.
  const aside = getSetAside()
    .then(a => new Set(a.active.map(x => `${x.item_kind}:${x.ref}`)))
    .catch(() => new Set<string>());
  const [alerts, runs, decisions, inquiries, departures, needs] = await Promise.allSettled([
    getAllAlerts(undefined, 100, ws).then(rows => rows.filter(isOpen).length),
    fetch(`${getApiBase()}/investigations${ws ? `?workspace_id=${encodeURIComponent(ws)}` : ""}`)
      .then(r => (r.ok ? r.json() : []))
      .then((rows: unknown) => Array.isArray(rows)
        ? rows.filter(r => (r as { status?: string }).status === "running").length : 0),
    Promise.all([listDecisions({ due: true }), aside]).then(([rows, off]) => rows.filter(d => !off.has(`decision:${d.key}`)).length),
    Promise.all([listInquiries({ due: true }), aside]).then(([rows, off]) => rows.filter(q => !off.has(`inquiry:${q.key}`)).length),
    aside.then(async off => {
      // The summary is one cheap count; the rows are read only when one of them is set aside.
      if (![...off].some(k => k.startsWith("departure:"))) return (await getDepartureSummary())?.awaiting ?? 0;
      const rows = (await getDepartures({ awaiting: true, limit: 200 })) ?? [];
      return rows.filter(d => owes(d) !== null && !off.has(`departure:${d.id}`)).length;
    }),
    readNeedsYouCount(ws).then(n => n.badge),
  ]);
  const got: Partial<NavCounts> = {};
  if (alerts.status === "fulfilled") got.unackedAlerts = alerts.value;
  if (runs.status === "fulfilled") got.runningRuns = runs.value;
  if (decisions.status === "fulfilled") got.decisionsDue = decisions.value;
  if (inquiries.status === "fulfilled") got.inquiriesDue = inquiries.value;
  if (departures.status === "fulfilled") got.departuresOwed = departures.value;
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
    const throttled = () => {
      if (pending.current) return;
      pending.current = setTimeout(() => { pending.current = null; afterEvent.due(); }, 5_000);
    };
    const unsub = subscribeKernelEvents(throttled, { kinds: ["monitor.alert", "investigation.", "inquiry.", "outcome."] });
    const iv = setInterval(shown.due, 60_000);
    return () => {
      alive = false;
      cancelFirst();
      shown.stop();
      afterEvent.stop();
      offOthers();
      window.removeEventListener(WAITING_CHANGED_EVENT, loadAfterNow);
      unsub();
      clearInterval(iv);
      if (pending.current) clearTimeout(pending.current);
      pending.current = null;
    };
  }, [workspaceId, ready]);

  return counts;
}
