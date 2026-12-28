/**
 * Schedules & alerts reads the inventory from GET /schedules. Each original service
 * remains responsible for execution, history and changes to its schedule.
 */
import {
  fastApiError, getActionTriggers, getBriefSubscriptions, pauseAutomation, runAutomation,
  setAutomationEnabled, testBriefSubscription, updateBriefSubscription, type AutomationVersion, type MonitorAlert,
} from "@/lib/api";
import { runMonitorNow, runNowWords } from "@/lib/monitorActions";
import { alertText } from "@/lib/monitorSummary";
import { OUTCOME_WORD, shortError, type DeliveryLog } from "@/lib/notificationLog";
import { getApiBase } from "@/lib/config";

export type ScheduleKind = "monitor" | "automation" | "briefing" | "app_subscription" | "delivery_trigger" | "operation";

export interface ScheduledThing {
  kind: ScheduleKind;
  category?: string;
  enabled?: boolean;
  kind_words: string;
  id: string;
  name: string;
  connection_id: string;
  connection_name: string;
  /** on · paused · off · failed · muted · ended */
  state: string;
  state_words: string;
  /** When it runs, in words, its clock named — or what it runs on when not a clock. */
  said: string;
  timezone: string;
  /** The next run, UTC ("" when there will be none). */
  next_run: string;
  last_run_at: string;
  attempted_at?: string;
  last_check_at?: string;
  diagnosis?: string;
  historical_error?: boolean;
  overdue?: boolean;
  last_status: string;
  last_error: string;
  goes_to: string;
  origin: string;
  /** The page it is changed on (`?tab=…`), and that page in words. */
  edit: string;
  edit_words: string;
}

export interface Schedules {
  items: ScheduledThing[];
  counts: Record<ScheduleKind, number>;
  kind_words: Record<ScheduleKind, string>;
  on: number;
  failed: number;
  not_read: string[];
}

export async function readSchedules(workspaceId?: string): Promise<Schedules> {
  const res = await fetch(`${getApiBase()}/schedules${workspaceId ? `?workspace_id=${encodeURIComponent(workspaceId)}` : ""}`);
  if (!res.ok) throw new Error(fastApiError(await res.json().catch(() => ({})), `Reading the schedules failed (${res.status})`));
  return res.json();
}

/** A day from now, as "YYYY-MM-DD" — module scope, because reading the clock inside a component is impure. */
export function dayFromNow(days: number, clock: string): string {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: clock, day: "2-digit", month: "2-digit", year: "numeric",
  }).formatToParts(new Date());
  const part = (type: string) => Number(parts.find(p => p.type === type)?.value);
  return new Date(Date.UTC(part("year"), part("month") - 1, part("day") + days)).toISOString().slice(0, 10);
}

export function alternateClock(clock: string): string {
  const local = myClock();
  const canonical = new Intl.DateTimeFormat("en", { timeZone: clock }).resolvedOptions().timeZone;
  return local === canonical ? "UTC" : local;
}

export function formatTrigger(at: string, zone: string): string {
  return new Intl.DateTimeFormat("en-GB", { timeZone: zone, weekday: "short", day: "numeric",
    month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", timeZoneName: "shortOffset" }).format(new Date(at));
}

/** The person's own clock — the one a next run is said in. */
export function myClock(): string {
  try { return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC"; } catch { return "UTC"; }
}

/** A next run in the person's words and clock: "Mon 14 Dec, 09:00 (Asia/Kolkata)"; one whose time has passed is due, its
 *  run not started yet (the scheduler's next tick) — never a time in the past said as if it were to come. */
export function nextRunWords(iso: string, now = new Date(), clock = myClock()): string {
  if (!iso) return "";
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return "";
  if (at.getTime() <= now.getTime()) return "due now — its run has not started yet";
  const words = new Intl.DateTimeFormat("en-GB", {
    weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hour12: false, timeZone: clock,
  }).format(at).replace(",", "");
  return `next ${words} (${clock})`;
}

// ── a rhythm a person says, as the scheduler's cron ────────────────────────────────────────────────────────────────

export const WEEKDAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"] as const;

/** How far ``clock`` is ahead of UTC at the instant ``at``, in ms. */
function offsetAt(at: number, clock: string): number {
  const parts = Object.fromEntries(new Intl.DateTimeFormat("en-US", {
    timeZone: clock, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit",
  }).formatToParts(new Date(at)).map(p => [p.type, p.value]));
  const wall = Date.UTC(Number(parts.year), Number(parts.month) - 1, Number(parts.day), Number(parts.hour) % 24, Number(parts.minute), Number(parts.second));
  return wall - Math.floor(at / 1000) * 1000;
}

/** The instant a wall time in ``clock`` falls on. */
function instantOf(y: number, m: number, d: number, h: number, mi: number, clock: string): number {
  const guess = Date.UTC(y, m, d, h, mi);
  return guess - offsetAt(guess - offsetAt(guess, clock), clock);
}

export interface Rhythm {
  period: "day" | "week" | "month";
  /** 0 = Sunday … 6 = Saturday (a week's). */
  weekday: number;
  /** 1–28 (a month's). */
  day: number;
  /** "HH:MM", in the person's clock. */
  time: string;
}

/**
 * A rhythm in the person's own clock ("every Monday at 09:00, Asia/Kolkata") as the UTC cron the scheduler reads (a
 * subscription keeps no clock of its own), and the first time it falls on after ``now``. Refused, with why, when no
 * cron can say it: a month's day whose time falls on the previous month's last day in UTC.
 */
export function rhythmCron(r: Rhythm, clock = myClock(), now = new Date()):
  { cron: string; first: Date; words: string } | { refused: string } {
  const [h, mi] = r.time.split(":").map(Number);
  if (!Number.isInteger(h) || !Number.isInteger(mi)) return { refused: "Choose a time." };
  const localNow = new Date(now.getTime() + offsetAt(now.getTime(), clock));
  let first: number | null = null;
  for (let i = 0; i < 62 && first === null; i++) {
    const day = new Date(Date.UTC(localNow.getUTCFullYear(), localNow.getUTCMonth(), localNow.getUTCDate() + i));
    const fits = r.period === "day" || (r.period === "week" && day.getUTCDay() === r.weekday)
      || (r.period === "month" && day.getUTCDate() === r.day);
    if (!fits) continue;
    const at = instantOf(day.getUTCFullYear(), day.getUTCMonth(), day.getUTCDate(), h, mi, clock);
    if (at > now.getTime()) first = at;
  }
  if (first === null) return { refused: "That time could not be placed — choose another." };
  const u = new Date(first);
  const [um, uh] = [u.getUTCMinutes(), u.getUTCHours()];
  let cron: string;
  if (r.period === "day") cron = `${um} ${uh} * * *`;
  else if (r.period === "week") cron = `${um} ${uh} * * ${u.getUTCDay()}`;
  else {
    const shift = u.getUTCDate() - r.day;
    if (shift < -1 || (shift !== 0 && r.day === 1)) {
      return { refused: `In UTC, ${r.time} on the 1st falls in the month before — choose the 2nd or later, or a later time.` };
    }
    cron = `${um} ${uh} ${u.getUTCDate()} * *`;
  }
  const at = `${r.time} ${clock}`;
  const words = r.period === "day" ? `Every day at ${at}` : r.period === "week" ? `Every ${WEEKDAYS[r.weekday]} at ${at}`
    : `On day ${r.day} of every month at ${at}`;
  return { cron, first: u, words };
}

// ── Edit, for a Briefing schedule ──────────────────────────────────────────────────────────────────────────────────

const OPEN_BRIEF_SCHEDULE = "pramanyx_open_brief_schedule";

/** Schedules & alerts' Edit on a Briefing schedule: the Briefing opens with its Schedule shown. Said in this tab for the
 *  page about to open — the shell rewrites the address to its own params before the Briefing mounts, so a `?schedule=1`
 *  alone did not reach it (seen live, 2026-12-10). */
export function openBriefScheduleNext(): void {
  try { sessionStorage.setItem(OPEN_BRIEF_SCHEDULE, "1"); } catch { /* the Briefing opens without it shown */ }
  // A Briefing already mounted (the shell keeps a page mounted once shown) hears it instead of reading it at mount.
  if (typeof window !== "undefined") setTimeout(() => window.dispatchEvent(new Event(OPEN_BRIEF_SCHEDULE_EVENT)), 0);
}

/** Said when Schedules & alerts' Edit asks the Briefing to show its Schedule. */
export const OPEN_BRIEF_SCHEDULE_EVENT = "pramanyx:open-brief-schedule";

/** Show the Schedule when asked, while mounted: ``show`` is the page's own setter. */
export function onBriefScheduleAsked(show: (on: boolean) => void): () => void {
  const forget = () => { try { sessionStorage.removeItem(OPEN_BRIEF_SCHEDULE); } catch { /* none kept */ } };
  forget();          // an ask read at mount is used up
  const hear = () => { forget(); show(true); };
  window.addEventListener(OPEN_BRIEF_SCHEDULE_EVENT, hear);
  return () => window.removeEventListener(OPEN_BRIEF_SCHEDULE_EVENT, hear);
}

/** Whether the Briefing opening now was asked to show its Schedule. A read only — a state initializer may run twice
 *  in development, so the ask is forgotten by `onBriefScheduleAsked`, once mounted. */
export function wantsBriefSchedule(): boolean {
  if (typeof window === "undefined") return false;
  try {
    return sessionStorage.getItem(OPEN_BRIEF_SCHEDULE) === "1"
      || new URLSearchParams(window.location.search).get("schedule") === "1";
  } catch { return false; }
}

// The scheduler adopts monitors and both subscription types under stable ids
// (automations/adopt.py). A delivery trigger has sends, never scheduler runs.
export function scheduleRunId(row: ScheduledThing): string | null {
  switch (row.kind) {
    case "automation": return row.id;
    case "monitor": return `monitor:${row.id}`;
    case "delivery_trigger": return null;
    default: return `brief:${row.id}`;
  }
}

async function scheduleRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${getApiBase()}${path}`, init);
  if (!res.ok) throw new Error(fastApiError(await res.json().catch(() => ({})), `Request failed (${res.status})`));
  return res.json();
}

export function readScheduleAlerts(id: string) {
  return scheduleRequest<MonitorAlert[]>(`/monitors/${encodeURIComponent(id)}/alerts?limit=50`);
}

export async function readScheduleDeliveries(id: string) {
  const { logs } = await scheduleRequest<{ logs: DeliveryLog[] }>(`/actions/logs?trigger_id=${encodeURIComponent(id)}&limit=50`);
  return logs.reverse();
}

export async function readScheduleVersions(row: ScheduledThing) {
  const resource = row.kind === "monitor" ? "monitors" : "automations";
  const { versions } = await scheduleRequest<{ versions: AutomationVersion[] }>(`/${resource}/${encodeURIComponent(row.id)}/versions`);
  return versions;
}

export async function setScheduleEnabled(row: ScheduledThing, enabled: boolean) {
  const id = encodeURIComponent(row.id);
  switch (row.kind) {
    case "monitor":
      await scheduleRequest(`/monitors/${id}/${enabled ? "enable" : "disable"}`, { method: "POST" });
      break;
    case "automation":
      if (row.state === "muted" && enabled) await pauseAutomation(row.id, null);
      else await setAutomationEnabled(row.id, enabled);
      break;
    case "delivery_trigger": {
      // This is a full PUT. Keep the current masked URL, headers and routing fields.
      const trigger = (await getActionTriggers()).find(t => t.id === row.id);
      if (!trigger) throw new Error("Trigger no longer available");
      await scheduleRequest(`/actions/triggers/${id}`, { method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...trigger, enabled }) });
      break;
    }
    default: {
      const sub = (await getBriefSubscriptions(row.connection_id)).find(s => s.id === row.id && s.conn_id === row.connection_id);
      if (!sub) throw new Error("Subscription no longer available");
      const { conn_id, name, trigger_id, period, send_cron, content } = sub;
      await updateBriefSubscription(row.id, { conn_id, name, trigger_id, period, send_cron, content, enabled });
    }
  }
}

export async function executeSchedule(row: ScheduledThing): Promise<string> {
  switch (row.kind) {
    case "monitor": return runNowWords(await runMonitorNow(row.id), alertText);
    case "automation": {
      const run = await runAutomation(row.id);
      return [run.outcome.replaceAll("_", " "), run.error || run.reason].filter(Boolean).join(" · ");
    }
    case "delivery_trigger": {
      const result = await scheduleRequest<Pick<DeliveryLog, "status" | "error" | "http_status">>(
        `/actions/triggers/${encodeURIComponent(row.id)}/test`, { method: "POST" });
      return [OUTCOME_WORD[result.status] ?? result.status, shortError(result)].filter(Boolean).join(" · ");
    }
    default: {
      const result = await testBriefSubscription(row.id);
      return [result.status === "ok" ? (result.sent === false ? "Edition saved" : "Sent") : result.status, result.error].filter(Boolean).join(" · ");
    }
  }
}
