"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select";
import { getMetricDimensions, type Metric } from "@/lib/api";
import { compareMetrics, type Bound, type ComparisonResult } from "@/lib/metricComparison";
import { WORKSPACE_EVENT } from "@/lib/workspace";
import { formatFigure, formatTimestampWithOffset } from "@/lib/format";
import { ALL, homeOf, sameDataset } from "@/lib/semanticMetrics";
import detail from "./MetricDetail.module.css";
import styles from "./MetricComparison.module.css";

type Comparison = { selection: string; pair?: ComparisonResult; error?: string };

function align(reads: ComparisonResult["reads"]) {
  const rows = new Map<string, { label: string; values: unknown[] }>();
  reads.forEach(({ groups }, i) => {
    for (const [dimension, value] of groups?.rows ?? []) {
      const key = JSON.stringify(dimension);
      const row = rows.get(key) ?? { label: dimension == null ? "(missing)" : String(dimension), values: [] as unknown[] };
      if (i in row.values) throw new Error("The breakdown contains duplicate groups. Check it under Grouped.");
      row.values[i] = value;
      rows.set(key, row);
    }
  });
  return [...rows].sort(([a], [b]) => a.localeCompare(b));
}

function figure(data: Bound, value: unknown) {
  return value == null || value === "" || !Number.isFinite(Number(value)) ? "—" : formatFigure(Number(value), data.format, data.unit);
}

export function MetricComparison({ metric, metrics }: { metric: Metric; metrics: Metric[] }) {
  const peers = metrics.filter(m => m.name !== metric.name && m.status === "approved" && m.groupable &&
    m.connection === metric.connection && sameDataset(homeOf(m), homeOf(metric)));
  const [name, choose] = useState("");
  const [by, group] = useState("");
  const [options, setOptions] = useState<{ path: string; label: string }[]>([]);
  const [result, show] = useState<Comparison>();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const peer = peers.find(m => m.name === name);
  const generation = useRef(0);
  const selection = JSON.stringify([metric.connection, homeOf(metric), metric.name, metric.definition_digest,
    peer?.definition_digest, name, by]);
  const current = result?.selection === selection ? result : undefined;
  const reads = current?.pair?.reads;
  const consistency = current?.pair?.consistency;

  useEffect(() => {
    function invalidate() {
      generation.current++;
      setBusy(false);
      show(undefined);
    }
    invalidate();
    window.addEventListener(WORKSPACE_EVENT, invalidate);
    return () => {
      generation.current++;
      window.removeEventListener(WORKSPACE_EVENT, invalidate);
    };
  }, [selection]);

  useEffect(() => {
    let active = true;
    setOptions([]); group(""); setProblem(""); show(undefined);
    if (!peer) return;
    const dims = (m: Metric) => getMetricDimensions(m.name, m.connection!, homeOf(m) === ALL ? undefined : homeOf(m));
    Promise.all([dims(metric), dims(peer)]).then(([a, b]) => {
      if (active && a.entity && a.entity === b.entity) {
        setOptions(a.dimensions.filter(d => !d.via && b.dimensions.some(x => !x.via && x.path === d.path && x.type === d.type)));
      }
    }).catch(() => { if (active) setProblem("Shared breakdowns are unavailable. You can compare the totals."); });
    return () => { active = false; };
  }, [metric, peer]);

  async function compare() {
    if (!peer || busy) return;
    const request = ++generation.current;
    setBusy(true); show(undefined);
    try {
      const pair = await compareMetrics(metric, peer, by);
      if (request !== generation.current) return;
      align(pair.reads);
      show({ selection, pair });
    } catch (error) {
      if (request === generation.current) {
        show({ selection, error: error instanceof Error ? error.message : "Could not compare these metrics." });
      }
    } finally { if (request === generation.current) setBusy(false); }
  }

  if (!peers.length) return <p className="aug-fs-sm">No other approved, groupable metric in this dataset.</p>;
  return <div className={detail.panel} data-testid="metric-comparison">
    <div className={detail.controls}>
      <label className={styles.picker}>Compare with
        <SelectField aria-label="Compare with" value={peer?.name ?? ""} onChange={e => choose(e.target.value)}>
          <option value="">Choose an approved metric</option>
          {peers.map(m => <option key={JSON.stringify([homeOf(m), m.name, m.definition_digest])} value={m.name}>{m.label}</option>)}
        </SelectField>
      </label>
      <label className={styles.picker}>Breakdown
        <SelectField aria-label="Comparison breakdown" value={by} onChange={e => { group(e.target.value); show(undefined); }}>
          <option value="">Totals only</option>
          {options.map(d => <option key={d.path} value={d.path}>{d.label || d.path}</option>)}
        </SelectField>
      </label>
      <Button size="sm" variant="secondary" disabled={!peer || busy} onClick={() => void compare()}>
        {busy ? "Comparing…" : "Compare results"}
      </Button>
    </div>
    {problem && <span className="aug-fs-sm">{problem}</span>}
    {current?.error && <span role="alert" className="aug-fs-sm">{current.error}</span>}
    {reads && <>
      {consistency === "unverified" ?
        <p role="alert" className="aug-fs-sm"><strong>Source consistency unknown.</strong> The figures may reflect different versions. Check the source before using them together.</p> :
        <p className="aug-fs-sm">Both metrics and any breakdown use one {consistency === "postgres_repeatable_read" ? "PostgreSQL" : "DuckDB"} snapshot.</p>}
      <div className={styles.scroll}>
        <table className={styles.results} aria-label="Approved metric comparison">
          <thead><tr><th scope="col" className={styles.dimension}>{options.find(d => d.path === by)?.label || "Scope"}</th>
            {reads.map(({total}) => <th key={total.metric} scope="col">{total.label}</th>)}</tr></thead>
          <tbody><tr><th scope="row">Overall</th>
            {reads.map(({total}) => <td key={total.metric}><strong>{figure(total, total.rows[0][0])}</strong></td>)}</tr>
            {align(reads).map(([id,row]) => <tr key={id}><th scope="row">{row.label}</th>
              {reads.map(({total}, i) => <td key={total.metric}>{figure(total, row.values[i])}</td>)}</tr>)}</tbody>
        </table>
      </div>
      <details className={detail.calculation}>
        <summary>Definitions and exclusions</summary>
        <p className="aug-fs-sm">Each overall figure is calculated from all eligible rows. Ratios use the overall numerator and denominator.</p>
        {reads.map(({total, groups}) => {
          const plan = total.semantic_plan;
          return <section className={styles.proof} key={total.metric}>
            <strong>{total.label} · v{plan.version}</strong>
            <dl className={detail.facts}>
              <div><dt>Effective from</dt><dd>{plan.effective_from ? formatTimestampWithOffset(plan.effective_from) : "Approval date unavailable"}</dd></div>
              <div><dt>Grain</dt><dd>{[plan.aggregation_grain, groups?.semantic_plan.aggregation_grain].filter(Boolean).join(" · ")}</dd></div>
              <div className={detail.full}><dt>Formula</dt><dd>{plan.measure || total.sql}</dd></div>
              <div className={detail.full}><dt>Required filters</dt><dd>{plan.filters.join(" AND ") || (plan.dependencies.length ? "Defined by the underlying metrics" : "None beyond access policies")}</dd></div>
            </dl>
            {Array.from(new Set([...total.caveats, ...(groups?.caveats ?? [])])).map(note => <p key={note}>{note}</p>)}
          </section>;
        })}
      </details>
    </>}
  </div>;
}
