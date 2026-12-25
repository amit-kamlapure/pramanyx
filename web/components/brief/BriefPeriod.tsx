/**
 * Briefings by period (idea 3).
 *
 * The standing Briefing reads everything the platform knows; a period brief reads one
 * complete day, week, month or year and says what moved in it against the period before.
 * The range control (`BriefRange.tsx`) picks which version to read; this file holds the
 * sentence said when a period has nothing to brief on, and the table of what was MEASURED
 * for the period — every headline metric with its value, its comparison and the change,
 * and every metric that could not be measured with the reason. A missing number is said,
 * never implied.
 *
 * Values arrive formatted by the server (the same rule the brief's sentences use), so the
 * table and the narrative cannot disagree about a figure; only the change is formatted here.
 */
import type { BriefingPeriodBlock } from "@/lib/api";
import { formatVariance } from "@/lib/format";
import { SqlResultTable } from "@/components/AugTable";

/** The sentence shown when a period has nothing to brief on: which period, and why. */
export function periodUnavailable(block: Pick<BriefingPeriodBlock, "covers" | "unmeasured"> | undefined): string {
  if (!block) return "Nothing to brief on for this period.";
  const reasons = block.unmeasured.map((u) => `${u.name}: ${u.reason}`).join("; ");
  return `Nothing to brief on for ${block.covers}` + (reasons ? ` — ${reasons}.` : ": no metric moved and nothing was recorded.");
}

const COLUMN: Record<BriefingPeriodBlock["period"], string> = {
  day: "This day", week: "This week", month: "This month", year: "This year",
};

function change(m: BriefingPeriodBlock["measured"][number]): string {
  if (m.rel !== null && m.rel !== undefined) return formatVariance(m.rel);
  if (m.current_partial) return `no change stated: data covers only ${m.current_partial}`;
  if (m.previous_partial) return `no change stated: comparison covers only ${m.previous_partial}`;
  if (m.previous === null || m.previous === undefined) return "no comparison rows";
  return "no change stated";
}

export function PeriodMeasures({ block }: { block: BriefingPeriodBlock }) {
  return (
    <div className="aug-fs-sm" data-testid="period-measures" style={{ marginBottom: 14 }}>
      <div className="aug-label" style={{ marginBottom: 6 }}>
        Measured for {block.covers} · against {block.compared_with}
      </div>
      {block.lag_days > 1 && (
        <div style={{ color: "var(--t3)", marginBottom: 6 }}>
          {/* 2026-11-17 — the period is the one asked; a source still revising its days makes the newest provisional. */}
          {block.lag_source === "beyond_horizon"
            ? <>The newest {block.lag_days} days are provisional: {(block.still_moving ?? []).join(", ") || "a table"}{" "}
                {(block.still_moving ?? []).length > 1 ? "were" : "was"} still changing {block.lag_days - 1} days
                after a day ended, so their figures may still move.</>
            : <>The newest {block.lag_days} days are provisional: they are still being revised as late rows arrive
                {block.lag_source === "learned" ? ", a lag the platform measured" : ""}.</>}
        </div>
      )}
      {block.measured.length > 0 && (
        <SqlResultTable name={block.label} totals={false} header={c=>c}
          columns={["Metric",COLUMN[block.period],"Comparison","Change"]}
          rows={block.measured.map(m=>[m.name,m.current,m.previous,m.rel])}
          renderCell={(v,j,i)=> j===1 ? block.measured[i].current_text ?? "" : j===2 ? block.measured[i].previous_text ?? ""
            : j===3 ? change(block.measured[i]) : String(v)} />
      )}
      {block.unmeasured.length > 0 && (
        <ul style={{ margin: "8px 0 0", paddingLeft: 16, color: "var(--t3)" }}>
          {block.unmeasured.map((u) => (
            <li key={u.name}>Not measured: {u.name} — {u.reason}</li>
          ))}
        </ul>
      )}
    </div>
  );
}
