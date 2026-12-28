import { useEffect, useEffectEvent, useRef, useState } from "react";
import { SchemaImpact } from "./SchemaImpact";
import { Progress } from "@radix-ui/themes";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { getApiBase } from "@/lib/config";
import { formatCount, formatTimestampWithOffset as pipelineTime } from "@/lib/format";

const modes = { append: "Append only", snapshot: "Snapshot CDC", log: "Change log CDC", sqlserver: "SQL Server native CDC" };
type Mode = keyof typeof modes;
// A catalog name is a UI hint only. The server checks table metadata on every read.
export function suggestedFormat(catalog?: string | null) {
  switch (catalog?.toLowerCase()) {
    case "iceberg": return "iceberg";
    case "delta":
    case "delta_lake": return "delta";
    default: return "";
  }
}

type Source = { catalog?: string | null; table: string; keys: string[]; measures: string[]; operations: string[]; capture?: string };
type Automation = {
  enabled: boolean; available: boolean; generation: number; minutes: number; size?: number;
  last_output?: Pick<Attempt, "revision" | "cursor" | "updated" | "attempt" | "automatic" | "generation"> | null;
  ceiling?: string | null; checked?: string; due?: number; error?: string; tries?: number;
  poll_seconds?: number | null; retries: number;
};
type Handover = {
  handover?: "waiting" | "replaying" | "complete" | "gap" | null;
  snapshot_owner?: string | null;
  reconciliation_required?: boolean;
  replayed?: number | null;
};
type Attempt = Handover & {
  automatic?: boolean;
  generation?: number | null;
  attempt: number; retry_in?: number | null;
  revision: number; updated: string; error: string; count: number; first: string | null;
  cursor: string | null; ceiling: string | null; size: number;
};
type Pipeline = Handover & {
  snapshot_lsn?: string | null;
  mode: Mode; entity?: string; operation?: string; capture?: string; format?: string;
  live: number; inserted: number; updated_rows: number; deleted: number;
  id: string; name: string; table: string; key: string; measure: string; status: string;
  cursor: string | null; upper: string | null; target: number | null; processed: number;
  reconciled_total?: string | null; total: string; batches: number; revision: number; error: string; size: number; ceiling: string | null;
};
type Detail = Pipeline & { history: Attempt[]; automation: Automation };
type Result = Pipeline & { receipt: Attempt; automation: Automation };

function runLabel(receipt: Pick<Attempt, "automatic" | "generation">) {
  return receipt.automatic ? `Generation ${receipt.generation ?? "unknown"}` : "Manual";
}

class AccessDenied extends Error {}

export async function request<T>(url: string, body?: object): Promise<T> {
  const response = await fetch(url, {
    cache: "no-store",
    ...(body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  });
  if (!response.ok) {
    const detail = (await response.json().catch(() => null))?.detail;
    if (response.status === 401 || response.status === 403 || response.status === 404) {
      throw new AccessDenied(detail?.error === "permission_denied"
        ? "Your role cannot access pipelines. Ask an owner for Editor access."
        : typeof detail === "string" ? detail : "This pipeline is unavailable to your account.");
    }
    throw new Error(typeof detail === "string" ? detail : response.status === 422
      ? "Check the batch size, number of digits and selected fields."
      : "Request failed. Refresh to check the last saved batch before retrying.");
  }
  return response.json();
}

const grid = { gridTemplateColumns: "repeat(auto-fit, minmax(160px, 1fr))" };
const muted = { color: "var(--t2)" };

function Pick({ label, value, choices, change, disabled }: {
  label: string; value: string; choices: string[]; change: (v: string) => void; disabled: boolean;
}) {
  return <div className="grid gap-2">
    <span>{label}</span>
    <SelectField aria-label={label} value={value} onChange={e => change(e.target.value)} disabled={disabled}>
      {choices.map(v => <option key={v} value={v}>{v}</option>)}
    </SelectField>
  </div>;
}

function Setup({ sources, save, busy, engine, conn }: {
  conn: string;
  sources: Source[]; save: (body: object) => void; busy: boolean; engine?: string;
}) {
  const native = engine === "mssql";
  const [name, setName] = useState("");
  const [table, setTable] = useState("");
  const [key, setKey] = useState("");
  const [measure, setMeasure] = useState("");
  const files = engine === "local_upload";
  const [mode, setMode] = useState<Mode>(native ? "sqlserver" : "snapshot");
  const [immutable, confirmImmutable] = useState(false);
  const [format, setFormat] = useState(() => suggestedFormat(sources[0]?.catalog));
  const [entity, setEntity] = useState("");
  const [operation, setOperation] = useState("");
  const source = sources.find(s => s.table === table) ?? sources[0];
  if (!source) return <p>{native
    ? "No eligible CDC table. Check the capture job, VIEW DEFINITION and SELECT access. Use one capture instance with a single integer primary key, a numeric value and no row or masking policies."
    : "No eligible table found. Choose a connection with an integer key and a separate numeric column."}</p>;
  const cursor = key || source.keys[0];
  const log = mode === "log";
  const entities = source.keys.filter(v => v !== cursor);
  const identity = entities.includes(entity) ? entity : entities[0];
  const values = source.measures.filter(v => v !== cursor && (!log || v !== identity));
  const amount = values.includes(measure) ? measure : values[0];
  const op = source.operations.includes(operation) ? operation : source.operations[0];
  const eligible = !log || Boolean(identity && amount && op);
  return <section className="grid gap-4">
    <h2 className="text-lg font-semibold">New pipeline</h2>
    <div className="grid gap-2">
      <span>{native || files ? "Ingestion mode" : "Can existing rows change or disappear?"}</span>
      <SelectField aria-label="Ingestion mode" disabled={busy || files} value={mode} onChange={e => { setMode(e.target.value as Mode); confirmImmutable(false); }}>
        {Object.entries(modes).filter(([id]) => files ? id === "snapshot" : native === (id === "sqlserver")).map(([id, title]) => <option key={id} value={id}>{native || files ? title :
          id === "append" ? "No · Append only" : id === "snapshot" ? "Yes · Snapshot CDC" : "I have a change log · Change log CDC"}</option>)}
      </SelectField>
      {mode === "append" && <label className="flex gap-2">
        <input type="checkbox" disabled={busy} checked={immutable} onChange={e => confirmImmutable(e.target.checked)} />
        Existing rows are never edited or removed
      </label>}
      <p style={muted}>{native
        ? "Preview · Start with up to 10,000 current rows. Replay changes from " + source.capture + " before saving the first total. Later batches keep transactions together."
        : log
        ? "Use an immutable event log with increasing, unique integer offsets. Insert and update replace the entity value. Delete removes it, even with a null value. Use I, U, D, insert, update, delete or a boolean delete flag."
        : mode === "snapshot"
          ? "Each batch compares the whole table (up to 10,000 rows) by unique integer key. Missing keys count as deletes. Changes between reads may be missed."
          : "Choose a unique, non-null integer key. New keys must exceed every earlier key. Gaps are fine. For edits or deletes choose CDC."}</p>
    </div>
    <div className="grid gap-4" style={grid}>
      <label className="grid gap-2">Pipeline name
        <Input disabled={busy} maxLength={80} value={name} onChange={e => setName(e.target.value)} placeholder="Name this total" />
      </label>
      <Pick label="Table" disabled={busy} value={source.table} choices={sources.map(s => s.table)}
        change={v => { setTable(v); confirmImmutable(false); setKey(""); setMeasure(""); setEntity(""); setOperation(""); }} />
      {engine === "trino" && <label className="grid gap-2">Table format
        <SelectField aria-label="Table format" disabled={busy} value={format} onChange={e => setFormat(e.target.value)}>
          {!format && <option value="" disabled>Choose format</option>}
          <option value="delta">Delta Lake</option><option value="iceberg">Apache Iceberg</option>
        </SelectField>
      </label>}
      <Pick label={native ? "Captured primary key" : log ? "Event offset" : mode === "snapshot" ? "Row key" : "Incremental key"}
        disabled={busy} value={cursor} choices={source.keys} change={v => { setKey(v); setMeasure(""); }} />
      {log && identity && <Pick label="Entity key" disabled={busy} value={identity} choices={entities} change={setEntity} />}
      {log && op && <Pick label="Operation" disabled={busy} value={op} choices={source.operations} change={setOperation} />}
      {amount && <Pick label="Value to sum" disabled={busy} value={amount} choices={values} change={setMeasure} />}
    </div>
    {files && <SchemaImpact key={source.table} conn={conn} table={source.table} />}
    {!eligible && <p role="alert">Choose a log with two integer keys, a separate numeric value and a text or boolean operation.</p>}
    <div><Button disabled={busy || !name.trim() || (mode === "append" && !immutable) || !eligible || (engine === "trino" && !format)} onClick={() => save({
      name: name.trim(), table: source.table, key: cursor, measure: amount, mode,
      ...(native && { capture: source.capture }),
      ...(engine === "trino" && { format }),
      ...(log && { entity: identity, operation: op }),
    })}>Create pipeline</Button></div>
  </section>;
}

export function IncrementalPipeline({ conn, busy, setBusy, engine }: {
  conn: string; busy: boolean; setBusy: (busy: boolean) => void; engine?: string;
}) {
  const url = getApiBase() + "/pipelines/" + encodeURIComponent(conn);
  const [list, setList] = useState<Pipeline[]>([]);
  const [sources, setSources] = useState<Source[]>();
  const [current, setCurrent] = useState<Detail>();
  const [older, setOlder] = useState<Attempt[]>();
  const [size, setSize] = useState("100");
  const [minutes, setMinutes] = useState("5");
  const [stream, setStream] = useState(false);
  const [seconds, setSeconds] = useState("5");
  const [retries, setRetries] = useState("2");
  const [pollError, setPollError] = useState("");
  const [limit, setLimit] = useState("");
  const [draft, setDraft] = useState<{
    id: string; size: string; limit: string; minutes: string; seconds: string; stream: boolean; retries: string;
  }>();
  const [error, setError] = useState("");
  const [delivery, setDelivery] = useState("");
  const [running, setRunning] = useState(false);
  const [preview, setPreview] = useState<{ revision: number; rows: string[][] }>();
  const [values, setValues] = useState<{ revision: number; rows: string[][] }>();
  const stop = useRef(false);
  const mounted = useRef(false);

  function show(p: Detail) {
    setDelivery("");
    setCurrent(p);
    setOlder(undefined);
    setPollError("");
    setMinutes(String(p.automation.minutes));
    setStream(Boolean(p.automation.poll_seconds));
    setSeconds(String(p.automation.poll_seconds ?? 5));
    setRetries(String(p.automation.retries));
    setSize(String(p.automation.size ?? p.size));
    setLimit((p.automation.generation ? p.automation.ceiling : p.ceiling) ?? "");
    setPreview(undefined);
    setValues(undefined);
    setSources(undefined);
  }

  function deny(message: string) {
    setDraft(undefined);
    setCurrent(undefined);
    setSources(undefined);
    setList([]);
    setPreview(undefined);
    setOlder(undefined);
    setError(message);
  }

  async function work(fn: () => Promise<void>) {
    setBusy(true);
    setError("");
    try { await fn(); }
    catch (e) {
      if (e instanceof AccessDenied) deny(e.message);
      else setError(e instanceof Error ? e.message : "Refresh to check the saved checkpoint.");
    }
    finally { if (mounted.current) setBusy(false); }
  }

  function rememberPipeline(id: string) {
    if (!mounted.current) return;
    const link = new URL(window.location.href);
    if (link.pathname.replace(/\/$/, "") !== "/pipelines") return;
    if (id) link.searchParams.set("pipeline", id);
    else link.searchParams.delete("pipeline");
    window.history.replaceState(null, "", link);
  }

  async function open(id: string, refresh = false) {
    if (!refresh) setDraft(undefined);
    if (id) {
      const next = await request<Detail>(url + "/" + id);
      // Keep local inputs separate from the new checkpoint. Never replay a stale run.
      if (refresh && current?.id === id && !current.automation.enabled &&
          (current.revision !== next.revision || current.automation.generation !== next.automation.generation)) {
        setDraft({ id, size, limit, minutes, seconds, stream, retries });
      }
      show(next);
    }
    else {
      const options = await request<Source[]>(url + "/sources");
      setCurrent(undefined);
      setSources(options);
      setPreview(undefined);
    }
    rememberPipeline(id);
  }

  const loadPipelines = useEffectEvent(() => {
    void work(async () => {
      const saved = await request<Pipeline[]>(url);
      if (!mounted.current) return;
      setList(saved);
      const requested = new URLSearchParams(window.location.search).get("pipeline");
      if (requested && !saved.some(p => p.id === requested)) {
        setError("This pipeline is no longer available. Choose a pipeline to review.");
        return;
      }
      await open(requested || saved[0]?.id || "");
    });
  });

  useEffect(() => {
    mounted.current = true;
    stop.current = false;
    const timer = window.setTimeout(() => loadPipelines(), 0);
    return () => { window.clearTimeout(timer); mounted.current = false; stop.current = true; };
  }, [url]);

  const auto = current?.automation;
  const output = auto?.last_output;
  const active = auto?.enabled;
  const id = current?.id;
  useEffect(() => {
    if (!active || !id || busy) return;
    let live = true;
    let timer: number;
    async function read() {
      try {
        const next = await request<Detail>(url + "/" + id);
        if (live) {
          setPollError("");
          if (next.automation.enabled) setCurrent(next);
          else show(next);
        }
      } catch (e) {
        if (live && e instanceof AccessDenied) deny(e.message);
        else if (live) setPollError("Progress may be stale. Retrying… " + (e as Error).message);
      } finally {
        if (live) timer = window.setTimeout(read, 1200);
      }
    }
    timer = window.setTimeout(read, 900);
    return () => { live = false; window.clearTimeout(timer); };
  }, [active, id, url, busy]);

  function automate(action: "start" | "pause") {
    if (!current || !auto) return;
    const config = action === "start"
      ? { revision: current.revision, size: Number(size), ceiling: limit || null,
          minutes: stream ? 5 : Number(minutes), poll_seconds: stream ? Number(seconds) : null, retries: Number(retries) }
      : {};
    void work(async () => show(await request<Detail>(url + "/" + current.id + "/" + action, {
      ...config, generation: auto.generation,
    })));
  }

  const [acknowledged, setAcknowledged] = useState("");
  async function run(max: number, reconcile = false) {
    if (!current) return;
    let p = current;
    stop.current = false;
    setRunning(true);
    setOlder(undefined);
    setPreview(undefined);
    try {
      for (let i = 0; i < max && !stop.current; i++) {
        const { receipt, ...next } = await request<Result>(url + "/" + p.id + (reconcile ? "/reconcile" : "/step"), {
          revision: p.revision, size: Number(size), ceiling: limit || null,
          ...(reconcile ? { acknowledge_gap: true } : {}),
        });
        p = { ...next, history: [receipt, ...p.history].slice(0, 10) };
        setCurrent(p);
        if (p.status !== "In progress" || p.handover === "waiting" || reconcile) break;
      }
    } finally { setRunning(false); }
  }

  const history = older ?? current?.history ?? [];
  const last = history[history.length - 1]?.revision ?? 0;
  function pageHistory(end: number) {
    if (!current) return;
    const active = current;
    void work(async () => {
      const next = await request<Detail>(url + "/" + active.id + "?through=" + end);
      if (next.revision !== active.revision) {
        show(next);
        setError("Another tab changed this pipeline. Showing the latest attempts.");
        return;
      }
      setOlder(next.history);
      setPreview(undefined);
    });
  }

  const valid = Number.isInteger(Number(size)) && Number(size) >= 1 && Number(size) <= 500 &&
    (!limit || (Number.isFinite(Number(limit)) && Number(limit) >= 0));
  const interval = Number(stream ? seconds : minutes);
  const intervalValid = Number.isInteger(interval) && (stream ? interval >= 2 && interval <= 59 : interval >= 1 && interval <= 1440);
  const retriesValid = retries !== "" && Number.isInteger(Number(retries)) && Number(retries) >= 0 && Number(retries) <= 5;
  const snapshot = current?.mode === "snapshot";
  const log = current?.mode === "log";
  const native = current?.mode === "sqlserver";
  const changes = native || log || snapshot;
  const gap = native && current?.reconciliation_required;
  const reviewKey = current ? [conn, current.id, current.revision].join("/") : "";
  const staging = native && (current?.handover === "waiting" || current?.handover === "replaying");
  function loadValues(after = "") {
    if (!current) return;
    const revision = current.revision;
    setValues(undefined);
    void work(async () => setValues({ revision, rows: await request<string[][]>(
      url + "/" + current.id + "/values?revision=" + revision + "&after=" + encodeURIComponent(after),
    ) }));
  }
  const retrying = active && auto?.error && auto.tries && auto.due;
  // A successful idle poll advances the clock without writing a batch receipt.
  // Compare with the latest receipt even while the user browses older attempts.
  const latest = current?.history[0];
  const idleCheck = current?.status === "Caught up" && !auto?.error && auto?.checked && latest
    && Date.parse(auto.checked) > Date.parse(latest.updated);

  return <>
    <div className="flex items-end gap-3 flex-wrap">
      {list.length > 0 && <div className="grid gap-2 flex-1">
        <span>Saved pipeline</span>
        <SelectField aria-label="Saved pipeline" value={current?.id ?? ""} onChange={e => void work(() => open(e.target.value))} disabled={busy}>
          <option value="">New pipeline</option>
          {list.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
        </SelectField>
      </div>}
      {current && <Button variant="secondary" disabled={busy} onClick={() => void work(() => open(""))}>New pipeline</Button>}
      <Button variant="ghost" disabled={busy} onClick={() => void work(async () => {
        const all = await request<Pipeline[]>(url);
        setList(all);
        await open(current?.id ?? all[0]?.id ?? "", true);
      })}>Refresh</Button>
      {busy && <span role="status">{running ? "Processing batch…" : "Loading…"}</span>}
    </div>
    {error && <p role="alert">{error}</p>}
    {active && pollError && <p role="alert">{pollError}</p>}
    {sources && <Setup conn={conn} sources={sources} engine={engine} busy={busy} save={body => void work(async () => {
      const created = await request<Pipeline & { automation: Automation }>(url, body);
      setList([created, ...list]);
      show({ ...created, history: [] });
      rememberPipeline(created.id);
    })} />}
    {current && auto && <>
      <section className="grid gap-4" aria-label="Progress">
        <div className="flex items-center justify-between gap-3 flex-wrap">
          <div>
            <h2 className="text-lg font-semibold">{current.table} · {current.measure} by {current.entity ?? current.key}</h2>
            <p style={muted}>{modes[current.mode]}{log && ` · Offset ${current.key} · Operation ${current.operation}`}
              {current.format && (current.format === "delta" ? " · Trino · Delta Lake" : " · Trino · Apache Iceberg")}
              {native && " · " + current.capture + " · Preview"}
              {native && current.snapshot_lsn && " · Snapshot through " + current.snapshot_lsn}</p>
          </div>
          <a href={"/?" + new URLSearchParams({tab:"schedules",from:"pipelines",conn,id:current.id})}>Review refresh schedule</a>
          <strong role="status">{retrying ? "Retry scheduled" : current.status}</strong>
        </div>
        {staging && <p role="status">{current.handover === "waiting"
          ? "Snapshot saved privately. Waiting for SQL Server capture to pass the snapshot time."
          : "Replaying changes made during the snapshot."} {!active && "Run the next batch to check progress."}</p>}
        <Progress aria-label="Rows committed" value={current.target === null ? null : current.processed} max={current.target || 1} />
        <dl className="grid gap-4" style={grid}>
          {[
            [changes ? "Changes applied" : "Rows saved", formatCount(current.processed) + (current.target === null ? "" : " / " + formatCount(current.target))],
            [native ? "Committed LSN" : "Checkpoint", snapshot ? "Batch " + formatCount(current.batches) : current.cursor ?? "Before first row"],
            ...(snapshot ? [] : [[native ? "Capture high LSN" : "Upper key", current.upper ?? "—"]]),
            ["Batches saved", formatCount(current.batches)],
            [current.error ? "Last checkpoint · refresh blocked" : staging ? "Last saved total" : current.status === "In progress" ? "Partial total" : "Running total",
              native && !current.cursor ? "—" : current.total],
            ...(current.status !== "Caught up" && current.reconciled_total != null && current.reconciled_total !== current.total
              ? [["Last complete total", current.reconciled_total]] : []),
            ...(changes ? [
              ["Live keys", formatCount(current.live)], ["Inserts", formatCount(current.inserted)],
              ["Updates", formatCount(current.updated_rows)], ["Deletes", formatCount(current.deleted)],
            ] : []),
          ].map(([label, value]) => <div key={label} style={{ overflowWrap: "anywhere" }}>
            <dt style={muted}>{label}</dt><dd className="font-semibold mt-1">{value}</dd>
          </div>)}
        </dl>
        {!active && current.error && <div role="alert" style={{ borderLeft: "3px solid var(--red-9)", paddingLeft: 12 }}>
          <strong>Batch held · Checkpoint unchanged</strong><p>{current.error}</p>
        </div>}
        {gap && !active && <section className="grid gap-2" aria-label="Reconcile SQL Server">
          <strong>Reconcile current values{current.snapshot_owner && " · " + current.snapshot_owner}</strong>
          <p>The previous output stays available until the new snapshot is verified. Changes missing from the log cannot be recovered.</p>
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={acknowledged === reviewKey} disabled={busy}
              onChange={event => setAcknowledged(event.target.checked ? reviewKey : "")} />
            I accept the gap in history
          </label>
          <div><Button disabled={busy || !valid || acknowledged !== reviewKey}
            onClick={() => void work(() => run(1, true))}>Reconcile from snapshot</Button></div>
        </section>}
        <div className="flex flex-wrap items-center gap-3" aria-live="polite">
          <strong>{active ? (stream ? "Streaming" : "Automation on") : auto.generation ? "Automation paused" : "Manual"}</strong>
          {!auto.available && <span>Scheduler offline. Automatic processing needs a running server clock.</span>}
          {active && auto.available && <span style={muted}>{retrying
            ? `Retry ${auto.tries} of ${auto.retries} at ${pipelineTime(retrying * 1000)} · ${auto.error}`
            : auto.tries
            ? (auto.tries > 1 ? "Retrying from checkpoint" : "Reading batch")
            : current.status === "Caught up" && auto.due
              ? <time dateTime={new Date(auto.due * 1000).toISOString()}>Next check at {pipelineTime(auto.due * 1000)}</time>
              : "Next batch queued"}</span>}
          {auto.checked && <span style={muted}>
            <time dateTime={auto.checked}>Last check · {pipelineTime(auto.checked)}</time>
            {idleCheck && (changes ? " · No changes" : " · No new rows")}
          </span>}
          {active && <Button variant="secondary" disabled={busy} onClick={() => automate("pause")}>Pause automation</Button>}
        </div>
        <div role="group" aria-label="Last output" className="grid gap-1">
          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <strong>Last output</strong>
            {output ? <>
              <time dateTime={output.updated}>{pipelineTime(output.updated)}</time>
              <span>{runLabel(output)}</span>
              <span>Revision {formatCount(output.revision)}</span>
              <span>Attempt {formatCount(output.attempt)}</span>
              <span className="break-all">{snapshot ? "Last key" : native ? "Committed LSN" : "Cursor"} {output.cursor ?? "unknown"}</span>
            </> : <span>{current.batches ? "Receipt unavailable" : "No rows saved yet"}</span>}
          </div>
          {output && <p style={muted}>
            {current.error || auto.error ? "Refresh blocked. The previous output is still saved. "
              : current.status === "In progress" ? "Partial output. " : ""}
            Downstream freshness outside this pipeline is unverified.
          </p>}
        </div>
        {auto.error && auto.error !== current.error && <p role="alert">{auto.error}</p>}
        {draft?.id === current.id && <div className="flex flex-wrap items-center gap-2">
          <span style={muted}>Pipeline changed. Your previous inputs are available in this tab.</span>
          <Button variant="secondary" disabled={busy || active} onClick={() => {
            setSize(draft.size);
            setLimit(draft.limit);
            setMinutes(draft.minutes);
            setSeconds(draft.seconds);
            setStream(draft.stream);
            setRetries(draft.retries);
            setDraft(undefined);
          }}>Restore my inputs</Button>
          <Button variant="ghost" disabled={busy} onClick={() => setDraft(undefined)}>Dismiss</Button>
        </div>}
        <div className="flex flex-wrap items-end gap-3">
          <label className="grid gap-2">{native ? "Change images per batch" : "Rows per batch"}
            <Input disabled={busy || active} type="number" min="1" max="500" value={size} onChange={e => setSize(e.target.value)} />
          </label>
          <label className="grid gap-2">Maximum absolute value
            <Input disabled={busy || active} type="number" min="0" step="any" value={limit} placeholder="No limit" onChange={e => setLimit(e.target.value)} />
          </label>
          <div className="grid gap-2">
            <span>Automation mode</span>
            <SelectField aria-label="Automation mode" disabled={busy || active} value={stream ? "stream" : "scheduled"}
              onChange={e => setStream(e.target.value === "stream")}>
              <option value="scheduled">Scheduled</option>
              <option value="stream">Continuous stream</option>
            </SelectField>
          </div>
          {stream ? <label className="grid gap-2">Poll interval (seconds)
            <Input type="number" min="2" max="59" disabled={busy || active} value={seconds}
              onChange={e => setSeconds(e.target.value)} />
          </label> : <label className="grid gap-2">Check for new rows (minutes)
            <Input type="number" min="1" max="1440" disabled={busy || active} value={minutes}
              onChange={e => setMinutes(e.target.value)} />
          </label>}
          <label className="grid gap-2">Automatic retries
            <Input type="number" min="0" max="5" disabled={busy || active} value={retries}
              onChange={e => setRetries(e.target.value)} />
          </label>
          {!gap && !active && !running && <Button disabled={busy || !auto.available || !valid || !intervalValid || !retriesValid}
            onClick={() => automate("start")}>
            {stream ? (auto.generation ? "Resume stream" : "Start stream") : auto.generation ? "Resume automation" : "Start automation"}
          </Button>}
        </div>
        <p style={muted}>The server keeps processing with this page closed and polls at the selected interval once caught up.
          {" "}{Number(retries) > 0
            ? "Connection failures, timeouts and interruptions retry from the checkpoint after 5 seconds, doubling the wait each time."
            : "Automatic retries are off."} Data and permission errors pause processing.</p>
        {!active && !gap && <div className="flex flex-wrap items-end gap-3">
          {running ? <Button variant="secondary" onClick={() => { stop.current = true; }}>Stop after batch</Button> : <>
            <Button variant="secondary" disabled={busy || !valid} onClick={() => void work(() => run(1))}>
              {current.error ? "Retry batch" : current.status === "Caught up" ? (changes ? "Check for changes" : "Check for new rows") : "Run next batch"}
            </Button>
            <Button variant="secondary" disabled={busy || !valid} onClick={() => void work(() => run(10))}>Run up to 10 batches</Button>
          </>}
        </div>}
        {!active && auto.checked && <details>
          <summary className="cursor-pointer">Delivery recovery</summary>
          <p style={muted}>Check notification retries against an offline local destination. No configured channel receives a message.</p>
          <Button variant="secondary" disabled={busy} onClick={() => void work(async () => {
            setDelivery("");
            const report = await request<{ refused: number[]; revision: number }>(url + "/" + current.id + "/delivery-check", {});
            setDelivery("Attempt " + report.revision + " · " + report.refused.map(n => n === 1 ? "Send failed" : "Retry " + (n - 1) + " failed").join(" · ") + " · No delivery");
          })}>Rehearse missed delivery</Button>
          {delivery && <p role="status">{delivery}</p>}
        </details>}
        {!intervalValid && <p role="alert">{stream ? "Choose 2–59 whole seconds." : "Choose a whole number of minutes from 1 to 1,440."}</p>}
        {!retriesValid && <p role="alert">Choose 0–5 automatic retries.</p>}
        {!valid && <p role="alert">Choose 1–500 rows and a non-negative limit or leave the limit blank.</p>}
      </section>
    {changes && !active && current.revision > 0 && <section className="grid gap-2">
      <div className="flex gap-2 items-center flex-wrap">
        <Button variant="secondary" disabled={busy} onClick={() => loadValues()}>View materialized values</Button>
        {values?.revision === current.revision && <>
          {values.rows.length > 100 && <Button variant="secondary" disabled={busy} onClick={() => loadValues(values.rows[99][0])}>Next 100</Button>}
          <Button variant="ghost" disabled={busy} onClick={() => setValues(undefined)}>Close values</Button>
        </>}
      </div>
      {values?.revision === current.revision && <div style={{ maxHeight: 280, overflow: "auto" }}>
        <p style={muted}>Materialized values at revision {formatCount(values.revision)}
          {output && output.revision !== values.revision && ` · Last changed at revision ${formatCount(output.revision)}`}</p>
        {!values.rows.length ? <p>No live keys at this checkpoint.</p> : <Table>
          <TableHeader><TableRow><TableHead>{current.entity ?? current.key}</TableHead><TableHead>{current.measure}</TableHead></TableRow></TableHeader>
          <TableBody>{values.rows.slice(0, 100).map(([key, value]) => <TableRow key={key}><TableCell>{key}</TableCell><TableCell>{value}</TableCell></TableRow>)}</TableBody>
        </Table>}
      </div>}
    </section>}
    {preview && <section className="grid gap-2">
        <div className="flex items-center justify-between">
          <h2 className="font-semibold">Saved output · Revision {formatCount(preview.revision)}</h2>
          <Button variant="ghost" onClick={() => setPreview(undefined)}>Close output</Button>
        </div>
        <div style={{ maxHeight: 240, overflow: "auto" }}>
          <Table><TableHeader><TableRow><TableHead>{native ? "LSN and sequence" : current.key}</TableHead>
            {(log || native) && <TableHead>{current.entity ?? current.key}</TableHead>}
            {changes && <TableHead>Action</TableHead>}
            <TableHead>{current.measure}</TableHead><TableHead>Running total</TableHead></TableRow></TableHeader>
            <TableBody>{preview.rows.map(([key, amount, total, entity, action]) => <TableRow key={key}>
              <TableCell>{key}</TableCell>
              {(log || native) && <TableCell>{entity}</TableCell>}
              {changes && <TableCell>{action}</TableCell>}
              <TableCell>{amount || "—"}</TableCell><TableCell>{total}</TableCell>
            </TableRow>)}</TableBody>
          </Table>
        </div>
      </section>}
      <section className="grid gap-2">
        <div className="flex items-center gap-2">
          <h2 className="font-semibold flex-1">Attempt history</h2>
          {idleCheck && <span style={muted}>Idle checks update the clock without adding an attempt.</span>}
          {older && <Button variant="ghost" disabled={busy} onClick={() => {
            setOlder(undefined);
            setPreview(undefined);
          }}>Latest</Button>}
          {older && history[0]?.revision + 10 < current.revision &&
            <Button variant="ghost" disabled={busy} onClick={() => pageHistory(history[0].revision + 10)}>Newer</Button>}
          {last > 1 && <Button variant="ghost" disabled={busy} onClick={() => pageHistory(last - 1)}>Older</Button>}
        </div>
        {!current.history.length ? <p style={muted}>{snapshot ? "Run the first batch to start comparing rows." : "Run the first batch to capture the upper key."}</p> :
          <Table><TableHeader><TableRow>
            {["Revision", "Time", "Saved", snapshot ? "First / last key" : "Key range", "Value limit", "Result"].map(v => <TableHead key={v}>{v}</TableHead>)}
          </TableRow></TableHeader>
            <TableBody>{history.map(a => <TableRow key={a.revision}>
              <TableCell>{formatCount(a.revision)} · {runLabel(a)} · Attempt {formatCount(a.attempt)}</TableCell><TableCell>{pipelineTime(a.updated)}</TableCell>
              <TableCell>{a.handover === "complete" ? formatCount(a.count) + " · Snapshot" : a.count + " / " + a.size}</TableCell><TableCell>{a.first === null ? "—" : a.first + " – " + a.cursor}</TableCell>
              <TableCell>{a.ceiling ?? "None"}</TableCell>
              <TableCell>{a.handover === "complete" && <span>Owner · {a.snapshot_owner} · {formatCount(a.replayed ?? 0)} changes replayed </span>}
              {a.error ? a.error + (a.retry_in ? ` Retry scheduled in ${a.retry_in}s.` : "") : a.handover === "waiting" ? "Waiting for capture" : a.handover === "replaying" ? "Replaying changes"
              : (a.count === 0 ? (changes ? "No changes" : "No new rows") :
                <Button variant="ghost" disabled={busy} onClick={() => void work(async () => setPreview({
                  revision: a.revision, rows: await request<string[][]>(url + "/" + current.id + "/output/" + a.revision),
                }))}>View rows</Button>)}</TableCell>
            </TableRow>)}</TableBody>
          </Table>}
      </section>
    </>}
  </>;
}
