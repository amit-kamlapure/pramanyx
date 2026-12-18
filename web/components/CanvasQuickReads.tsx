"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { formatPreciseNumber } from "@/lib/format";
import { getApiBase } from "@/lib/config";
import { fastApiError } from "@/lib/api";
import { AnswerComparison } from "./AnswerComparison";
import { Button } from "./ui/button";
import { Input } from "./ui/input";

type Choice = { id: string; label: string; kind: "rule" | "metric"; schema: string; tables: string[] };
type Answer = {
  value: number | string | null; total?: number; why: string; unit?: string; sql: string;
  conditions?: { path: string; op: string; value?: unknown; values?: unknown[] }[];
  receipt?: string; caveats?: string[];
};

function display(value: unknown) {
  if (value == null) return "No value";
  if (typeof value === "number") return formatPreciseNumber(value, { maximumSignificantDigits: 15 });
  if (typeof value === "string" && String(Number(value)) === value && Number.isFinite(Number(value)))
    return formatPreciseNumber(Number(value), { maximumSignificantDigits: 17 });
  return String(value);
}

export function CanvasQuickReads({ canvasId, scope }: { canvasId: string; scope: string }) {
  const url = `${getApiBase()}/canvases/${encodeURIComponent(canvasId)}/quick-reads`;
  const [filter, setFilter] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [result, setResult] = useState<{ choice: Choice; answer: Answer; time: string } | null>(null);
  const { data = [], isError, isFetching, refetch } = useQuery<Choice[]>({
    queryKey: ["canvas-quick-reads", canvasId, scope], retry: false, staleTime: 0,
    queryFn: async ({ signal }) => {
      const response = await fetch(url, { signal });
      if (!response.ok) throw new Error("Could not load definitions.");
      return response.json();
    },
  });

  const run = async (choice: Choice) => {
    setBusy(choice.id);
    setError("");
    setResult(null);
    try {
      const response = await fetch(url + "/run", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ choice_id: choice.id }),
      });
      const answer = await response.json().catch(() => null);
      if (!response.ok || !answer) throw new Error(fastApiError(answer ?? {}, "Could not read this definition."));
      setResult({ choice, answer, time: new Date().toLocaleTimeString() });
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not read this definition.");
    } finally {
      setBusy("");
    }
  };

  if (!data.length && !isError && !isFetching) return null;
  const matches = data.filter(c => [c.label, ...c.tables].join(" ").toLowerCase().includes(filter.trim().toLowerCase()));
  const { choice, answer } = result ?? {};
  return <section aria-label="Quick answers" className="aug-fs-ui" style={{ minWidth: 0 }}>
    <div className="flex items-center gap-2">
      <h3 className="aug-label">Quick answers</h3>
      <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>No model needed</span>
      <Button variant="ghost" size="xs" className="ml-auto" disabled={!!busy || isFetching}
        onClick={() => { setError(""); setFilter(""); setResult(null); void refetch(); }}>
        {isFetching ? "Loading…" : "Refresh definitions"}
      </Button>
    </div>
    {isError && <p role="alert">Could not load definitions. Refresh to retry.</p>}
    {data.length > 5 && <Input aria-label="Find a metric or rule" placeholder="Find a metric or rule"
      value={filter} onChange={e => setFilter(e.target.value)} />}
    <div style={{ maxHeight: 180, overflowY: "auto" }}>
      {!isError && matches.map(c => <Button variant="ghost" type="button" className="flex items-center gap-2 w-full py-2 text-left aug-pressable"
        style={{ borderBottom: "1px solid var(--b0)", color: "var(--t1)" }}
        key={c.id} onClick={() => void run(c)} disabled={!!busy}>
        <span className="min-w-0 flex-1 truncate">{c.label}</span>
        <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>{c.kind === "rule" ? "Verified rule" : "Approved metric"}</span>
        <span style={{ color: "var(--blue4)" }}>{busy === c.id ? "Reading…" : "Run"}</span>
      </Button>)}
      {filter && !matches.length && <p>No matching definitions</p>}
    </div>
    {error && <p role="alert" style={{ color: "var(--red4)" }}>{error}</p>}
    {answer && choice && <div aria-live="polite" className="mt-3 p-3 rounded" style={{ background: "var(--bg-2)" }}>
      <div className="flex flex-wrap gap-2 items-baseline">
        <strong style={{ fontSize: 22 }}>{display(answer.value)}</strong>
        {answer.total != null && <span>of {display(answer.total)}{answer.total > 0
          ? ` (${formatPreciseNumber(Number(answer.value) / answer.total, { style: "percent", maximumFractionDigits: 2 })})` : ""}</span>}
        {answer.unit && <span>{answer.unit}</span>}
        <span>{choice.label}</span>
        <span className="ml-auto aug-fs-xs" style={{ color: "var(--t3)" }}>{result?.time}</span>
      </div>
      <p style={{ overflowWrap: "anywhere" }}>{answer.conditions?.map(c =>
        `${c.path} ${c.op === "eq" ? "=" : c.op} ${c.values?.map(display).join(", ") ?? (c.value === undefined ? "" : display(c.value))}`
      ).join(" and ") || answer.why}</p>
      <p style={{ color: "var(--t2)" }}>{choice.tables.map(t => t.includes(".") ? t : choice.schema + "." + t).join(", ")}</p>
      {answer.caveats?.map(c => <p key={c}>{c}</p>)}
      <details className="mt-2"><summary style={{ cursor: "pointer" }}>Show SQL</summary>
        <pre className="aug-fs-sm" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{answer.sql}</pre>
      </details>
      {answer.receipt && <AnswerComparison initialId={answer.receipt} />}
    </div>}
  </section>;
}
