"use client";

/**
 * Arc BC (ROADMAP §3.67) — where an edition's numbers come from, and the question box under it.
 *
 * Every cited number and every block's "source" opens its source here, in a panel beside the page — never a pop-up:
 * what it is, how it was measured, its status, what the guards said, the SQL, and every row (Copy and CSV). Questions
 * about the edition are asked in the one Ask panel beside the page (2026-11-30), not here.
 */

import { TableActions, rawCells } from "@/components/TableActions";
import { Button } from "@/components/ui/button";
import type { EditionSource } from "@/lib/api";
import { fmtValue } from "@/lib/briefingEdition";

const KIND: Record<string, string> = {
  check: "a check the guide keeps, measured for the range and the ranges before",
  breakdown: "a breakdown the model asked for, each segment against its own usual",
  drill: "a drill a reader asked for, each segment against its own usual",
  query: "a query the model wrote, run through the guarded door",
  answer: "an answer to a question asked on this page",
  analysis: "a deep analysis the platform ran: its verdict, confidence and what it can and cannot say",
  finding: "a finding the explorer kept, with the query it rests on",
  decision: "a decision in the record: what was chosen, when it is reviewed, what the review found",
  discussion: "words a person said outside Pramanyx — in Slack, by email, in a document's comments — with who, where and when",
};
const RULE = "1px solid var(--b1)";

export function EditionEvidence({ source, used, onPick, onClose }: {
  source: EditionSource | null;
  /** Every source the page reads — listed when none is picked. */
  used: EditionSource[];
  onPick: (id: string) => void;
  onClose: () => void;
}) {
  if (!source) {
    return (
      <div data-testid="edition-evidence">
        <p className="aug-fs-sm" style={{ color: "var(--t3)", margin: "0 0 8px" }}>
          Click a cited number, or a block&apos;s “source”, to see its query here. Nothing on this page was written without one.
        </p>
        {used.map((s, i) => (
          <div key={s.id} style={{ padding: "8px 0", borderTop: RULE }}>
            <span role="button" tabIndex={0} className="aug-fs-chrome" style={{ color: "var(--t1)", cursor: "pointer" }}
              onClick={() => onPick(s.id)} onKeyDown={e => { if (e.key === "Enter") onPick(s.id); }}>{i + 1}. {s.label}</span>
            <div className="aug-fs-sm" style={{ color: "var(--t3)" }}>{KIND[s.kind] ?? s.kind} · {s.rows.length} rows</div>
          </div>
        ))}
      </div>
    );
  }
  const rows = source.rows.slice(0, 50);
  return (
    <div data-testid="edition-evidence">
      <div style={{ display: "flex", alignItems: "baseline", gap: 8 }}>
        <h3 className="aug-fs-ui" style={{ color: "var(--t1)", margin: 0, fontWeight: 600 }}>{source.label}</h3>
        <Button size="xs" variant="ghost" style={{ marginLeft: "auto" }} onClick={onClose}>All sources</Button>
      </div>
      <div className="aug-fs-xs" style={{ color: "var(--t3)", margin: "4px 0 8px" }}>
        {KIND[source.kind] ?? source.kind} · {source.status}{source.note ? ` · ${source.note}` : ""}
      </div>
      {source.caveats.length > 0 && (
        <div className="aug-fs-xs" style={{ color: "var(--amb4)", marginBottom: 6 }}>{source.caveats.join(" · ")}</div>
      )}
      {source.receipts.length > 0 && (
        <div className="aug-fs-xs" style={{ color: "var(--t3)", marginBottom: 6 }}>
          {source.receipts.length} guard{source.receipts.length === 1 ? "" : "s"} checked this query
        </div>
      )}
      {source.sql && <pre className="aug-fs-xs" style={{ whiteSpace: "pre-wrap", fontFamily: "var(--font-mono)", margin: "6px 0",
                                                         padding: 8, background: "var(--code-bg)", borderRadius: "var(--r2)", color: "var(--t2)" }}>{source.sql}</pre>}
      {source.columns.length > 0 && (
        <>
          <div style={{ display: "flex", justifyContent: "flex-end" }}>
            <TableActions name={source.label} read={() => ({ columns: source.columns, rows: rawCells(source.rows) })} />
          </div>
          <div style={{ overflowX: "auto" }}>
            <table className="aug-fs-xs" style={{ borderCollapse: "collapse", width: "100%" }}>
              <thead><tr>{source.columns.map(c => <th key={c} style={{ textAlign: "left", color: "var(--t3)", fontWeight: 500, padding: "4px 6px", borderBottom: RULE }}>{c}</th>)}</tr></thead>
              <tbody>{rows.map((r, ri) => (
                <tr key={`${ri}-${String(r[0])}`}>{r.map((v, j) => (
                  <td key={source.columns[j] ?? j} style={{ padding: "4px 6px", borderBottom: RULE, textAlign: typeof v === "number" ? "right" : "left" }}>
                    {typeof v === "number" ? fmtValue(v, source.unit) : v === null ? "—" : String(v)}</td>))}</tr>))}</tbody>
            </table>
          </div>
          {source.rows.length > rows.length && <div className="aug-fs-xs" style={{ color: "var(--t3)" }}>
            {source.rows.length - rows.length} more rows — Copy or CSV takes them all</div>}
        </>
      )}
    </div>
  );
}
