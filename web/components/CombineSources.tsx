"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { getSchemaRich, type Connection, type SchemaTable } from "@/lib/api";
import { getApiBase } from "@/lib/config";
import { formatCount, formatTimestampWithOffset, pct } from "@/lib/format";

type Side = { connection_id: string; table: string; key: string; field: string };
type Stage = "estimate" | "check" | "sum";
type Report = {
  checked_version?: string;
  rows: number[]; transfer_rows: number; allowed: boolean; reason?: string;
  matched?: number; unmatched?: number; duplicate_keys?: number; ambiguous?: number;
  groups: [string, string][]; sources: { read_at: string }[];
};
const blank: Side = { connection_id: "", table: "", key: "", field: "" };

function SidePicker({ facts, value, options, onChange }: {
  facts?: boolean; value: Side; options: Connection[]; onChange: (s: Side) => void;
}) {
  const [tables, setTables] = useState<SchemaTable[]>([]);
  const [status, setStatus] = useState("");
  useEffect(() => {
    let active = true;
    setTables([]);
    setStatus("");
    if (value.connection_id) {
      setStatus("Reading tables…");
      getSchemaRich(value.connection_id).then(schema => {
        if (!active) return;
        setTables(schema.tables);
        setStatus(schema.tables.length ? "" : "No visible tables.");
      }).catch(() => { if (active) setStatus("Could not load tables. Check access in Catalog."); });
    }
    return () => { active = false; };
  }, [value.connection_id]);
  const columns = tables.find(t => t.name === value.table)?.columns ?? [];
  const name = facts ? "Input" : "Lookup";
  return <div className="flex min-w-0 flex-col gap-2">
    <strong style={{ fontSize: 14 }}>{facts ? "Rows to sum" : "One label per key"}</strong>
    <span className="text-[var(--t3)]">Source</span>
    <SelectField aria-label={name + " source"} value={value.connection_id}
      onChange={e => onChange({ ...blank, connection_id: e.target.value })}>
      <option value="">Choose source</option>
      {options.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
    </SelectField>
    {status && <span role="status">{status}</span>}
    <span className="text-[var(--t3)]">Table</span>
    <SelectField aria-label={name + " table"} value={value.table} disabled={!tables.length}
      onChange={e => onChange({ ...blank, connection_id: value.connection_id, table: e.target.value })}>
      <option value="">Choose table</option>
      {tables.map(t => <option key={JSON.stringify([value.connection_id, t.name])} value={t.name}>{t.name}</option>)}
    </SelectField>
    <span className="text-[var(--t3)]">Match on</span>
    <SelectField aria-label={name + " key"} value={value.key} disabled={!columns.length}
      onChange={e => onChange({ ...value, key: e.target.value, field: "" })}>
      <option value="">Match on…</option>
      {columns.map(c => <option key={JSON.stringify([value.connection_id, value.table, c.name])} value={c.name}>{c.name}</option>)}
    </SelectField>
    <span className="text-[var(--t3)]">{facts ? "Sum" : "Group by"}</span>
    <SelectField aria-label={facts ? "Amount" : "Group by"} value={value.field} disabled={!value.key}
      onChange={e => onChange({ ...value, field: e.target.value })}>
      <option value="">{facts ? "Sum…" : "Group by…"}</option>
      {columns.filter(c => c.name !== value.key).map(c => <option key={JSON.stringify([value.connection_id, value.table, c.name])} value={c.name}>{c.name}</option>)}
    </SelectField>
  </div>;
}

export default function CombineSources({ connections }: { connections: Connection[] }) {
  const [facts, setFacts] = useState(blank);
  const [lookup, setLookup] = useState(blank);
  const [budget, setBudget] = useState("10000");
  const [report, setReport] = useState<Report>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const choices = connections.filter(c => ["duckdb", "postgres", "local_upload"].includes(c.conn_type));
  const valid = [facts, lookup].every(side => side.field && choices.some(c => c.id === side.connection_id))
    && Number.isInteger(+budget) && +budget > 0 && +budget <= 50000;
  const reset = () => { setReport(undefined); setError(""); };
  const run = async (stage: Stage) => {
    reset();
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    if (stage === "sum") {
      if (!report?.checked_version) {
        setError("The match check has no version. Estimate rows and check matches again.");
        return;
      }
      headers["If-Match"] = report.checked_version;
    }
    setBusy(true);
    try {
      const res = await fetch(getApiBase() + "/query/combine", {
        method: "POST", headers,
        body: JSON.stringify({ facts, lookup, max_rows: +budget, stage }),
      });
      const data = await res.json();
      if (!res.ok) {
        setError(typeof data.detail === "string" ? data.detail : res.status === 402
          ? "Combining sources requires federation access." : "Check access and choose simple table and field names.");
      } else setReport(data);
    } catch { setError("The sources could not be checked. Try again."); }
    finally { setBusy(false); }
  };
  return <section className="flex max-w-3xl flex-col gap-4 aug-fs-sm">
    <h2 className="font-semibold" style={{fontSize: 18}}>Combine existing sources</h2>
    <p>Match a text or integer key across two sources. Each input row needs exactly one lookup match. Only rows you can access are included.</p>
    {choices.length < 2 ? <p>Add two sources first. This preview supports DuckDB, workspace files and PostgreSQL.</p> :
      <fieldset disabled={busy} className="flex min-w-0 flex-col gap-3">
        <div className="grid gap-4" style={{ gridTemplateColumns: "repeat(auto-fit,minmax(min(210px,100%),1fr))" }}>
          <SidePicker facts value={facts} options={choices.filter(c => c.id !== lookup.connection_id)}
            onChange={v => { reset(); setFacts(v); }} />
          <SidePicker value={lookup} options={choices.filter(c => c.id !== facts.connection_id)}
            onChange={v => { reset(); setLookup(v); }} />
        </div>
        <label className="flex flex-wrap items-center gap-2">Row limit across both sources
          <Input aria-label="Row limit across both sources" type="number" min={1} max={50000} value={budget}
            style={{ width: 120 }} onChange={e => { reset(); setBudget(e.target.value); }} />
        </label>
        <p>Estimates use row counts. Checking matches and calculating totals each read the two selected columns from both sources into Pramanyx memory. The join runs locally.</p>
        {(!report || !report.allowed) && <div><Button type="button" size="sm" disabled={!valid || busy} onClick={() => run("estimate")}>
          {busy ? "Working…" : "Estimate rows"}</Button></div>}
      </fieldset>}
    {error && <p role="alert">{error}</p>}
    {valid && report && <div className="flex flex-col gap-2" aria-live="polite">
      <strong>{formatCount(report.transfer_rows)} rows · {formatCount(report.rows[0])} input · {formatCount(report.rows[1])} lookup</strong>
      {report.matched != null && <p>{formatCount(report.matched)} of {formatCount(report.rows[0])} matched once{report.rows[0] > 0 && ` (${pct(report.matched / report.rows[0], 1)})`}
        {report.matched !== report.rows[0] && <> · {formatCount(report.unmatched)} unmatched · {formatCount(report.ambiguous)} ambiguous</>}
        {!!report.duplicate_keys && <> · {formatCount(report.duplicate_keys)} duplicate lookup {report.duplicate_keys === 1 ? "key" : "keys"}</>}</p>}
      {report.sources.length === 2 && <p>Best effort · Input read {formatTimestampWithOffset(report.sources[0].read_at)} · Lookup read {formatTimestampWithOffset(report.sources[1].read_at)}</p>}
      {!report.allowed ? <p role="alert">{report.reason} Totals withheld.</p> : report.groups.length ?
        <div className="max-h-80 overflow-auto"><Table><TableHeader><TableRow><TableHead>{lookup.field}</TableHead><TableHead>Sum of {facts.field}</TableHead></TableRow></TableHeader>
          <TableBody>{report.groups.map(([key, total]) => <TableRow key={key}><TableCell>{key}</TableCell><TableCell>{total}</TableCell></TableRow>)}</TableBody></Table></div> :
        <div><Button type="button" size="sm" onClick={() => run(report.matched == null ? "check" : "sum")}>
          {report.matched == null ? "Check matches" : "Calculate totals"}</Button></div>}
    </div>}
  </section>;
}
