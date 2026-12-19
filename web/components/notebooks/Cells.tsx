"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { SelectField } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { askConfirm } from "@/components/ui/confirm";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { runWorkbenchQuery, type TypedQueryResult } from "@/lib/api";
import { countNoun, formatCount, formatPreciseNumber } from "@/lib/format";
import { type Book, cell, type Cell, message, request } from "./model";
import { runPython } from "./python";
import s from "./notebooks.module.css";

type Output = { result?: TypedQueryResult; text?: string; error?: string; input?: number };
const labels = { sql: "SQL", python: "Python", note: "Note" };

function Result({ result }: { result: TypedQueryResult }) {
  return <>
    <div className={s.line}>
      <strong>{countNoun(result.row_count, "row")}</strong>
      <span>{formatCount(Math.round(result.duration_ms))} ms</span>
      {result.receipt_id && <span>Receipt · {result.receipt_id}</span>}
    </div>
    {result.truncated && <p role="status">Partial result · {result.cut_by || "row limit"}. Python receives only the returned rows.</p>}
    {result.caveats?.map((text, i) => <p key={i}>{text}</p>)}
    <div className={s.grid}>
      <Table>
        <TableHeader><TableRow>{result.columns.map((name, i) => <TableHead key={i}>{name}</TableHead>)}</TableRow></TableHeader>
        <TableBody>{result.rows.map((row, i) => <TableRow key={i}>
          {row.map((v, j) => <TableCell key={j} className={typeof v === "number" ? "num" : ""}>
            {v === null ? <em className={s.muted}>NULL</em> :
              typeof v === "number" ? formatPreciseNumber(v, { maximumSignificantDigits: 17 }) : String(v)}
          </TableCell>)}
        </TableRow>)}</TableBody>
      </Table>
    </div>
  </>;
}

export function Cells({ conn, book, cells, change, disabled, editable, onBusy }: {
  conn: string; book: Book; cells: Cell[]; change: (cells: Cell[]) => void;
  disabled: boolean; editable: boolean; onBusy: (busy: boolean) => void;
}) {
  const [outputs, setOutputs] = useState<Record<string, Output>>({});
  const [running, setRunning] = useState("");
  const job = useRef<AbortController | null>(null);
  useEffect(() => () => { job.current?.abort(); }, []);

  function prior(index: number) {
    return cells.slice(0, index).findLastIndex(c => c.kind === "sql");
  }
  function edit(next: Cell[], start: number) {
    setOutputs(old => Object.fromEntries(cells.slice(0, start).filter(c => old[c.id]).map(c => [c.id, old[c.id]])));
    change(next);
  }
  function move(i: number, by: number) {
    const next = [...cells];
    next.splice(i + by, 0, ...next.splice(i, 1));
    edit(next, Math.min(i, i + by));
  }

  async function run(index?: number) {
    if (disabled || job.current) return;
    const targets = cells.filter((c, i) => c.kind !== "note" && (index === undefined || index === i));
    if (!targets.length) return;
    if (index === undefined && !await askConfirm({ title: "Run all cells in order?",
      body: "Review shared code first. SQL runs with your access. Each Python cell gets the preceding SQL result in a fresh worker.",
      confirm: "Run all" })) return;
    const controller = new AbortController();
    job.current = controller;
    onBusy(true);
    const { signal } = controller;
    const next = { ...outputs };
    for (const c of cells.slice(index ?? 0)) delete next[c.id];
    setOutputs({ ...next });
    let current = targets[0];
    setRunning(current.id);
    try {
      // Refresh rights immediately before execution. No saved notebook code
      // runs on open, restore, sharing changes or background refresh.
      const latest = await request<Book>(conn, "/" + book.id, "GET", undefined, signal);
      if (latest.revision !== book.revision) throw new Error("A newer revision is available. Review it before running.");
      for (const c of targets) {
        signal.throwIfAborted();
        current = c;
        setRunning(c.id);
        if (!c.source.trim()) throw new Error("Write some code first.");
        if (c.kind === "sql") {
          const result = await runWorkbenchQuery(conn, c.source, 200, undefined, signal);
          if (result.error) throw new Error(result.error);
          next[c.id] = { result };
        } else {
          const from = prior(cells.indexOf(c));
          const result = from >= 0 ? next[cells[from].id]?.result : undefined;
          if (from >= 0 && !result) throw new Error(`Run SQL cell ${from + 1} first.`);
          const text = await runPython(c.source, result, signal);
          next[c.id] = { text, input: from >= 0 ? from + 1 : undefined };
        }
        signal.throwIfAborted();
        setOutputs({ ...next });
      }
    } catch (e) {
      setOutputs({ ...next, [current.id]: { error: signal.aborted ? "Stopped." : message(e) } });
    } finally {
      job.current = null;
      setRunning("");
      onBusy(false);
    }
  }

  const locked = !!running || disabled;
  return <>
    <div className={s.line}>
      {running ? <Button variant="outline" onClick={() => job.current?.abort()}><Icon name="stop" />Stop</Button> :
        <Button variant="outline" disabled={disabled || cells.every(c => c.kind === "note")} onClick={() => void run()}>
          <Icon name="run" />Run all</Button>}
      <Button variant="outline" disabled={locked || !Object.keys(outputs).length} onClick={() => setOutputs({})}>Clear outputs</Button>
      <span className={s.muted}>Shift + Enter runs a cell · Outputs stay in this tab</span>
    </div>
    {cells.map((c, i) => {
      const out = outputs[c.id];
      const busy = running === c.id;
      const code = c.kind !== "note";
      const input = prior(i);
      return <section key={c.id} className={s.cell} aria-label={`${labels[c.kind]} cell ${i + 1}`} aria-busy={busy}>
        <header className={s.line}>
          <span className={s.number}>{String(i + 1).padStart(2, "0")}</span>
          {editable ? <SelectField bespoke aria-label={`Cell ${i + 1} type`} value={c.kind} disabled={locked}
            onChange={e => edit(cells.map(x => x === c ? { ...c, kind: e.target.value as Cell["kind"] } : x), i)}>
            <option value="sql">SQL</option><option value="python">Python</option><option value="note">Note</option>
          </SelectField> : <strong>{labels[c.kind]}</strong>}
          <span className={s.muted}>{c.kind === "sql" ? "Governed · 200 row limit" : c.kind === "python"
            ? input < 0 ? "Local worker" : `Local · SQL cell ${input + 1}` : ""}</span>
          <span className={s.push} />
          {editable && <>
            <Button variant="ghost" size="icon" aria-label={`Move cell ${i + 1} up`} disabled={locked || i === 0} onClick={() => move(i, -1)}><Icon name="chevu" /></Button>
            <Button variant="ghost" size="icon" aria-label={`Move cell ${i + 1} down`} disabled={locked || i === cells.length - 1} onClick={() => move(i, 1)}><Icon name="chevd" /></Button>
            <Button variant="ghost" size="icon" aria-label={`Remove cell ${i + 1}`} disabled={locked || cells.length === 1}
              onClick={async () => {
                if (!c.source || await askConfirm({ title: `Remove cell ${i + 1}?`, confirm: "Remove", destructive: true }))
                  edit(cells.filter(x => x !== c), i);
              }}><Icon name="trash" /></Button>
          </>}
          {code && <Button variant="outline" disabled={locked} onClick={() => void run(i)}>
            <Icon name="run" />{busy ? "Running…" : "Run"}</Button>}
        </header>
        <Textarea bespoke className={code ? s.code : s.note} aria-label={`Cell ${i + 1} source`}
          rows={Math.min(16, Math.max(3, c.source.split("\n").length + 1))} spellCheck={false}
          readOnly={!editable || locked} maxLength={50000} value={c.source}
          placeholder={c.kind === "sql" ? "Enter a SQL query" : code ? "print(rows[:5])" : "Write a note…"}
          onChange={e => edit(cells.map(x => x === c ? { ...c, source: e.target.value } : x), i)}
          onKeyDown={e => { if (code && e.shiftKey && e.key === "Enter") { e.preventDefault(); void run(i); } }} />
        {out && <div className={s.output} aria-live="polite">
          {out.error && <p className={s.error} role="alert">{out.error}</p>}
          {out.result && <Result result={out.result} />}
          {out.text !== undefined && <>
            <p className={s.muted}>Python{out.input ? ` · input from SQL cell ${out.input}` : ""}</p>
            <pre>{out.text || "Completed without output."}</pre>
          </>}
        </div>}
      </section>;
    })}
    {editable && <div className={s.line}>
      {(["sql", "python", "note"] as const).map(kind => <Button key={kind} variant="outline" disabled={locked || cells.length >= 80}
        onClick={() => edit([...cells, cell(kind)], cells.length)}><Icon name="plus" />{labels[kind]}</Button>)}
    </div>}
    <details className={s.hint}>
      <summary>Python inputs and limits</summary>
      Each cell runs independently. Use <code>columns</code>, <code>rows</code> and <code>truncated</code> from the nearest SQL cell above.
      Try <code>print([dict(zip(columns, row)) for row in rows[:5]])</code>. Arithmetic, loops, comprehensions, common built-ins
      and selected math and statistics functions are available. Imports, file access and network calls are disabled.
      Each run has 20 seconds after loading, a 2 million character input limit and a 32,000 character output limit.
    </details>
  </>;
}
