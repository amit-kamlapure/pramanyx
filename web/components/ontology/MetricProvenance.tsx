"use client";

/**
 * Where a definition came from, whose it is, and what disagrees with it.
 *
 * The panel a reader opens when they want to know not "what is revenue" but "WHOSE
 * revenue am I looking at". Two dashboards disagreeing about a metric is not a bug to
 * resolve quietly — it is a fact about the business, and the person reading the number is
 * entitled to see it along with the name of whoever is behind the one they got.
 *
 * The ordering it renders is not this component's opinion. `pramanyx/ontology/authority.py`
 * decides, and it puts VERIFICATION in a tier above authority: a formula that bound
 * against the live database outranks one that did not, no matter who wrote it or how many
 * teams rely on it. So the badge that matters most here is "verified", and an unverified
 * winner says so in plain words rather than wearing the same chrome as a checked one.
 */
import { useEffect, useState } from "react";

import { getMetricProvenance, type DefinitionSource, type MetricProvenance }
  from "@/lib/api";

function Badge({ tone, children }: { tone: "good" | "warn" | "mute"; children: React.ReactNode }) {
  // A tint and its text, no border (2026-11-20, borders are the exception).
  const cls = tone === "good" ? "text-emerald-300 bg-emerald-500/10"
    : tone === "warn" ? "text-amber-300 bg-amber-500/10"
    : "text-zinc-400 bg-[var(--gray-a3)]";
  return (
    <span className={`aug-fs-xs rounded px-1 py-0.5 ${cls}`}>{children}</span>
  );
}

function Claim({ d, chosen, single = false }: { d: DefinitionSource; chosen: boolean; single?: boolean }) {
  return (
    <div className={`rounded-[var(--r3)] p-2 space-y-1 ${
      chosen ? "bg-[var(--gray-a5)]" : "bg-[var(--gray-a3)]"}`}>
      <div className="flex items-center gap-2 flex-wrap">
        {chosen && !single && <Badge tone="mute">in use</Badge>}
        {/* Measured, then verified, are the tiers, so they read differently from every other chip. */}
        {d.measured && <Badge tone="good">{`an answer used it${d.measured_note ? ` · ${d.measured_note}` : ""}`}</Badge>}
        {d.verified ? <Badge tone="good">verified</Badge>
                    : <Badge tone="warn">unverified</Badge>}
        {d.certified && <Badge tone="mute">certified source</Badge>}
        {d.use_count > 0 && <Badge tone="mute">{d.use_count} uses</Badge>}
      </div>
      <code className="block aug-fs-sm font-code whitespace-pre-wrap break-words rounded px-2 py-1.5"
            style={{ background: "var(--bg-1)", color: "var(--t1)", overflowWrap: "anywhere" }}>
        {d.formula_sql}
      </code>
      <p className="aug-fs-xs" style={{ color: "var(--t2)" }}>
        {[d.source_asset, d.author, d.recorded_at?.slice(0, 10)].filter(Boolean).join(" · ")}
      </p>
      {d.verification_note && (
        <p className="aug-fs-xs" style={{ color: "var(--t2)" }}>
          {d.verification_note === "the registry carries no bind receipt"
            ? "The registry has no record of a separate database check for this formula."
            : d.verification_note}
        </p>
      )}
    </div>
  );
}

export function MetricProvenancePanel({ metricId, connectionId, schemaName }: {
  metricId: string; connectionId: string; schemaName?: string;
}) {
  const [data, setData] = useState<MetricProvenance | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    setData(null); setError(null);
    getMetricProvenance(metricId, connectionId, schemaName)
      .then(d => { if (live) setData(d); })
      .catch(e => { if (live) setError(e instanceof Error ? e.message : "could not read"); });
    return () => { live = false; };
  }, [metricId, connectionId, schemaName]);

  if (error) return <p className="aug-fs-xs text-zinc-500">Provenance unavailable: {error}</p>;
  if (!data) return <p className="aug-fs-xs text-zinc-600">Reading provenance…</p>;

  const others = data.definitions.filter(d => d !== data.chosen
    && d.formula_sql !== data.chosen?.formula_sql);

  const single = data.definitions.length === 1;
  return (
    <div className="space-y-2 pt-1">
      {/* The sentence the law wrote. Rendered verbatim: it names the asset and the
          author, and says whether the choice rests on a check or only on standing. */}
      {!single && <p className="aug-fs-xs text-zinc-400 leading-snug">{data.why}</p>}

      {data.chosen && <Claim d={data.chosen} chosen single={single} />}

      {others.length > 0 && (
        <div className="space-y-1">
          <p className="aug-fs-xs text-zinc-500">
            {others.length === 1 ? "One other definition is recorded"
                                 : `${others.length} other definitions are recorded`}
            {data.contested ? " — and it disagrees:" : ":"}
          </p>
          {others.map((d, i) => <Claim key={i} d={d} chosen={false} />)}
        </div>
      )}

      {data.known_divergent_calculations.length > 0 && (
        <div className="space-y-1">
          <p className="aug-fs-xs text-zinc-500">Known divergent calculations:</p>
          <ul className="aug-fs-xs text-zinc-500 list-disc pl-4">
            {data.known_divergent_calculations.map((k, i) => <li key={i}>{k}</li>)}
          </ul>
        </div>
      )}
    </div>
  );
}
