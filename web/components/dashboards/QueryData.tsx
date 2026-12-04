"use client";

/**
 * A canvas's named query in its Data tab (2026-12-03, the user of Pricing What-if: "I don't see any SQL that backs the App…
 * How else is the user getting to see the data in the app if there are no SQL queries that back it?"). Every view of the
 * canvas reads one of these, not a dataset, so the Data tab holds them beside its datasets: what each asks, set up in the
 * one editor a query has, the SQL the platform compiles it to and runs, and the rows it returns — asked with each value
 * it reads as the canvas starts, as a reader first sees it.
 */
import { useEffect, useMemo, useRef, useState } from "react";

import { queryWords } from "@/components/dashboards/CanvasQueries";
import { askedArgs } from "@/components/dashboards/QueryViewPiece";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";
import { SqlResultTable } from "@/components/AugTable";
import { appCall, askForSql } from "@/lib/api";
import { dropQuery, freshWireName, putQuery } from "@/lib/dashboards/edit";
import { SqlEditorPane } from "@/components/query/editor/SqlEditorPane";
import { cmDialect } from "@/lib/query/dialect";
import { formatSql } from "@/lib/query/format";
import { splitStatements, statementAt } from "@/lib/query/parserClient";
import { MAX_LABEL, type DashboardQueryDef } from "@/lib/dashboards/catalog";
import type { DashboardSpec } from "@/lib/dashboards/edit";
import { formatCount, formatSeconds } from "@/lib/format";

interface Read { sql: string; dialect: string; columns: string[]; rows: unknown[][]; units: Record<string, string>; truncated: boolean; said: string[]; took: number | null }

/** Each value a query reads, as the canvas starts: the author's own start, or nothing (a reader's selection). */
const startOf = (spec: DashboardSpec) => (name: string): unknown => spec.values?.[name]?.value ?? null;

/** What a query returns, and the SQL it ran, read once per setup. */
function useQueryRead(connectionId: string, spec: DashboardSpec, def: DashboardQueryDef | null, run = 0):
  { read: Read | null; problem: string; running: boolean; waiting: string[] } {
  const asked = def ? askedArgs(def, startOf(spec), [], n => spec.values?.[n]?.kind) : null;
  // `run` counts the presses of Run: the same statement run again is read again — the warehouse may answer otherwise now
  // (2026-12-03: Run after a fix on the server showed the error it had cached)
  const key = def && asked?.args ? JSON.stringify([connectionId, def.op, asked.args, run]) : "";
  const [got, setGot] = useState<{ key: string; read: Read | null; problem: string } | null>(null);
  useEffect(() => {
    if (!key) return;
    let alive = true;
    const [conn, op, args] = JSON.parse(key) as [string, string, unknown, number];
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

/** A statement as the editor shows it: ended with ";" — and as it is kept and run: without one, nor the space after it. */
export const ended = (sql: string) => (sql.trim() && !/;\s*$/.test(sql) ? `${sql.replace(/\s+$/, "")};` : sql);
export const bare = (sql: string) => sql.trim().replace(/;\s*$/, "").trim();

/** The statement at the cursor, as the SQL editor's ⌘↵ finds it (its parser's ranges), kept and run without its ";". */
export async function statementHere(text: string, cursor: number): Promise<string> {
  const ranges = await splitStatements(text);
  return bare(statementAt(ranges, cursor)?.text ?? text);
}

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

/** A query in the Data tab, as the SQL editor holds a statement (2026-12-03, the user: "Query must be editable with AI
 *  feature of NL2SQL just like in the editor"): its SQL in the editor itself — written by hand, or asked for in words on
 *  an `/ask` line — Run to see what it returns, Keep to make it the query every view reads, and its rows under it. A
 *  query the platform writes from the ontology opens on the SQL it writes; kept with changes, it is the person's own SQL
 *  from then on, and says so. */
/** A query's name, changed where it is shown: kept on Enter or on leaving it, put back on Escape; never emptied. */
function QueryName({ value, title, onSave }: { value: string; title: string; onSave: (v: string) => void }) {
  const [text, setText] = useState(value);
  const [shown, setShown] = useState(value);
  if (shown !== value) { setShown(value); setText(value); }
  const save = () => { const t = text.trim().slice(0, MAX_LABEL); if (t && t !== value) onSave(t); else setText(value); };
  return (
    <Input bespoke variant="soft" aria-label="The query's name" title={title} value={text} maxLength={MAX_LABEL}
      onChange={e => setText(e.target.value)} onBlur={save}
      onKeyDown={e => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); if (e.key === "Escape") { setText(value); (e.target as HTMLInputElement).blur(); } }}
      style={{ width: 220, minWidth: 0, fontWeight: 600 }} />
  );
}

export function QueryData({ spec, name, connectionId, onChange, onGone, onCopied }: {
  spec: DashboardSpec; name: string; connectionId: string;
  onChange: (next: DashboardSpec, note: string) => void; onGone?: () => void;
  /** A copy made of it, opened in its place. */
  onCopied?: (name: string) => void;
}) {
  const def = (spec.queries?.[name] ?? null) as DashboardQueryDef | null;
  const { read, problem, running, waiting } = useQueryRead(connectionId, spec, def);
  const own = def?.op === "sql";
  // what the editor starts from: the person's own statement as written, or the one the platform writes, laid out — each
  // ended with ";", so a statement an /ask line writes under it is a statement of its own (2026-12-03)
  const kept = ended(own ? String(def?.args.sql ?? "") : read?.sql ?? "");
  const [draft, setDraft] = useState<string | null>(null);
  const [runSql, setRunSql] = useState<{ sql: string; n: number } | null>(null);
  const [copied, setCopied] = useState(false);
  const cursor = useRef(0);
  const text = draft ?? kept;
  const edited = draft !== null && bare(draft) !== bare(kept);
  // Run: the statement at the cursor, as the SQL editor's ⌘↵ runs it, asked with each value it reads as the canvas starts
  const runDef = useMemo<DashboardQueryDef | null>(() => (runSql && def ? { label: def.label, op: "sql", args: { sql: runSql.sql } } : null),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- run when Run is pressed, with the statement as it stood then
    [runSql]);
  const ran = useQueryRead(connectionId, spec, runDef, runSql?.n ?? 0);
  if (!def) return null;
  const run = () => { void statementHere(text, cursor.current).then(sql => setRunSql(r => ({ sql, n: (r?.n ?? 0) + 1 }))); };
  const keep = async () => {
    const sql = await statementHere(text, cursor.current);
    if (!sql) return;
    onChange(putQuery(spec, name, { label: def.label, op: "sql", args: { sql } }),
      own ? "a query's SQL changed by hand" : "a query written as SQL by hand, from the one the platform wrote");
    setDraft(null);
    setRunSql(null);
  };
  const copy = () => {
    if (!text) return;
    void navigator.clipboard?.writeText(text).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500); });
  };
  const views = Object.values(spec.elements).filter(el => el?.type === "QueryView" && (el.props as { query?: string }).query === name).length;
  const shown = runSql ? ran : { read, problem, running, waiting };
  const lines = text.split("\n").length;
  // what it asks, in words: on the name's tooltip
  const said = own ? "Your own SQL" : `${queryWords(def, spec.values)} · the SQL the platform writes from the ontology`;
  return (
    <div data-testid="data-query" data-name={name} style={{ display: "flex", flexDirection: "column", gap: 10, minWidth: 0 }}>
      {/* one bar over the editor, as a peer product's Data tab has it (the user, 2026-12-04: "I don't want it at the top
          here"): Run, the query's name — what it asks on its tooltip — who reads it, and Copy. The Data tab is SQL only:
          "I dont want anything without an SQL.. so that form should not exist" (2026-12-04) */}
      <div data-testid="data-query-bar" style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0 }}>
        <Button size="xs" data-testid="data-query-run" disabled={!text.trim()} onClick={run}><Icon name="run" size={13} /> Run</Button>
        <QueryName value={def.label} title={said} onSave={v => onChange(putQuery(spec, name, { ...def, label: v }), "a query renamed by hand")} />
        <span className="aug-fs-xs" style={{ color: "var(--t3)", whiteSpace: "nowrap" }}>
          {own ? "your own SQL · " : ""}{views ? `read by ${formatCount(views)} ${views === 1 ? "view" : "views"}` : "no view reads it yet"}
        </span>
        <span style={{ marginLeft: "auto", display: "flex", gap: 4, flexShrink: 0 }}>
          {/* a query of its own, asking what this one asks; taken off only when no view reads it (they moved here from the
              query's setup, 2026-12-04) */}
          <Button size="xs" variant="ghost" data-testid="data-query-duplicate" onClick={() => {
            const label = `${def.label} copy`.slice(0, MAX_LABEL);
            const copyName = freshWireName(spec, label);
            onChange(putQuery(spec, copyName, { ...def, label, args: JSON.parse(JSON.stringify(def.args)) as Record<string, unknown> }), "a query copied by hand");
            onCopied?.(copyName);
          }}><Icon name="copy" size={13} /> Duplicate</Button>
          {!views && (
            <Button size="xs" variant="ghost" data-testid="data-query-drop" onClick={() => { onChange(dropQuery(spec, name), "a query taken off by hand"); onGone?.(); }}>
              <Icon name="close" size={13} /> Take off
            </Button>
          )}
          <Button size="xs" variant="ghost" data-testid="data-query-copy" onClick={copy}><Icon name={copied ? "check" : "copy"} size={13} /> {copied ? "Copied" : "Copy"}</Button>
        </span>
      </div>
      {!own && !read && !problem ? (
        <div className="aug-fs-sm" style={{ color: "var(--t3)" }}>{running || !waiting.length ? "Reading it…" : `It waits for ${waiting.join(" and ")}: a value with nothing in it as the canvas starts.`}</div>
      ) : (
        <>
          {/* the SQL editor itself (the user: "SQL editor and this one can have same UX"): its colours, line numbers,
              folding, search, ⌘↵ to run and an /ask line written for you — keyed to what it starts from */}
          <div data-testid="data-query-sql" style={{ display: "flex", borderRadius: "var(--r2)", overflow: "hidden",
            // as tall as its statement, up to about a quarter of the window: the rows it returns get as much room below it
            // (2026-12-04, matched to a peer product's Data tab — editor and result table about equal)
            height: `min(${Math.max(6, lines + 1) * 21 + 16}px, max(140px, 27vh))`, flex: "none" }}>
            <SqlEditorPane key={`${name}:${kept}`} value={text} onChange={v => setDraft(v)} onRun={run} onRunStatement={run} ariaLabel="The query's SQL"
              onCursor={pos => { cursor.current = pos; }}
              onFormat={sql => formatSql(sql, { dialect: read?.dialect || null })}
              dialect={cmDialect({ dialect: read?.dialect || null })}
              onAsk={(request, context, signal) => askForSql(connectionId, request, { sql: context, signal })}
              placeholder="SELECT … — ⌘↵ runs it · /ask writes one for you" />
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
            <Button size="xs" variant="secondary" data-testid="data-query-keep" disabled={!edited} onClick={() => void keep()}>Keep</Button>
            <Button size="xs" variant="ghost" disabled={!edited} onClick={() => { setDraft(null); setRunSql(null); }}>Undo my edits</Button>
            <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>
              {edited && !own ? "Kept, it is your own SQL from then on: the canvas's clicks and filters reach it only through the values it reads as {{name}} — one holding nothing is NULL, so ({{centre}} IS NULL OR …) reads every one until one is picked."
                : "Write it, or type /ask and what you want on a line of its own. Run and Keep take the statement at the cursor."}
            </span>
          </div>
          {/* what it returns as the canvas starts: a condition on a value holding nothing (a reader's selection) is left
              out, and every row read — as the canvas reads it; it waits only when it cannot be asked at all */}
          {shown.running ? <div className="aug-fs-sm" style={{ color: "var(--t3)" }}>Running…</div>
            : shown.problem ? <div className="aug-fs-sm" role="alert" data-testid="data-query-refused" style={{ color: "var(--t1)" }}>{shown.problem}</div>
            : shown.read ? <RowsOf read={shown.read} name={def.label} testid="data-query-rows" />
            : shown.waiting.length ? <div className="aug-fs-sm" style={{ color: "var(--t3)" }}>It waits for {shown.waiting.join(" and ")}: a value with nothing in it as the canvas starts.</div>
            : null}
        </>
      )}
    </div>
  );
}
