"use client";

import { useState } from "react";
import { createAutomation } from "@/lib/api";
import { createPayload } from "@/components/automations/AutomationAuthor";
import { ScheduleClock, ScheduleEditor, cronWords } from "@/components/automations/ScheduleEditor";
import { FormDialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";

/** Freeze the editor selection and connection for review. No parameter values or result rows are copied. */
export function QuerySchedule({ sql, name, connection, connectionName, issue, close }: {
  sql: string; name: string; connection: string; connectionName: string; issue: string; close: () => void;
}) {
  const [title, setTitle] = useState(name);
  const [clock, setClock] = useState(() => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC");
  const [cron, setCron] = useState("0 9 * * *");
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");
  async function save() {
    if (busy || issue || saved || !title.trim() || !cron.trim()) return;
    setBusy(true);
    setError("");
    try {
      const body = createPayload(connection, title.trim(), {
        timezone: clock, conditions: [{ kind: "schedule", config: { cron } }],
        effects: [{ kind: "trusted_query", config: { question: title.trim(), sql } }],
      });
      await createAutomation({ ...body, enabled: false });
      setSaved(true);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save schedule.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <FormDialog open title={saved ? "Schedule saved · Disabled" : "Schedule query"}
      busy={busy} onOpenChange={open => { if (!open) close(); }}>
      {issue ? <p role="alert">{issue}</p> : saved ? (
        <div role="status" style={{ display: "grid", gap: 8 }}>
          <strong>{title} · {connectionName}</strong>
          <span>{cronWords(cron, clock)}</span>
          <span>Enable it in Agent Ops → Schedules.</span>
          <Button onClick={close} style={{ justifySelf: "end" }}>Done</Button>
        </div>
      ) : (
        <fieldset disabled={busy} className="aug-fs-sm" style={{ display: "grid", gap: 12, minWidth: 0 }}>
          <label>Schedule name
            <Input aria-label="Schedule name" value={title} onChange={e => setTitle(e.target.value)} />
          </label>
          <div>
            <ScheduleClock value={clock} onChange={setClock} />
            <ScheduleEditor cron={cron} timezone={clock} onCron={setCron} />
          </div>
          <div>
            <strong>{connectionName}</strong>
            <pre style={{ padding: 10, maxHeight: 140, overflow: "auto", background: "var(--bg-1)", whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{sql}</pre>
          </div>
          <p>Saving runs this SQL once for verification. The schedule stays disabled and keeps its own private copy.</p>
          {error && <div role="alert" style={{ color: "var(--red4)" }}>{error}</div>}
          <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}>
            <Button variant="ghost" size="sm" onClick={close} disabled={busy}>Cancel</Button>
            <Button size="sm" onClick={save} disabled={!title.trim() || !cron.trim() || busy}>
              {busy ? "Verifying…" : "Verify and save disabled"}
            </Button>
          </div>
        </fieldset>
      )}
    </FormDialog>
  );
}
