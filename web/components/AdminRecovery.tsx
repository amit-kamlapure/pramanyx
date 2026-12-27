"use client";

import { useCallback, useEffect, useState } from "react";
import { Card, Chip, MUTED, ROW, RULE } from "@/components/clarity/kit";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select";
import { Details } from "@/components/settings/parts";
import { getApiBase } from "@/lib/config";
import { formatCount, formatFileSize, formatTimestamp } from "@/lib/format";

type Check = "verify" | "rehearse";
type Action = "backup" | Check | "schedule";
type Frequencies = Record<Check, "off" | "daily" | "weekly">;
type Schedule = Frequencies & { revision: string; next_due: Partial<Record<Check, string>> };
type Point = { name: string; taken_at: string } & (
  | { problem: string }
  | { digest: string; stores: number; files: number; bytes: number; excluded: number; warnings: number }
);
type Report = {
  id: string; name: string; digest: string; action: Action; status: "started" | "passed" | "failed" | "taken" | "saved";
  schedule?: Frequencies; scheduled?: Check[];
  problem?: string; elapsed_ms?: number; total?: number; checked?: number; staged?: number;
  stores?: number; tables?: number; rows?: number;
};
type Inventory = {
  points: Point[];
  schedule: Schedule;
  health: { ok: boolean | null; last_check: string | null; outcome: string | null };
  history: (Report & { actor: string; at: string; seq: number })[];
};

const actions = { backup: "Backup", verify: "Checksum verification", rehearse: "Restore rehearsal", schedule: "Automatic checks" };
const pending = { backup: "Taking backup…", verify: "Checking hashes…", rehearse: "Rehearsing restore…", schedule: "Saving schedule…" };

async function request<T>(body?: object, signal?: AbortSignal): Promise<T> {
  const response = await fetch(getApiBase() + "/admin/recovery", {
    cache: "no-store", signal,
    ...(body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {}),
  });
  if (!response.ok) {
    const { detail } = await response.json().catch(() => ({}));
    throw new Error(typeof detail === "string" ? detail : "Recovery unavailable. Check your access and refresh.");
  }
  return response.json();
}

function Outcome({ report: r }: { report: Report }) {
  return (
    <div style={{ ...ROW, overflowWrap: "anywhere" }}>
      <Chip tone={r.status === "failed" ? "down" : r.status === "started" ? "amber" : "up"}>
        {r.status === "started" ? "Outcome pending" : r.status}
      </Chip>
      <strong>{r.scheduled ? "Scheduled · " : ""}{r.scheduled?.length === 2 ? "Verification and restore rehearsal" : actions[r.action]}</strong>
      {r.schedule && <span>Verification {r.schedule.verify} · Restore drill {r.schedule.rehearse}</span>}
      {r.name && <span>{r.name}</span>}
      {r.elapsed_ms != null && <span style={MUTED}>{formatCount(r.elapsed_ms)} ms</span>}
      {r.total != null && <span>{formatCount(r.checked ?? 0)} of {formatCount(r.total)} hashes matched</span>}
      {r.action === "rehearse" && r.total != null && (
        <span>{formatCount(r.staged ?? 0)} staged entries checked · {formatCount(r.stores ?? 0)} databases
          {" · "}{formatCount(r.tables ?? 0)} tables · {formatCount(r.rows ?? 0)} rows</span>
      )}
      {r.problem && <span style={{ color: "var(--red4)" }}>{r.problem}</span>}
    </div>
  );
}

function AutomaticChecks({ schedule, paused, busy, save }: {
  schedule: Schedule; paused: boolean; busy: boolean; save: (values: Frequencies) => void;
}) {
  const [draft, setDraft] = useState<Frequencies>({ verify: schedule.verify, rehearse: schedule.rehearse });
  const changed = draft.verify !== schedule.verify || draft.rehearse !== schedule.rehearse;
  const enabled = schedule.verify !== "off" || schedule.rehearse !== "off";
  return (
    <div style={{ ...ROW, ...RULE, paddingTop: 10 }}>
      <strong>Automatic checks</strong>
      {(["verify", "rehearse"] as const).map(check => {
        const label = check === "verify" ? "Verification" : "Restore drill";
        const due = schedule.next_due[check];
        return (
          <div key={check} style={ROW}>
            <label htmlFor={`recovery-${check}`}>{label}</label>
            <SelectField id={`recovery-${check}`} aria-label={label} disabled={busy} value={draft[check]}
              onChange={e => setDraft({ ...draft, [check]: e.target.value })}>
              <option value="off">Off</option>
              <option value="daily">Daily</option>
              <option value="weekly">Weekly</option>
            </SelectField>
            {due && !changed && !paused && <span style={MUTED}>Due {formatTimestamp(due)}</span>}
          </div>
        );
      })}
      <Button size="xs" variant="secondary" disabled={busy || !changed} onClick={() => save(draft)}>Save schedule</Button>
      {paused && (enabled || changed) && <Chip tone="amber">Paused while the server scheduler is off</Chip>}
    </div>
  );
}

function LastCheck({ point, history }: { point: Point; history: Inventory["history"] }) {
  if ("problem" in point) return null;
  const last = history.find(event => event.action !== "backup" && event.name === point.name && event.digest === point.digest);
  if (!last) return <span style={MUTED}>No check in the last ten recovery actions</span>;
  return (
    <div style={ROW}>
      <Chip tone={last.status === "passed" ? "up" : last.status === "failed" ? "down" : "amber"}>
        {actions[last.action]} · {last.status === "started" ? "outcome pending" : last.status}
      </Chip>
      <span style={MUTED}>{formatTimestamp(last.at)}</span>
    </div>
  );
}

export function AdminRecovery() {
  const [inventory, setInventory] = useState<Inventory>();
  const [result, setResult] = useState<Report>();
  const [busy, setBusy] = useState<Action | "refresh" | null>("refresh");
  const [error, setError] = useState("");

  const refresh = useCallback(async (signal?: AbortSignal) => {
    setBusy("refresh");
    setError("");
    try {
      const data = await request<Inventory>(undefined, signal);
      if (!signal?.aborted) setInventory(data);
    } catch (e) {
      if (!signal?.aborted) {
        setInventory(undefined);
        setError(e instanceof Error ? e.message : "Could not load recovery points.");
      }
    } finally {
      if (!signal?.aborted) setBusy(null);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void refresh(controller.signal);
    return () => controller.abort();
  }, [refresh]);

  async function run(action: Action, point?: Point, frequencies?: Frequencies) {
    if (busy) return;
    setBusy(action);
    setResult(undefined);
    setError("");
    try {
      const target = point && "digest" in point ? { name: point.name, digest: point.digest } : {};
      const schedule = frequencies ? { ...frequencies, revision: inventory?.schedule.revision } : undefined;
      setResult(await request<Report>({ action, ...target, schedule }));
      await refresh();
    } catch (e) {
      setBusy(null);
      setInventory(undefined);
      setError((e instanceof Error ? e.message : "Outcome unknown.") + " Refresh to check the audit log.");
    }
  }

  const health = inventory?.health;
  return (
    <Card id="access-recovery" label="Backup and recovery" testId="admin-recovery"
      right={<Button size="xs" variant="ghost" disabled={!!busy} onClick={() => { setResult(undefined); void refresh(); }}>
        Refresh
      </Button>}>
      <div className="aug-fs-sm" style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr)", gap: 10 }}>
        <div role="status" aria-live="polite">
          {busy ? (busy === "refresh" ? "Reading recovery points…" : pending[busy]) : result && <Outcome report={result} />}
        </div>
        {error && <div role="alert" style={{ color: "var(--red4)" }}>{error}</div>}
        {inventory && health && <>
          <div style={ROW}>
            <Chip tone={health.ok == null ? "plain" : health.ok ? "up" : "amber"}>
              {health.ok == null ? "Backup schedule off" : health.ok ? "Backup schedule healthy" : "Check backup schedule"}
            </Chip>
            <span style={MUTED}>{health.last_check
              ? `Last backup check ${formatTimestamp(health.last_check)} · ${health.outcome?.replace(/_/g, " ") ?? "unknown"}`
              : "No backup check reported"}</span>
            <Button size="xs" variant="secondary" style={{ marginLeft: "auto" }} disabled={!!busy}
              onClick={() => void run("backup")}>Take backup</Button>
          </div>
          <div style={ROW}>
            <span style={MUTED}>Verify a backup or rehearse a restore without changing live data.</span>
            <Details label="How checks work" testId="recovery-details">
              <p>Verification compares SHA-256 hashes with the manifest. A restore drill also stages temporary copies,
                checks SQLite integrity, versions and row counts, then removes the copies.</p>
              <p>Automatic checks use the newest backup, starting at the next hourly backup cycle.
                When both checks are due, one drill covers both. The recovery audit records each outcome.</p>
              <p>Manual backups make a fresh copy and follow scheduled retention. External databases and secret keys
                need separate recovery.</p>
            </Details>
          </div>
          <AutomaticChecks key={inventory.schedule.revision} schedule={inventory.schedule} paused={health.ok == null}
            busy={!!busy} save={values => void run("schedule", undefined, values)} />
          {!inventory.points.length && <p>No rolling backups yet. Take a backup to create a recovery point.</p>}
          {inventory.points.map(point => (
            <div key={point.name} style={{ ...RULE, ...ROW, paddingTop: 10 }}>
              <div style={{ flex: "1 1 260px", minWidth: 0, overflowWrap: "anywhere" }}>
                <strong>{formatTimestamp(point.taken_at)}</strong> · {point.name}
                {"problem" in point ? <p style={{ color: "var(--red4)" }}>{point.problem}</p> : <>
                  <p style={MUTED}>{formatFileSize(point.bytes)} · {formatCount(point.stores)} databases
                    {" · "}{formatCount(point.files)} files · {formatCount(point.excluded)} excluded entries</p>
                  {!!point.warnings && <p style={{ color: "var(--amb4)" }}>
                    {formatCount(point.warnings)} files changed during backup and may be incomplete.
                  </p>}
                  <LastCheck point={point} history={inventory.history} />
                </>}
              </div>
              {"digest" in point && <>
                <Button size="xs" variant="secondary" disabled={!!busy} aria-label={`Verify ${point.name}`}
                  onClick={() => void run("verify", point)}>Verify</Button>
                <Button size="xs" variant="secondary" disabled={!!busy} aria-label={`Rehearse restore ${point.name}`}
                  onClick={() => void run("rehearse", point)}>Rehearse restore</Button>
              </>}
            </div>
          ))}
          <Details label="Recovery audit" testId="recovery-audit">
            {!inventory.history.length && <span>No recovery actions recorded.</span>}
            {inventory.history.map(event => (
              <div key={event.id} style={{ padding: "6px 0", overflowWrap: "anywhere" }}>
                <div style={MUTED}>{formatTimestamp(event.at)} · {event.actor} · Event #{event.seq}</div>
                <Outcome report={event} />
                {event.digest && <div style={MUTED}>Manifest SHA-256 · {event.digest}</div>}
              </div>
            ))}
          </Details>
        </>}
      </div>
    </Card>
  );
}
