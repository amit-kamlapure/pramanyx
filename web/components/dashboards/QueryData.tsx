"use client";

/**
 * A canvas's named query in its Data tab (2026-12-03, the user of Pricing What-if: "I don't see any SQL that backs the App…
 * How else is the user getting to see the data in the app if there are no SQL queries that back it?"). Every view of the
 * canvas reads one of these, not a dataset, so the Data tab holds them beside its datasets: what each asks, set up in the
 * one editor a query has, the SQL the platform compiles it to and runs, and the rows it returns — asked with each value
 * it reads as the canvas starts, as a reader first sees it.
 */
import { useEffect, useMemo, useState } from "react";

import { CanvasQuerySetup, queryWords } from "@/components/dashboards/CanvasQueries";
import { askedArgs } from "@/components/dashboards/QueryViewPiece";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { Segmented } from "@/components/ui/segmented";
import { SqlResultTable } from "@/components/AugTable";
import { appCall } from "@/lib/api";
import { SqlEditorPane } from "@/components/query/editor/SqlEditorPane";
import { cmDialect } from "@/lib/query/dialect";
import { formatSql } from "@/lib/query/format";
import type { DashboardQueryDef } from "@/lib/dashboards/catalog";
import type { DashboardSpec } from "@/lib/dashboards/edit";
import { formatCount, formatSeconds } from "@/lib/format";

interface Read { sql: string; dialect: string; columns: string[]; rows: unknown[][]; units: Record<string, string>; truncated: boolean; said: string[]; took: number | null }

/** Each value a query reads, as the canvas starts: the author's own start, or nothing (a reader's selection). */
const startOf = (spec: DashboardSpec) => (name: string): unknown => spec.values?.[name]?.value ?? null;

/** What a query returns, and the SQL it ran, read once per setup. */
function useQueryRead(connectionId: string, spec: DashboardSpec, def: DashboardQueryDef | null):
  { read: Read | null; problem: string; running: boolean; waiting: string[] } {
  const asked = def ? askedArgs(def, startOf(spec), []) : null;
  const key = def && asked?.args ? JSON.stringify([connectionId, def.op, asked.args]) : "";
  const [got, setGot] = useState<{ key: string; read: Read | null; problem: string } | null>(null);
  useEffect(() => {
    if (!key) return;
    let alive = true;
    const [conn, op, args] = JSON.parse(key) as [string, string, unknown];
    appCall(conn, op, args).then(out => {
      if (!alive) return;
      if (!out.ok) { setGot({ key, read: null, problem: out.error ?? "The query was refused." }); return; }
      const r = (out.result ?? {}) as { sql?: string; dialect?: string; columns?: string[]; rows?: unknown[][]; truncated?: boolean; said?: unknown;
        units?: Record<string, string>; completeness?: { took_ms?: number } };
      // laid out one clause a line, as the SQL editor's Format lays it out, in the connection's own dialect (2026-12-03, the
      // user: "Can this be formatted for a human to read")
      const sql = String(r.sql ?? "");
      setGot({ key, problem: "", read: { sql: sql ? formatSql(sql, { dialect: r.dialect ?? null }) : "", dialect: String(r.dialect ?? ""), columns: r.columns ?? [], rows: r.rows ?? [], units: r.units ?? {}, truncated: !!r.truncated,
        said: Array.isArray(r.said) ? r.said.map(String) : [], took: typeof r.completeness?.took_ms === "number" ? r.completeness.took_ms : null } });
    }).catch(e => { if (alive) setGot({ key, read: null, problem: (e as Error).message }); });
    return () => { alive = false; };
  }, [key]);
  const now = got && got.key === key ? got : null;
  return { read: now?.read ?? null, problem: now?.problem ?? "", running: !!key && !now,
    waiting: (asked?.waiting ?? []).map(n => spec.values?.[n]?.label ?? n) };
}

type Tab = "built" | "sql";

/** A read's rows in the results grid the SQL editor and an answer draw (`SqlResultTable`): its sort, filter, Copy and
 *  CSV — and how many rows there are, and whether the connection cut them. */
function RowsOf({ read, name, testid }: { read: Read; name: string; testid: string }) {
  return (
    <div data-testid={testid} style={{ display: "flex", flexDirection: "column", gap: 6, minWidth: 0 }}>
      <span className="aug-fs-xs" data-testid={`${testid}-count`} style={{ color: "var(--t3)" }}>
        {formatCount(read.columns.length)} columns · {formatCount(read.rows.length)} {read.rows.length === 1 ? "row" : "rows"}
        {read.truncated ? ", the first the connection hands back" : ""}
        {read.took !== null && read.took >= 10 ? ` · ${formatSeconds(read.took)}` : ""}
      </span>
      {read.said.length > 0 && <div className="aug-fs-xs" style={{ color: "var(--t3)" }}>{read.said.join(" ")}</div>}
      <SqlResultTable columns={read.columns} rows={read.rows as never} columnUnits={read.units} name={name} maxHeight={420} />
    </div>
  );
}

/** A query in the Data tab (2026-12-03, the user: "I don't understand why this Query section exists"): its name and what
 *  it asks, then what it is Built from (the settings the platform compiles its SQL from: change one, and the SQL and every
 *  view reading it follow), and its SQL with the rows it returns under it, as the SQL editor shows a statement and its
 *  result (the user: "I should see the data/rows of this query no?"). A fitted query's rows are the fit; the points it is
 *  fitted from are under them. */
export function QueryData({ spec, name, connectionId, onChange, onGone }: {
  spec: DashboardSpec; name: string; connectionId: string;
  onChange: (next: DashboardSpec, note: string) => void; onGone: () => void;
}) {
  const def = (spec.queries?.[name] ?? null) as DashboardQueryDef | null;
  const { read, problem, running, waiting } = useQueryRead(connectionId, spec, def);
  // the same query, not fitted: the points a fit reads — as many as the connection hands back
  const fitted = !!def && def.op === "query" && !!def.args.fit;
  const pointsDef = useMemo(() => (fitted && def ? { ...def, args: Object.fromEntries(Object.entries(def.args).filter(([k]) => k !== "fit")) } : null), [fitted, def]);
  const points = useQueryRead(connectionId, spec, pointsDef);
  const [copied, setCopied] = useState(false);
  const [tab, setTab] = useState<Tab>("sql");
  if (!def) return null;
  const copy = () => {
    if (!read?.sql) return;
    void navigator.clipboard?.writeText(read.sql).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500); });
  };
  const views = Object.values(spec.elements).filter(el => el?.type === "QueryView" && (el.props as { query?: string }).query === name).length;
  const tabs = [{ value: "built", label: "Built from" }, { value: "sql", label: "SQL and rows" }];
  const pending = waiting.length ? <div className="aug-fs-sm" style={{ color: "var(--t3)" }}>It waits for {waiting.join(" and ")}: a value with nothing in it as the canvas starts.</div>
    : running ? <div className="aug-fs-sm" style={{ color: "var(--t3)" }}>Reading it…</div>
    : problem ? <div className="aug-fs-sm" role="alert" data-testid="data-query-refused" style={{ color: "var(--t1)" }}>{problem}</div>
    : null;
  const lines = read?.sql.split("\n").length ?? 1;
  return (
    <div data-testid="data-query" data-name={name} style={{ display: "flex", flexDirection: "column", gap: 12, minWidth: 0 }}>
      <div>
        <div className="aug-fs-ui" style={{ color: "var(--t1)", fontWeight: 600 }}>{def.label}</div>
        <div className="aug-fs-sm" data-testid="data-query-words" style={{ color: "var(--t2)", marginTop: 2 }}>{queryWords(def, spec.values)}</div>
        <div className="aug-fs-xs" style={{ color: "var(--t3)", marginTop: 2 }}>
          {views ? `Read by ${formatCount(views)} ${views === 1 ? "view" : "views"} of the canvas.` : "No view of the canvas reads it yet."}
        </div>
      </div>
      <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
        <Segmented label="The query's" value={tab} options={tabs} onChange={v => setTab(v as Tab)} />
        {tab === "sql" && read?.sql && (
          <Button size="xs" variant="ghost" style={{ marginLeft: "auto" }} data-testid="data-query-copy" onClick={copy}>
            <Icon name={copied ? "check" : "copy"} size={13} /> {copied ? "Copied" : "Copy SQL"}
          </Button>
        )}
      </div>
      {tab === "built" && (
        <div data-testid="data-query-built" style={{ maxWidth: 560 }}>
          <div className="aug-fs-sm" style={{ color: "var(--t2)", marginBottom: 6 }}>
            {"The platform writes this query's SQL from these settings, over the ontology. Change one, and its SQL and every view reading it follow."}
          </div>
          <div style={{ background: "var(--bg-2)", borderRadius: "var(--r3)" }}>
            <CanvasQuerySetup spec={spec} name={name} onChange={onChange} onGone={onGone} connectionId={connectionId} titled={false} />
          </div>
        </div>
      )}
      {tab === "sql" && (pending ?? (
        <>
          {/* the SQL editor itself, read only (the user: "SQL editor and this one can have same UX"): its theme, colours,
              line numbers, folding, search and font size — sized to the statement, its rows under it */}
          <div data-testid="data-query-sql" style={{ display: "flex", borderRadius: "var(--r2)", overflow: "hidden",
            height: Math.min(360, lines * 21 + 16), flex: "none" }}>
            {read?.sql
              ? <SqlEditorPane value={read.sql} onChange={() => {}} readOnly dialect={cmDialect({ dialect: read.dialect || null })} placeholder="" />
              : <div className="aug-fs-sm" style={{ padding: 12, color: "var(--t3)" }}>This answer came with no statement of its own.</div>}
          </div>
          {read && <RowsOf read={read} name={def.label} testid="data-query-rows" />}
          {fitted && (
            <div style={{ display: "flex", flexDirection: "column", gap: 6, minWidth: 0 }}>
              <span className="aug-label">The points it is fitted from</span>
              <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>
                The same query, not fitted: each {queryWords(pointsDef as DashboardQueryDef, spec.values).split(" · ").slice(1).join(" · ") || "row"}. The fit adds every one up where the rows live; these are the ones the connection hands back to read.
              </span>
              {points.problem ? <div className="aug-fs-sm" role="alert" style={{ color: "var(--t1)" }}>{points.problem}</div>
                : points.read ? <RowsOf read={points.read} name={`${def.label} points`} testid="data-query-points" />
                : <div className="aug-fs-sm" style={{ color: "var(--t3)" }}>Reading them…</div>}
            </div>
          )}
        </>
      ))}
    </div>
  );
}
