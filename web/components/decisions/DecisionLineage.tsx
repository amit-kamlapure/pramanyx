"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { useReaderWorkspace } from "@/lib/useReaderWorkspace";
import {
  columnRecipients, decisionTrace, type ColumnTrace, type DecisionTrace, type LineageEdge,
} from "@/lib/decisionLineage";

const missing: Record<string, string> = {
  reads: "Column coverage incomplete", input_version: "Input version unavailable",
  metric_used: "No metric recorded", chart_intent: "No chart type recorded",
  executed_sql: "Transformation unavailable", relied_on: "Claim unavailable",
  "warrant:run": "Answer unavailable", "warrant:claim": "Supporting claim unavailable",
};

function label(node: string) {
  const split = node.indexOf(":");
  const ref = node.slice(split + 1);
  switch (node.slice(0, split)) {
    case "missing": return missing[ref] ?? "Evidence unavailable";
    case "input_version": return `Input version ${ref}`;
    case "visualization": return `Chart type · ${ref.split("/").pop()?.replaceAll("_", " ")}`;
    case "metric": return `Metric · ${ref}`;
    case "transformation": return `SQL transformation · ${ref}`;
    case "answer": return `Answer · ${ref}`;
    case "investigation": return `Investigation for answer · ${ref}`;
    case "finding": return `Finding for answer · ${ref}`;
    case "delivery": return ({ team: "Team conversation", mission: "Mission conversation", slack_post: "Slack post",
      finding_share: "Shared finding", answer_correction: "Slack answer correction",
      email: "Email", notify: "Notification trigger", recommendation: "Recommendation",
      review_question: "Review question" } as Record<string, string>)[ref] ?? "Delivery";
    case "claim": return `Claim · ${ref}`;
    case "decision": return `Decision · ${ref}`;
    default: return ref;
  }
}

function Links({ edges }: { edges: LineageEdge[] }) {
  return <ul className="grid gap-2" aria-label="Lineage links">
    {edges.map(e => (
      <li key={JSON.stringify([e.source, e.target, e.relation, e.status])}>
        <strong>{e.status === "verified" ? "Verified" : e.status === "inferred" ? "Inferred" : "Missing"}</strong>
        {" · "}{label(e.source)} → {label(e.target)}
        {e.relation === "shared_answer" && " · Shared in conversation"}
        {e.relation === "mission_answer" && e.target.startsWith("recipient:") && " · Shared in a mission"}
        {e.relation === "slack_direct" && " · Linked Slack direct message"}
        {e.relation === "correction_direct" && " · Linked Slack correction"}
        {e.relation === "confirmed_delivery" && " · Transport confirmed"}
        {e.relation === "investigation_delivery" && " · Email cites the investigation"}
      </li>
    ))}
  </ul>;
}

export function DecisionLineage({ id }: { id: string }) {
  const workspace = useReaderWorkspace();
  if (workspace === null) return <span role="alert">Sign in again to review lineage.</span>;
  return <ReaderTrace key={JSON.stringify([workspace, id])} id={id} />;
}

// A sealed reply confirms its answer. The selected input may still be inferred.
function verifiedFrom(column: string, edges: LineageEdge[]) {
  const verified = new Set([column]);
  const next = new Map<string, string[]>();
  for (const edge of edges) {
    if (edge.status !== "verified") continue;
    if (!next.has(edge.source)) next.set(edge.source, []);
    next.get(edge.source)!.push(edge.target);
  }
  for (const node of verified) {
    for (const target of next.get(node) ?? []) verified.add(target);
  }
  return verified;
}

function ReaderTrace({ id }: { id: string }) {
  const [trace, setTrace] = useState<DecisionTrace>();
  const [reverse, setReverse] = useState<ColumnTrace>();
  const [selected, setSelected] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function load(column = "", save = false) {
    setBusy(true);
    setError("");
    setReverse(undefined);
    setSelected(column);
    try {
      if (column) setReverse(await columnRecipients(id, column));
      else setTrace(await decisionTrace(id, save));
    } catch {
      setTrace(undefined);
      setError(save ? "Could not save lineage. Check write access." : "Lineage unavailable. Check your access and try again.");
    } finally {
      setBusy(false);
    }
  }

  const columns = [...new Set(trace?.edges.filter(e => e.source.startsWith("column:")).map(e => e.source))];
  const recipients = [...new Set(reverse?.edges.filter(e => e.target.startsWith("recipient:")).map(e => e.target))];
  const verified = verifiedFrom(selected, reverse?.edges ?? []);

  return <section aria-label="Decision lineage" className="grid gap-2" style={{ overflowWrap: "anywhere" }}>
    <div className="flex flex-wrap gap-2">
      <Button variant="secondary" size="xs" disabled={busy} onClick={() => void load()}>
        {trace ? "Refresh lineage" : "Trace source columns"}
      </Button>
      {trace && !trace.saved && <Button size="xs" variant="outline" disabled={busy}
        onClick={() => void load("", true)}>Save lineage</Button>}
      {trace?.saved && <span role="status">Lineage saved without recipients</span>}
    </div>
    {busy && <span role="status">Checking lineage…</span>}
    {error && <span role="alert">{error}</span>}
    {trace && <>
      {(trace.truncated || reverse?.truncated) && <strong>Partial trace. A record limit was reached.</strong>}
      {columns.length ? <>
        <strong>Choose a source column to see recipients for this decision</strong>
        <div className="flex flex-wrap gap-2">
          {columns.map(column => <Button key={column} size="xs" variant="secondary" disabled={busy}
            aria-pressed={column === selected} onClick={() => void load(column)}>{label(column)}</Button>)}
        </div>
      </> : <span>No source columns are available to you.</span>}
      {reverse && <div className="grid gap-2" aria-live="polite">
        <strong>Recipients for {label(selected)}</strong>
        {recipients.length ? <ul>{recipients.map(r => <li key={r}>
          <span>{label(r)}</span> · {verified.has(r) ? "Verified path" : "Inferred path"}
        </li>)}</ul>
          : <span>No eligible recipients found in the records available to you.</span>}
        {reverse.withheld && <span>Some recipients or delivery links are unavailable.</span>}
        <small>A sealed reply identifies the answer. Delivery records cite an investigation or finding and may omit the audience. Neither proves readership.</small>
      </div>}
      <small>Missing links can reflect access limits or incomplete records. Arrows run from evidence to its use.</small>
      <Links edges={reverse?.edges ?? trace.edges} />
    </>}
  </section>;
}
