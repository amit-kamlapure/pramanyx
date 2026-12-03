"use client";

/**
 * A canvas's named query in its Data tab (2026-12-03, the user of Pricing What-if: "I don't see any SQL that backs the App…
 * How else is the user getting to see the data in the app if there are no SQL queries that back it?"). Every view of the
 * canvas reads one of these, not a dataset, so the Data tab holds them beside its datasets: what each asks, set up in the
 * one editor a query has, the SQL the platform compiles it to and runs, and the rows it returns — asked with each value
 * it reads as the canvas starts, as a reader first sees it.
 */
import { useEffect, useState } from "react";

import { CanvasQuerySetup, queryWords } from "@/components/dashboards/CanvasQueries";
import { askedArgs } from "@/components/dashboards/QueryViewPiece";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { Segmented } from "@/components/ui/segmented";
import { appCall } from "@/lib/api";
import { SqlEditorPane } from "@/components/query/editor/SqlEditorPane";
import { cmDialect } from "@/lib/query/dialect";
import { formatSql } from "@/lib/query/format";
import type { DashboardQueryDef } from "@/lib/dashboards/catalog";
import type { DashboardSpec } from "@/lib/dashboards/edit";
import { formatCount, formatSeconds, formatTableNumber } from "@/lib/format";
import { withUniqueKeys } from "@/lib/listKeys";

/** The most rows the Data tab draws of a query's answer; the answer says how many there are. */
const SHOWN_ROWS = 200;

interface Read { sql: string; dialect: string; columns: string[]; rows: unknown[][]; truncated: boolean; said: string[]; took: number | null }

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
    const started = performance.now();
    appCall(conn, op, args).then(out => {
      if (!alive) return;
      if (!out.ok) { setGot({ key, read: null, problem: out.error ?? "The query was refused." }); return; }
      const r = (out.result ?? {}) as { sql?: string; dialect?: string; columns?: string[]; rows?: unknown[][]; truncated?: boolean; said?: unknown };
      // laid out one clause a line, as the SQL editor's Format lays it out, in the connection's own dialect (2026-12-03, the
      // user: "Can this be formatted for a human to read")
      const sql = String(r.sql ?? "");
      setGot({ key, problem: "", read: { sql: sql ? formatSql(sql, { dialect: r.dialect ?? null }) : "", dialect: String(r.dialect ?? ""), columns: r.columns ?? [], rows: r.rows ?? [], truncated: !!r.truncated,
        said: Array.isArray(r.said) ? r.said.map(String) : [], took: performance.now() - started } });
    }).catch(e => { if (alive) setGot({ key, read: null, problem: (e as Error).message }); });
    return () => { alive = false; };
  }, [key]);
  const now = got && got.key === key ? got : null;
  return { read: now?.read ?? null, problem: now?.problem ?? "", running: !!key && !now,
    waiting: (asked?.waiting ?? []).map(n => spec.values?.[n]?.label ?? n) };
}

const cell = (v: unknown) => (v === null || v === undefined ? "" : typeof v === "number" ? formatTableNumber(v) : String(v));

type Tab = "built" | "sql" | "rows";

/** A query in the Data tab (2026-12-03, the user: "I don't understand why this Query section exists"): its name and what
 *  it asks, then three tabs — what it is Built from (the settings the platform compiles its SQL from: change one, and the
 *  SQL and every view reading it follow), the SQL itself, and the Rows it returns. */
export function QueryData({ spec, name, connectionId, onChange, onGone }: {
  spec: DashboardSpec; name: string; connectionId: string;
  onChange: (next: DashboardSpec, note: string) => void; onGone: () => void;
}) {
  const def = (spec.queries?.[name] ?? null) as DashboardQueryDef | null;
  const { read, problem, running, waiting } = useQueryRead(connectionId, spec, def);
  const [copied, setCopied] = useState(false);
  const [tab, setTab] = useState<Tab>("sql");
  if (!def) return null;
  const copy = () => {
    if (!read?.sql) return;
    void navigator.clipboard?.writeText(read.sql).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500); });
  };
  const views = Object.values(spec.elements).filter(el => el?.type === "QueryView" && (el.props as { query?: string }).query === name).length;
  const tabs = [{ value: "built", label: "Built from" }, { value: "sql", label: "SQL" },
    { value: "rows", label: read ? `Rows · ${formatCount(read.rows.length)}` : "Rows" }];
  // what the read says while it is not there: waiting on a value, reading, or refused — said on the SQL and Rows tabs alike
  const pending = waiting.length ? <div className="aug-fs-sm" style={{ color: "var(--t3)" }}>It waits for {waiting.join(" and ")}: a value with nothing in it as the canvas starts.</div>
    : running ? <div className="aug-fs-sm" style={{ color: "var(--t3)" }}>Reading it…</div>
    : problem ? <div className="aug-fs-sm" role="alert" data-testid="data-query-refused" style={{ color: "var(--t1)" }}>{problem}</div>
    : null;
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
            <Icon name={copied ? "check" : "copy"} size={13} /> {copied ? "Copied" : "Copy"}
          </Button>
        )}
      </div>
      {tab === "built" && (
        <div data-testid="data-query-built" style={{ maxWidth: 560 }}>
          <div className="aug-fs-sm" style={{ color: "var(--t2)", marginBottom: 6 }}>
            The platform writes this query's SQL from these settings, over the ontology. Change one, and its SQL and every view reading it follow.
          </div>
          <div style={{ background: "var(--bg-2)", borderRadius: "var(--r3)" }}>
            <CanvasQuerySetup spec={spec} name={name} onChange={onChange} onGone={onGone} connectionId={connectionId} titled={false} />
          </div>
        </div>
      )}
      {tab === "sql" && (pending ?? (
        // the SQL editor itself, read only (2026-12-03, the user: "SQL editor and this one can have same UX"): its theme,
        // colours, line numbers, folding, search and font size — sized to the statement, scrolled past 520px
        <div data-testid="data-query-sql" style={{ display: "flex", borderRadius: "var(--r2)", overflow: "hidden",
          height: Math.min(520, (read?.sql.split("\n").length ?? 1) * 21 + 16) }}>
          {read?.sql
            ? <SqlEditorPane value={read.sql} onChange={() => {}} readOnly dialect={cmDialect({ dialect: read.dialect || null })} placeholder="" />
            : <div className="aug-fs-sm" style={{ padding: 12, color: "var(--t3)" }}>This answer came with no statement of its own.</div>}
        </div>
      ))}
      {tab === "rows" && (pending ?? (read && (
        <div style={{ display: "flex", flexDirection: "column", gap: 6, minWidth: 0 }}>
          <span className="aug-fs-xs" data-testid="data-query-count" style={{ color: "var(--t3)" }}>
            {formatCount(read.columns.length)} columns · {formatCount(read.rows.length)} rows{read.truncated ? ", cut at the connection's limit" : ""}
            {read.rows.length > SHOWN_ROWS ? ` · the first ${formatCount(SHOWN_ROWS)} shown` : ""}
            {read.took !== null && read.took >= 10 ? ` · ${formatSeconds(read.took)}` : ""}
          </span>
          {read.said.length > 0 && <div className="aug-fs-xs" style={{ color: "var(--t3)" }}>{read.said.join(" ")}</div>}
          <div style={{ overflow: "auto", maxHeight: 520, borderRadius: "var(--r2)" }}>
            <table className="aug-fs-chrome" data-testid="data-query-rows" style={{ borderCollapse: "collapse", minWidth: "100%" }}>
              <thead>
                <tr>{withUniqueKeys(read.columns, c => c).map(([k, c]) => (
                  <th key={k} style={{ position: "sticky", top: 0, background: "var(--bg-2)", textAlign: "left", padding: "6px 10px", color: "var(--t2)", fontWeight: 500, whiteSpace: "nowrap" }}>{c}</th>
                ))}</tr>
              </thead>
              <tbody>
                {read.rows.slice(0, SHOWN_ROWS).map((r, i) => (
                  // eslint-disable-next-line react/no-array-index-key -- an answer's rows have no identity of their own
                  <tr key={i} style={{ borderTop: "1px solid var(--b1)" }}>
                    {r.map((v, j) => <td key={read.columns[j] ?? j} style={{ padding: "5px 10px", color: "var(--t1)", whiteSpace: "nowrap", fontVariantNumeric: "tabular-nums" }}>{cell(v)}</td>)}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )))}
    </div>
  );
}
