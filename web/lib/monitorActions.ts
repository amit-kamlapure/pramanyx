/**
 * Monitors and automations that mean it (the 2026-12-08 audit's R6): what Run now did, an acknowledgement taken back,
 * why a monitor or a chain is paused. (A schedule in words is `components/automations/ScheduleEditor.cronWords`.) The reads and doors are the ones
 * `routers/monitors.py` and `routers/automations.py` serve; the shapes below are the fields R6 added to them.
 */
import { getApiBase } from "@/lib/config";
import type { Automation, MonitorAlert, MonitorDef } from "@/lib/api";

/** A monitor as `GET /monitors` serves it since R6: why the platform paused it, and the edge it said its source
 *  stopped at ("" for neither). */
export type MonitorState = MonitorDef & { paused_reason?: string; source_stopped_at?: string };

/** An alert since R6: the period its reading covers ("" when none), and `source_stopped` as a kind. */
export type AlertState = MonitorAlert & { period?: string };

/** The kind of the one notice a monitor raises when its source stopped (`monitors/runner.py`). */
export const SOURCE_STOPPED = "source_stopped";

/** What Run now did (`POST /monitors/{id}/trigger`): a monitor that is on ran its scheduled check — `fired` when it
 *  raised an alert (its fields ride along), `said` when it did not and why ("not raised again: …", "within its limit",
 *  "its source stopped at …"); one that is off was checked and shown only (`shown_only`). */
export type MonitorRunNow = Partial<MonitorAlert> & {
  fired: boolean;
  read?: string;
  said?: string;
  run_id?: string;
  outcome?: string;
  paused_reason?: string;
  shown_only?: boolean;
};

export async function runMonitorNow(id: string): Promise<MonitorRunNow> {
  const res = await fetch(`${getApiBase()}/monitors/${id}/trigger`, { method: "POST" });
  if (!res.ok) throw new Error(`Run now failed (${res.status})`);
  return res.json();
}

/** Take an acknowledgement back: the alert is open again. */
export async function unacknowledgeAlert(alertId: string): Promise<MonitorAlert> {
  const res = await fetch(`${getApiBase()}/alerts/${alertId}/unacknowledge`, { method: "POST" });
  if (!res.ok) throw new Error(`Could not take the acknowledgement back (${res.status})`);
  return res.json();
}

/** Run now's result as one sentence for the row and the inspector. */
export function runNowWords(res: MonitorRunNow, alertText: (m: string) => string): string {
  const read = res.read ? ` · ${res.read}` : "";
  if (res.shown_only && res.said) return `${res.said[0].toUpperCase()}${res.said.slice(1)}`;
  if (res.shown_only) {
    return res.fired
      ? `Off — would raise: ${res.severity} — ${alertText(res.message ?? "")}${read} · shown, not filed`
      : `Off — no condition met${read} · shown, not filed`;
  }
  if (res.fired) return `Raised: ${res.severity} — ${alertText(res.message ?? "")}${read}`;
  const said = res.said && res.said !== "no alert" ? res.said : "No condition met";
  return `${said[0].toUpperCase()}${said.slice(1)}${read}`;
}

/** An automation as `GET /automations` serves it since R6. */
export type AutomationState = Automation & {
  /** "paused: its monitor “…” is off (…) — turn the monitor on to resume"; "" when nothing pauses it. */
  paused_by?: string;
  /** When the heartbeat last asked it and what it answered — a tick that did nothing is no run. */
  last_check?: { checked_at: string; outcome: string; reason: string } | null;
  /** "nothing to post" when its last run fired and sent nothing. */
  last_said?: string;
};

/** How a fired run that sent nothing begins its reason (`automations/engine.py` NOTHING_SENT). */
export const NOTHING_SENT = "nothing to post";
