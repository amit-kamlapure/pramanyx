"use client";

import { useEffect, useState } from "react";
import { MUTED, ROW, RULE } from "@/components/clarity/kit";
import { Button } from "@/components/ui/button";
import { Loading, ReadFailed } from "@/components/ui/states";
import { getActivityEvents, getAutomationRuns, type AutomationRun, type SessionEvent } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { alertText } from "@/lib/monitorSummary";
import { OUTCOME_WORD, redactError, shortError, sourceWords } from "@/lib/notificationLog";
import {
  readScheduleAlerts, readScheduleDeliveries, readScheduleVersions, scheduleRunId, type ScheduledThing,
} from "@/lib/schedules";

type Log = "Runs" | "Alert events" | "Delivery events" | "Versions";
type Entry = { id: string; at: string; outcome: string; detail: string; traceId?: string; steps?: string[] };

async function entries(row: ScheduledThing, log: Log): Promise<Entry[]> {
  switch (log) {
    case "Delivery events":
      return (await readScheduleDeliveries(row.id)).map(event => ({
        id: event.id, at: event.fired_at, outcome: OUTCOME_WORD[event.status] ?? event.status,
        detail: [sourceWords(event), shortError(event), event.recommendation].filter(Boolean).join(" · "),
      }));
    case "Alert events":
      return (await readScheduleAlerts(row.id)).map(alert => ({
        id: alert.id, at: alert.triggered_at, outcome: alert.alert_on === "recovered" ? "Recovered" : alert.severity,
        detail: [alertText(alert.message), alert.caveat, alert.closed_at && `Closed ${formatDateTime(alert.closed_at)}`,
          alert.acknowledged && "Acknowledged"].filter(Boolean).join(" · "),
      }));
    case "Versions":
      return (await readScheduleVersions(row)).map(v => ({
        id: v.version_id, at: v.saved_at, outcome: `Version ${v.version}`,
        detail: [v.source, v.saved_by].filter(Boolean).join(" · "),
      }));
    case "Runs": {
      const id = scheduleRunId(row);
      if (!id) return [];
      return (await getAutomationRuns(id)).map((run: AutomationRun & { trace_id?: string }) => ({
        id: run.id, traceId: run.trace_id || run.id, at: run.started_at, outcome: run.outcome.replaceAll("_", " "),
        detail: [run.trigger_via, run.version && `v${run.version}`, run.error || run.reason].filter(Boolean).join(" · "),
        steps: run.effects.map(step => [step.kind.replaceAll("_", " "), step.status.replaceAll("_", " "), step.message]
          .filter(Boolean).join(" · ")),
      }));
    }
  }
}

function TraceEvents({ traceId }: { traceId: string }) {
  const [events, setEvents] = useState<SessionEvent[]>();
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    getActivityEvents({ trace_id: traceId, limit: 50 }).then(result => {
      if (!live) return;
      if (!result.measured) setError("Activity was not recorded.");
      else setEvents(result.events);
    }).catch(e => { if (live) setError(e instanceof Error ? e.message : String(e)); });
    return () => { live = false; };
  }, [traceId]);
  if (error) return <div role="alert">{redactError(error)}</div>;
  if (!events) return <Loading what="trace events" />;
  if (!events.length) return <div style={MUTED}>No trace events recorded.</div>;
  return <ol>{events.map(event => <li key={event.seq}>
    {redactError([formatDateTime(event.at), event.kind.replaceAll("_", " "), event.name,
      event.ok === false ? event.error_class || "Failed" : event.ok ? "OK" : ""].filter(Boolean).join(" · "))}
  </li>)}</ol>;
}

function EventList({ row, log }: { row: ScheduledThing; log: Log }) {
  const [openRun, setOpenRun] = useState("");
  const [items, setItems] = useState<Entry[]>();
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let live = true;
    entries(row, log).then(result => { if (live) { setError(""); setItems(result); } })
      .catch(e => { if (live) setError(e instanceof Error ? e.message : String(e)); });
    return () => { live = false; };
  }, [row, log, retry]);

  if (error) return <ReadFailed what={log.toLowerCase()} error={redactError(error)} onRetry={() => { setError(""); setRetry(n => n + 1); }} />;
  if (!items) return <Loading what={log.toLowerCase()} />;
  if (!items.length) return <div style={MUTED}>No {log.toLowerCase()} recorded.</div>;
  return <div style={{ maxHeight: 300, overflowY: "auto", overflowWrap: "anywhere" }}>
    {items.map(item => <div key={item.id} style={{ ...RULE, paddingBlock: 6 }}>
      <div style={ROW}>
        <time dateTime={item.at} style={MUTED}>{formatDateTime(item.at)}</time>
        <strong>{item.outcome}</strong>
        {redactError(item.detail)}
        {item.traceId && <Button size="xs" variant="secondary" aria-expanded={openRun === item.id}
          onClick={() => setOpenRun(openRun === item.id ? "" : item.id)}>Trace events</Button>}
      </div>
      {item.traceId && openRun === item.id && <TraceEvents traceId={item.traceId} />}
      {!!item.steps?.length && <details>
        <summary>Step results</summary>
        <ol>{item.steps.map((step, i) => <li key={i}>{redactError(step)}</li>)}</ol>
      </details>}
    </div>)}
  </div>;
}

export function ScheduleHistory({ row }: { row: ScheduledThing }) {
  const logs: Log[] = row.kind === "delivery_trigger" ? ["Delivery events"]
    : row.kind === "monitor" ? ["Runs", "Alert events", "Versions"]
    : row.kind === "automation" ? ["Runs", "Versions"] : ["Runs"];
  const [log, setLog] = useState(logs[0]);
  return <section aria-label={`History for ${row.name}`} className="aug-fs-sm" style={{ padding: "8px 8px 16px" }}>
    <div style={{ ...ROW, marginBottom: 6 }}>
      {logs.length === 1 ? <strong>{log}</strong> : logs.map(label =>
        <Button size="xs" key={label} variant="secondary" aria-pressed={label === log} onClick={() => setLog(label)}>{label}</Button>)}
      <span style={MUTED}>Latest 50</span>
    </div>
    <EventList key={log} row={row} log={log} />
  </section>;
}
