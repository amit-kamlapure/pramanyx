"use client";

import { useEffect, useRef, useState } from "react";
import { getConnections } from "@/lib/api";
import { getApiBase } from "@/lib/config";
import { cleanLabel, formatTimestamp, formatPreciseNumber } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import styles from "./AnswerComparison.module.css";

type Answer = {
  id: string; source_version?: string | null; question: string; surface: string; time: string; connection: string;
  cut?: {filters?: unknown[]};
  schema?: string; agent?: string; metric?: string; unit?: string; value?: string | null; sql?: string; headline?: string;
};
type Page = { items: Answer[]; next: number | null };
const factors = ["definition", "filters", "data"] as const;
type Factor = typeof factors[number];
type Attribution = {
  method: "Shapley" | "Ordered";
  order?: ("filters" | "data")[];
  effects: Record<Factor, string>;
  total: string;
  inputs: { definition: string; filters: string; source: string; version: string }[];
  runs: { scenario: string; value: string }[];
};
type Diff = {
  impact?: { items: { kind: string; id: string; name: string; links: string[]; state_words: string;
    next_run: string; said: string; edit: string }[]; not_read: string[] };
  attribution?: Attribution | null;
  left: Answer; right: Answer; note: string; explanation: string; same_plan: boolean;
  changes: { field: string; left: unknown; right: unknown }[];
  rows: { group: unknown[]; state: string; left: string | null; right: string | null; delta: string | null }[];
};

function amount(value: string) {
  const n = Number(value);
  return Number.isFinite(n) && String(n) === value ? formatPreciseNumber(n, {maximumSignificantDigits: 17}) : value;
}

function display(value: unknown): string {
  if (value == null) return "—";
  if (Array.isArray(value)) return value.length ? value.map(display).join(", ") : "None";
  if (typeof value === "object" && "path" in value && "op" in value && "value" in value &&
      Object.keys(value).every(key => ["path", "op", "value"].includes(key))) {
    return [value.path, value.op, JSON.stringify(value.value)].join(" ");
  }
  return typeof value === "object" ? JSON.stringify(value, null, 2) : String(value);
}

function Summary({ answer }: { answer: Answer }) {
  return <>
    <strong>{answer.surface} {answer.agent} {answer.value != null && <>· {amount(answer.value)} {answer.unit}</>}</strong>
    <span>{answer.question}</span>
    {!!answer.cut?.filters?.length && <small>{display(answer.cut.filters)}</small>}
    <small title={[answer.connection, answer.schema, answer.id].filter(Boolean).join(" · ")}>{formatTimestamp(answer.time)}</small>
  </>;
}

function signed(value: string) {
  return (value === "0" || value.startsWith("-") ? "" : "+") + amount(value);
}

function Contributions({ result, unit }: { result: Attribution; unit?: string }) {
  const names = { definition: "Definition", filters: "Filters", data: "Source data" };
  if (result.method === "Ordered" && result.order) {
    return <section aria-label="Ordered replay" className={styles.effects}>
      <h3>Ordered replay · same definition</h3>
      <div className={styles.steps}>
      <table>
        <thead><tr><th>Step</th><th>Filters</th><th>Snapshot</th><th>Result {unit}</th><th>Change</th></tr></thead>
        <tbody>{result.runs.map(({scenario, value}, i) => {
          const factor = i ? result.order?.[i - 1] : undefined;
          const filter = result.inputs[scenario[1] === "A" ? 0 : 1];
          return <tr key={scenario}>
            <th>{factor ? names[factor] : "Start"}</th><td>{filter.filters}</td>
            <td>{scenario[2]}</td><td>{amount(value)}</td>
            <td>{factor ? signed(result.effects[factor]) : "—"}</td>
          </tr>;
        })}</tbody>
      </table>
      </div>
    </section>;
  }
  return <section aria-label="Attribution" className={styles.effects}>
    <h3>What contributed to the change?</h3>
    <table>
      <thead><tr><th>Factor</th><th>A</th><th>B</th><th>Effect {unit}</th></tr></thead>
      <tbody>{factors.map(f => <tr key={f}>
        <th>{names[f]}</th>
        {result.inputs.map((input, index) => <td key={index}>{f === "data" ? <>
          {input.source}<small title={input.version}>v {input.version.slice(0, 10)}</small>
        </> : input[f]}</td>)}
        <td><strong>{signed(result.effects[f])}</strong></td>
      </tr>)}</tbody>
      <tfoot><tr><th colSpan={3}>Reconciled change</th><td><strong>{signed(result.total)}</strong></td></tr></tfoot>
    </table>
    <details>
      <summary>How it adds up · 8 replays</summary>
      <p>Each row uses the definition, filters and source version from A or B.
        The Shapley method averages each factor’s effect over all six orders of change.
        This explains the calculation. Business causes require separate evidence.</p>
      <table aria-label="Counterfactual replays">
        <thead><tr><th>Definition</th><th>Filters</th><th>Data</th><th>Result {unit}</th></tr></thead>
        <tbody>{result.runs.map(run => <tr key={run.scenario}>
          {Array.from(run.scenario, (side, i) => <td key={i}>{side}</td>)}
          <td>{run.value}</td>
        </tr>)}</tbody>
      </table>
    </details>
  </section>;
}

function Difference({ diff }: { diff: Diff }) {
  const [limit, setLimit] = useState(20);
  const separate = diff.left.connection !== diff.right.connection;
  const details = diff.changes.filter(c => c.field !== "SQL");
  const primary = details.filter(c => !/fingerprint|Answer path|Model|Agent|Ontology/.test(c.field));
  const secondary = details.filter(c => !primary.includes(c));
  const fields = (changes: Diff["changes"]) => <table>
    <thead><tr><th>What changed</th><th>A</th><th>B</th></tr></thead>
    <tbody>{changes.map(c => <tr key={c.field}><th>{c.field}</th><td>{display(c.left)}</td><td>{display(c.right)}</td></tr>)}</tbody>
  </table>;
  return <>
    {separate && <p role="status">Different sources. No currency conversion or calendar alignment has been verified. Figures are shown separately without a total or difference. {!diff.rows.length && diff.note}</p>}
    {!separate && diff.rows.length > 0 && <table>
      <thead><tr><th>{diff.rows[0].group.length ? "Group" : diff.left.metric !== diff.right.metric ? "Row count" : cleanLabel(diff.left.metric || "Result")}</th><th>A</th><th>B</th><th>B − A {diff.left.unit}</th></tr></thead>
      <tbody>{diff.rows.slice(0, limit).map(row => <tr key={JSON.stringify(row.group)}>
        <th>{row.group.length ? row.group.map(v => v ?? "NULL").join(" / ") : "Total"}</th>
        <td>{row.state === "added" ? "Absent" : row.left == null ? "NULL" : amount(row.left)}</td>
        <td>{row.state === "removed" ? "Absent" : row.right == null ? "NULL" : amount(row.right)}</td>
        <td><strong>{row.delta == null ? row.state === "matched" ? "—" : row.state : signed(row.delta)}</strong></td>
      </tr>)}</tbody>
    </table>}
    {!separate && diff.rows.length > limit && <Button variant="ghost" onClick={() => setLimit(limit + 20)}>More groups ({diff.rows.length - limit})</Button>}
    {!separate && !diff.attribution && (!diff.left.source_version || !diff.right.source_version) &&
      <p role="status">Source snapshot missing for {![diff.left, diff.right].some(a => a.source_version) ? "both answers" : !diff.left.source_version ? "A" : "B"}. Factor replay unavailable.</p>}
    {!separate && (diff.attribution ? <Contributions result={diff.attribution} unit={diff.left.unit} />
      : diff.explanation && <p><strong>{diff.explanation}</strong></p>)}
    {!separate && <p role="status">{diff.same_plan && <strong>Same governed plan. </strong>}{diff.note}</p>}
    {diff.impact && (diff.impact.items.length > 0 || diff.impact.not_read.length > 0) && <details>
      <summary>Related schedules and alerts ({diff.impact.items.length}){diff.impact.not_read.length > 0 && " · Incomplete"}</summary>
      <p>Explicit metric and monitor references only. Free-text questions and custom SQL are excluded.</p>
      {diff.impact.not_read.length > 0 && <p>Unavailable · {diff.impact.not_read.join(", ")}</p>}
      {diff.impact.items.map(item => <section key={item.kind + item.id}>
        <a href={"/" + item.edit} target="_blank" rel="noreferrer">{item.name} ↗</a>
        <span>{item.links.join(", ")} · {item.state_words}</span>
        <small>{item.next_run ? "Next run · " + formatTimestamp(item.next_run) : item.said}</small>
      </section>)}
    </details>}
    {primary.length > 0 && (diff.attribution
      ? <details><summary>Calculation changes ({primary.length})</summary>{fields(primary)}</details>
      : fields(primary))}
    {secondary.length > 0 && <details><summary>Provenance changes ({secondary.length})</summary>{fields(secondary)}</details>}
    <details><summary>Recorded answers and SQL</summary>
      {[diff.left, diff.right].map((a, i) => <section key={a.id}>
        <a target="_blank" rel="noreferrer" href={"/receipt/" + encodeURIComponent(a.id)}>{i ? "B" : "A"} · Open receipt ↗</a>
        <small>{[a.connection, a.schema, a.id].filter(Boolean).join(" · ")}</small>
        <p>{a.headline}</p><pre>{a.sql || "SQL unavailable"}</pre>
      </section>)}
    </details>
  </>;
}

function ComparisonDialog({ initialId, previousId, close }: { initialId?: string; previousId?: string; close: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  const [pair, setPair] = useState<Answer[]>(() => previousId && initialId
    ? [previousId, initialId].map(id => ({ id, surface: "", connection: "", time: "", question: "" })) : []);
  const [replaceFirst, setReplaceFirst] = useState(false);
  const [query, setQuery] = useState(initialId || "");
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<Page>();
  const [diff, setDiff] = useState<Diff>();
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  const [sources, setSources] = useState<Record<string, string>>({});
  useEffect(() => {
    let live = true;
    getConnections().then(list => {
      if (live) setSources(Object.fromEntries(list.map(c => [c.id, c.name])));
    }).catch(() => { /* keep the recorded connection IDs */ });
    return () => { live = false; };
  }, []);
  const comparison = pair.length === 2;
  const path = comparison ? "/difference?" + new URLSearchParams({ left: pair[0].id, right: pair[1].id })
    : "?" + new URLSearchParams({ q: query, offset: String(offset) });

  useEffect(() => {
    ref.current?.showModal();
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    setError("");
    setDiff(undefined);
    if (!offset) setPage(undefined);
    const timer = setTimeout(async () => {
      try {
        const response = await fetch(getApiBase() + "/answer-comparisons" + path, { signal: controller.signal, cache: "no-store" });
        if (!response.ok) throw new Error(response.status === 404 ? "An answer is unavailable. Choose another." : "Could not load answers.");
        const data = await response.json();
        if (controller.signal.aborted) return;
        if (comparison) {
          setPair([data.left, data.right]);
          setDiff(data);
        }
        else {
          const selected = initialId && query === initialId && !pair.length && data.items.find((a: Answer) => a.id === initialId);
          if (selected) {
            setPair([selected]);
            setQuery("");
          } else setPage(prev => offset && prev ? { items: [...prev.items, ...data.items], next: data.next } : data);
        }
      } catch (e) {
        if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "Could not load answers.");
      }
    }, query && !comparison ? 180 : 0);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [path, retry, comparison, offset, initialId, query, pair.length]);

  function select(answers: Answer[]) {
    setPair(answers);
    setDiff(undefined);
    setQuery("");
    setOffset(0);
  }

  return <dialog className={styles.dialog} ref={ref} onClose={close} onKeyDown={e => e.stopPropagation()} aria-label="Explain the difference">
    <header><h2>Explain the difference</h2><Button variant="ghost" onClick={close}>Close</Button></header>
    <div className={styles.pair}>{pair.map((a, i) => a.time && <section key={a.id}>
      <Button variant="ghost" onClick={() => { setReplaceFirst(comparison && i === 0); select(pair.filter(x => x.id !== a.id)); }}>
        Change {i || replaceFirst ? "B" : "A"}
      </Button>
      <strong>{sources[a.connection] || a.connection}</strong>
      <Summary answer={a} />
    </section>)}</div>
    {comparison ? <Button variant="ghost" onClick={() => select([pair[1], pair[0]])}>Swap A and B</Button> : <>
      <label>Choose answer {pair.length && !replaceFirst ? "B" : "A"}
        <Input type="search" maxLength={250} disabled={!!initialId && !pair.length && query === initialId && !page && !error} placeholder="Search questions, metrics, datasets, surfaces or IDs"
          value={query} onChange={e => { setQuery(e.target.value); setOffset(0); }} />
      </label>
      {page && <div className={styles.options}>
        {page.items.filter(a => a.id !== pair[0]?.id).map(a => <Button variant="ghost" style={{ justifyContent: "flex-start" }} key={a.id} onClick={() => {
          select(replaceFirst ? [a, ...pair] : [...pair, a]);
          setReplaceFirst(false);
        }}>
          <Summary answer={a} />
        </Button>)}
        {!page.items.some(a => a.id !== pair[0]?.id) && <p>No matching answers here.</p>}
        {page.next != null && <Button variant="ghost" onClick={() => setOffset(page.next!)}>Load more</Button>}
      </div>}
    </>}
    {error ? <p role="alert">{error} <Button variant="ghost" onClick={() => setRetry(retry + 1)}>Retry</Button></p>
      : comparison ? diff ? <Difference diff={diff} /> : <p role="status">Comparing…</p>
      : !page && <p role="status">Loading answers…</p>}
  </dialog>;
}

export function AnswerComparison({ initialId, previousId, label }: { initialId?: string; previousId?: string; label?: string }) {
  const [open, setOpen] = useState(false);
  return <>
    <Button variant="ghost" type="button" className={styles.trigger} onClick={() => setOpen(true)} aria-haspopup="dialog"
      title="Explain the difference">{label ?? (previousId ? "Compare previous" : initialId ? "Explain the difference" : "Compare")}</Button>
    {open && <ComparisonDialog initialId={initialId} previousId={previousId} close={() => setOpen(false)} />}
  </>;
}

// Read the original result through the same scoped evidence lookup as Compare.
// A headline, a recalculation and an answer from another surface are not substitutes.
export function BookedResult({ id }: { id: string }) {
  const [answer, setAnswer] = useState<Answer>();
  useEffect(() => {
    const controller = new AbortController();
    const path = "/answer-comparisons?" + new URLSearchParams({ q: id });
    fetch(getApiBase() + path, { signal: controller.signal, cache: "no-store" })
      .then(async response => {
        if (!response.ok) return;
        const page: Page = await response.json();
        if (!controller.signal.aborted) setAnswer(page.items.find(item => item.id === id));
      }).catch(() => { /* Keep the receipt available if no recorded value is visible. */ });
    return () => controller.abort();
  }, [id]);
  if (answer?.id !== id || answer.value == null) return null;
  return <section className="aug-fs-sm" aria-label="Booked result">
    <div style={{ color: "var(--t2)" }}>Recorded {formatTimestamp(answer.time)} · {answer.surface}</div>
    <strong className="aug-fs-lg">{amount(answer.value)}{answer.unit ? " " + answer.unit : ""}</strong>
  </section>;
}
