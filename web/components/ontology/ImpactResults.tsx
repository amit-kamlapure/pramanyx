import type { LinkImpact } from "@/lib/objectTypes";
import { countNoun, formatPreciseNumber } from "@/lib/format";
import { AnswerComparison } from "../AnswerComparison";

function numberText(value: string | null | undefined) {
  if (value == null) return "NULL";
  const n = Number(value);
  if (!Number.isFinite(n) || String(n) !== value) return value;
  return formatPreciseNumber(n, {maximumSignificantDigits: 17});
}

export function ImpactResults({ impact, linkName }: { impact: LinkImpact; linkName?: string }) {
  return <section aria-label="Metric impact" className="aug-fs-sm"
    style={{ display: "grid", gap: 6, padding: "10px 0", borderTop: "1px solid var(--b1)", color: "var(--t1)" }}>
    <strong>Metric impact{linkName && " · " + linkName}</strong>
    {impact.items.length > 0 && <span style={{color:"var(--t2)"}}>
      Projected values if you add this join to each metric. Saved SQL stays unchanged.
    </span>}
    {impact.items.map(item => <div key={item.metric} style={{display:"grid", gap: 4, padding: 10,
      background:"var(--bg-2)", borderRadius:"var(--r2)", fontVariantNumeric:"tabular-nums"}}>
      <div style={{display:"flex", gap:8, flexWrap:"wrap", alignItems:"baseline"}}>
        <strong>{item.name}</strong><span>v{item.version}</span>
        {item.basis && <>
          <strong style={{marginLeft:"auto"}}>{numberText(item.before)} → {numberText(item.after)} {item.unit}</strong>
          <span className={item.delta === "0" ? "aug-tag aug-tag-gray" : "aug-tag aug-tag-amber"}>
            {item.delta == null ? "No numeric change available" : item.delta === "0" ? "Unchanged"
              : (item.delta.startsWith("-") ? "" : "+") + numberText(item.delta)}
          </span>
        </>}
      </div>
      {item.reason && <span>{item.reason}</span>}
      {item.basis && <span className="aug-fs-xs" style={{color:"var(--t2)"}}>
        {item.basis === "replay" ? "Replayed " + item.origin?.toLowerCase() + " · frozen source " + item.source + " · current target keys"
          : "Live estimate · no frozen replay"}
      </span>}
      {!!item.schedules?.length && <span>Related schedules · {item.schedules.join(", ")}</span>}
      {!!item.cards && <span>{countNoun(item.cards, "card")} with this metric name on the connection</span>}
      {item.receipt && <details><summary style={{cursor:"pointer"}}>Saved answer · {item.recorded == null ? "Unavailable" : numberText(item.recorded)}</summary>
        <AnswerComparison initialId={item.receipt} /></details>}
    </div>)}
    {impact.notes.map((note,i) => <span key={i}>{note}</span>)}
  </section>;
}
