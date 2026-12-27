"use client";
import { usePublishedRead } from "./PublishedVisuals";

/**
 * What the Metrics ledger offers as a module on a canvas (2026-12-03, the user: "Add more features to Metrics ledger… All
 * of them"), each read from what the platform already holds:
 *
 * - a metric against its declared target, scored on the server by the health scorecard's one rule (`held_to`);
 * - the groups that drove a move — the metric read by a dimension its source reaches, this period and the one before;
 * - a monitor set on a metric from its row ("tell me when it goes below…");
 * - the metrics as tiles, for a wall screen;
 * - the canvas's filters cutting every figure: each metric the engine can group read again under them, and one it cannot
 *   (a whole statement) said to be the whole, never shown as cut.
 */
import { useEffect, useMemo, useState, type CSSProperties } from "react";

import { Chip, MUTED, NUM, ROW } from "@/components/clarity/kit";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  appCall, createMonitor, getMetricDimensions, getMetrics,
  type BriefingRangeBlock, type BriefingRangeMeasure,
} from "@/lib/api";
import { changeWords, figureWords, unitOf } from "@/lib/dashboards/ledger";
import { formatCount } from "@/lib/format";
import { withUniqueKeys } from "@/lib/listKeys";
import { requestTab } from "@/lib/navigate";

/** A day moved by some days, as ISO. */
const shifted = (day: string, days: number) => new Date(Date.parse(`${day}T00:00:00Z`) + days * 86_400_000).toISOString().slice(0, 10);
const daysBetween = (a: string, b: string) => Math.round((Date.parse(`${b}T00:00:00Z`) - Date.parse(`${a}T00:00:00Z`)) / 86_400_000);

/** The day a period compared with is read as of: as old as the period itself is (its outcomes counted to the same age). */
export function sameAge(block: BriefingRangeBlock, end: string): string | undefined {
  const age = daysBetween(block.end, block.as_of);
  return age > 0 ? shifted(end, age) : undefined;
}

/** A canvas reads a rate as a fraction (`apps/metric_set.as_fraction`); the ledger writes one kept of 100 as it is kept. */
const asKept = (v: unknown, unit: string): number | null => {
  const n = typeof v === "number" ? v : typeof v === "string" && v.trim() !== "" ? Number(v) : NaN;
  if (!Number.isFinite(n)) return null;
  return unitOf(unit).kind === "percent" ? n * 100 : n;
};

// ── against its target ────────────────────────────────────────────────────────────────────────────────────────────────

const STATUS: Record<string, { words: string; tone: "up" | "amber" | "down" | "plain" }> = {
  green: { words: "On target", tone: "up" }, yellow: { words: "At risk", tone: "amber" }, red: { words: "Off target", tone: "down" },
  unknown: { words: "Not scored", tone: "plain" },
};

/** A metric against its declared target: how it stands and the target itself; nothing where it declares none. */
export function TargetCell({ m }: { m: BriefingRangeMeasure }) {
  const t = m.held_to;
  if (!t) return <span className="aug-fs-xs" style={MUTED}>No target</span>;
  const s = STATUS[t.status] ?? STATUS.unknown;
  const aim = t.direction === "higher" ? "at least" : t.direction === "lower" ? "at most" : "about";
  return (
    <span data-testid={`ledger-target-${m.metric}`} style={{ ...ROW, gap: 6, flexWrap: "nowrap", minWidth: 0 }}
      title={`Target ${aim} ${figureWords(t.value, spoken(m.unit))}${t.warning !== null ? `; at risk ${figureWords(t.warning, spoken(m.unit))} short` : ""}${t.critical !== null ? `, off target ${figureWords(t.critical, spoken(m.unit))} short` : ""}`}>
      <Chip tone={s.tone}>{s.words}</Chip>
      <span className="aug-fs-xs" style={{ ...MUTED, ...NUM }}>{figureWords(t.value, spoken(m.unit))}</span>
    </span>
  );
}

/** How far a metric is from its target, in its target's direction — what "furthest from target" sorts by. */
export function shortOfTarget(m: BriefingRangeMeasure): number {
  const t = m.held_to;
  if (!t || m.current === null) return -Infinity;
  const gap = m.current - t.value;
  const short = t.direction === "higher" ? -gap : t.direction === "lower" ? gap : Math.abs(gap);
  return t.value ? short / Math.abs(t.value) : short;
}

// ── what drove a move ─────────────────────────────────────────────────────────────────────────────────────────────────

interface Driver { group: string; now: number | null; then: number | null; moved: number }

/** A unit written as a currency's symbol ("$", theLook's revenue) read as its code, so a group's amount says its money —
 *  the Metrics page keeps the server's own words for such a figure, which a group's amount has none of. */
const CODES: Record<string, string> = { "$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY", "R$": "BRL" };
const spoken = (unit: string) => CODES[(unit ?? "").trim()] ?? unit;

/** A dimension a move is broken down by is a word a few groups share — a category, a status, a country — never a day, a
 *  number, a place on a map, or one thing's own id, name or address (2026-12-03: it opened on "Created At", a group a
 *  second). */
const IDENTIFYING = /(^|[._])(id|ids|uuid|email|first_name|last_name|name|street_address|address|postal_code|zip|phone|sku|geom)$/i;
const groupsOf = (d: { path: string; type: string }) => /^(string|text|varchar|char|bool|boolean|category)/i.test(d.type) && !IDENTIFYING.test(d.path);
/** The words most moves are read by first, as a merchandiser reads them; the rest in the order the ontology lists them. */
const FIRST = ["category", "department", "brand", "status", "traffic_source", "country", "channel", "region", "segment", "state", "gender", "city"];
const rankOf = (path: string) => { const leaf = path.split(".").pop() ?? path; const i = FIRST.indexOf(leaf); return i < 0 ? FIRST.length : i; };

/** The groups a metric's move came from: the metric read by a dimension, this period and the one before, the biggest
 *  movers first — an amount by how much of the move each group made, a rate by how far each group's rate moved. */
export function Drivers({ connectionId, schema, m, block, focus }: {
  connectionId: string; schema?: string; m: BriefingRangeMeasure; block: BriefingRangeBlock; focus?: unknown[];
}) {
  const [dims, setDims] = useState<{ path: string; label: string }[] | null>(null);
  const checked = usePublishedRead();
  const [why, setWhy] = useState("");
  const [dim, setDim] = useState("");
  const [got, setGot] = useState<{ key: string; rows: Driver[]; problem: string } | null>(null);
  useEffect(() => {
    let alive = true;
    checked(() => getMetricDimensions(m.metric, connectionId, schema)).then(d => {
      if (!alive) return;
      if (!d.groupable) { setWhy(d.why || "it cannot be grouped"); setDims([]); return; }
      const list = d.dimensions.filter(groupsOf).sort((a, b) => rankOf(a.path) - rankOf(b.path))
        .map(x => ({ path: x.path, label: x.via ? `${x.label} via ${x.via}` : x.label }));
      setDims(list);
      setDim(list[0]?.path ?? "");
    }).catch((e: unknown) => { if (alive) { setWhy(e instanceof Error ? e.message : String(e)); setDims([]); } });
    return () => { alive = false; };
  }, [m.metric, connectionId, schema, checked]);
  const key = dim ? JSON.stringify([m.metric, dim, block.key, focus ?? []]) : "";
  useEffect(() => {
    if (!key) return;
    let alive = true;
    const ask = (start: string, end: string, as_of?: string) => appCall(connectionId, "metric", {
      metric: m.metric, by: [dim], start, end, limit: 500, ...(as_of ? { as_of } : {}), ...(focus?.length ? { focus } : {}),
    });
    void checked(() => Promise.all([ask(block.start, block.end), ask(block.previous_start, block.previous_end, sameAge(block, block.previous_end))])).then(([now, then]) => {
      if (!alive) return;
      if (!now.ok || !then.ok) { setGot({ key, rows: [], problem: now.error || then.error || "It could not be read." }); return; }
      const rowsOf = (r: unknown) => {
        const a = (r ?? {}) as { rows?: unknown[][] };
        return new Map((a.rows ?? []).map(row => [String(row[0] ?? "—"), asKept(row[row.length - 1], m.unit)]));
      };
      const a = rowsOf(now.result), b = rowsOf(then.result);
      const rows = [...new Set([...a.keys(), ...b.keys()])].map(g => {
        const n = a.get(g) ?? null, t = b.get(g) ?? null;
        return { group: g, now: n, then: t, moved: (n ?? 0) - (t ?? 0) };
      }).sort((x, y) => Math.abs(y.moved) - Math.abs(x.moved));
      setGot({ key, rows, problem: "" });
    }).catch(() => { if (alive) setGot({ key, rows: [], problem: "Cannot verify access to these figures." }); });
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- read again when what it reads changes, keyed above
  }, [key, checked]);
  const shown = got && got.key === key ? got : null;
  const unit = spoken(m.unit);
  const u = unitOf(unit);
  const rate = u.kind === "share" || u.kind === "percent";
  const whole = (m.current ?? 0) - (m.previous ?? 0);
  const top = (shown?.rows ?? []).slice(0, 6);
  const widest = Math.max(1e-9, ...top.map(r => Math.abs(r.moved)));
  const moveWords = (v: number) => (rate
    ? `${v > 0 ? "▲" : v < 0 ? "▼" : ""} ${Math.abs(v * (u.kind === "share" ? 100 : 1)).toFixed(1)} pts`
    : `${v > 0 ? "+" : v < 0 ? "−" : ""}${figureWords(Math.abs(v), unit)}`);
  return (
    <div data-testid="ledger-drivers">
      <div style={{ ...ROW, gap: 8, marginBottom: 6 }}>
        <div className="aug-label">What drove it</div>
        {!!dims?.length && (
          <select aria-label="Drove it, by" value={dim} onChange={e => setDim(e.target.value)} className="aug-fs-xs"
            style={{ background: "var(--bg-2)", color: "var(--t1)", border: "1px solid var(--b1)", borderRadius: "var(--r2)", padding: "2px 6px" }}>
            {dims.map(d => <option key={d.path} value={d.path}>{d.label}</option>)}
          </select>
        )}
      </div>
      {dims === null ? <p className="aug-fs-sm" style={MUTED}>Reading what it can be broken down by…</p>
        : !dims.length ? <p className="aug-fs-sm" style={MUTED}>{`It cannot be broken down: ${why}.`}</p>
        : !shown ? <p className="aug-fs-sm" style={MUTED}>Reading each group, this period and the one before…</p>
        : shown.problem ? <p className="aug-fs-sm" role="alert" style={{ color: "var(--t2)" }}>{shown.problem}</p>
        : !top.length ? <p className="aug-fs-sm" style={MUTED}>No group has a figure in either period.</p>
        : (
          <table className="aug-fs-xs" style={{ borderCollapse: "collapse", width: "100%", maxWidth: 520 }}>
            <tbody>
              {withUniqueKeys(top, r => r.group).map(([k, r]) => (
                <tr key={k} data-testid="ledger-driver">
                  <td style={{ padding: "3px 8px 3px 0", color: "var(--t1)", whiteSpace: "nowrap", maxWidth: 180, overflow: "hidden", textOverflow: "ellipsis" }} title={r.group}>{r.group}</td>
                  <td style={{ padding: "3px 8px", ...NUM, textAlign: "right", whiteSpace: "nowrap" }}>{figureWords(r.now, unit)}</td>
                  <td style={{ padding: "3px 8px", width: "40%" }}>
                    <div style={{ height: 6, width: `${Math.max(2, (Math.abs(r.moved) / widest) * 100)}%`, borderRadius: 3,
                      background: r.moved >= 0 ? "var(--grn4)" : "var(--red4)", opacity: 0.8 }} />
                  </td>
                  <td style={{ padding: "3px 0 3px 8px", ...NUM, textAlign: "right", whiteSpace: "nowrap", color: "var(--t2)" }}>
                    {moveWords(r.moved)}
                    {!rate && whole && Math.sign(whole) === Math.sign(r.moved) ? ` · ${Math.round((r.moved / whole) * 100)}% of the move` : ""}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      {shown && !shown.problem && shown.rows.length > top.length && (
        <p className="aug-fs-xs" style={{ ...MUTED, marginTop: 4 }}>{`${formatCount(shown.rows.length - top.length)} more groups moved less.`}</p>
      )}
    </div>
  );
}

// ── watch a metric ────────────────────────────────────────────────────────────────────────────────────────────────────

/** A monitor set on a metric from its row: it is checked every morning, and says when the figure goes past the line. */
export function Watch({ connectionId, m }: { connectionId: string; m: BriefingRangeMeasure }) {
  const [side, setSide] = useState<"below" | "above">(m.better === "down" ? "above" : "below");
  const [line, setLine] = useState(m.current === null ? "" : String(Number(m.current.toPrecision(4))));
  const [state, setState] = useState<{ busy: boolean; done: string; problem: string }>({ busy: false, done: "", problem: "" });
  const create = async () => {
    const n = Number(line);
    if (line.trim() === "" || !Number.isFinite(n)) { setState({ busy: false, done: "", problem: "Enter the figure to watch for." }); return; }
    setState({ busy: true, done: "", problem: "" });
    try {
      await createMonitor({ conn_id: connectionId, name: `${m.name} ${side} ${figureWords(n, spoken(m.unit))}`, metric_name: m.metric,
        alert_on: "threshold_cross", warning_threshold: n, threshold_direction: side, check_cron: "0 8 * * *", enabled: true });
      setState({ busy: false, done: `Watching: checked every morning, and said in Monitors when it goes ${side} ${figureWords(n, spoken(m.unit))}.`, problem: "" });
    } catch (e) {
      setState({ busy: false, done: "", problem: e instanceof Error ? e.message : String(e) });
    }
  };
  const field: CSSProperties = { background: "var(--bg-2)", color: "var(--t1)", border: "1px solid var(--b1)", borderRadius: "var(--r2)", padding: "2px 6px" };
  return (
    <div data-testid="ledger-watch">
      <div className="aug-label" style={{ marginBottom: 6 }}>Watch it</div>
      {state.done ? (
        <div style={{ ...ROW, gap: 8 }}>
          <span className="aug-fs-sm" style={{ color: "var(--t2)" }}>{state.done}</span>
          <Button size="xs" variant="ghost" onClick={() => requestTab("monitors")}>Open Monitors</Button>
        </div>
      ) : (
        <div style={{ ...ROW, gap: 6 }}>
          <span className="aug-fs-sm" style={{ color: "var(--t2)" }}>Tell me when it goes</span>
          <select aria-label="Which side" value={side} onChange={e => setSide(e.target.value as "below" | "above")} className="aug-fs-sm" style={field}>
            <option value="below">below</option><option value="above">above</option>
          </select>
          <div style={{ width: 110 }}>
            <Input aria-label="The figure to watch for" value={line} onChange={e => { setLine(e.target.value); setState(s => ({ ...s, problem: "" })); }} />
          </div>
          <Button size="xs" variant="secondary" disabled={state.busy} onClick={() => void create()}>{state.busy ? "Setting…" : "Watch"}</Button>
          {state.problem && <span className="aug-fs-xs" role="alert" style={{ color: "var(--red4)" }}>{state.problem}</span>}
        </div>
      )}
    </div>
  );
}

// ── tiles ─────────────────────────────────────────────────────────────────────────────────────────────────────────────

/** The metrics as tiles: each its figure, its move against the period before, its trend and where it stands on its target.
 *  A tile chosen opens the metric in its row. */
export function Tiles({ rows, previous, spark, onOpen, picked }: {
  rows: BriefingRangeMeasure[]; previous: string; spark: (m: BriefingRangeMeasure) => React.ReactNode;
  onOpen: (m: BriefingRangeMeasure) => void; picked?: string | null;
}) {
  return (
    <div data-testid="ledger-tiles" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(200px, 1fr))", gap: 10 }}>
      {rows.map(m => {
        const c = changeWords(m, "previous");
        const good = m.better ? (c.dir > 0) === (m.better === "up") : null;
        return (
          <Button key={m.metric} variant="ghost" data-testid={`ledger-tile-${m.metric}`} onClick={() => onOpen(m)}
            style={{ textAlign: "left", background: picked === m.metric ? "var(--bg-3)" : "var(--bg-2)", border: "1px solid var(--card-edge)",
              borderRadius: "var(--r3)", padding: "10px 12px", height: "auto", color: "var(--t1)", display: "flex", flexDirection: "column",
              alignItems: "stretch", gap: 4, minWidth: 0, whiteSpace: "normal" }}>
            <span className="aug-fs-sm" style={{ color: "var(--t2)", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>{m.name}</span>
            <span className="aug-fs-lead" style={{ fontWeight: 600, ...NUM }}>{figureWords(m.current, m.unit, m.current_text)}</span>
            <span className="aug-fs-xs" style={{ ...NUM, color: c.dir === 0 || good === null ? "var(--t3)" : good ? "var(--grn4)" : "var(--red4)" }}
              title={c.why ?? `vs ${previous}`}>{`${c.text} vs ${previous}`}</span>
            <span style={{ ...ROW, gap: 8, justifyContent: "space-between" }}>{spark(m)}{m.held_to && <TargetCell m={m} />}</span>
          </Button>
        );
      })}
    </div>
  );
}

// ── the canvas's filters, cutting every figure ────────────────────────────────────────────────────────────────────────

/** The period's figures read again under the canvas's filters: each metric the engine can group, for this period, the one
 *  before (at the same age) and a year earlier; a whole statement cannot be cut and keeps the whole's figure, named in
 *  `whole`. Null while there is no filter, or while it is read. */
export function useCut(connectionId: string, block: BriefingRangeBlock | null, focus: unknown[] | undefined):
  { block: BriefingRangeBlock | null; whole: string[]; reading: boolean; problem: string } {
  const [structured, setStructured] = useState<Set<string> | null>(null);
  const checked = usePublishedRead();
  useEffect(() => {
    if (!focus?.length) return;
    let alive = true;
    checked(() => getMetrics(connectionId)).then(ms => { if (alive) setStructured(new Set(ms.filter(m => m.structured).map(m => m.name))); })
      .catch(() => { if (alive) setStructured(new Set()); });
    return () => { alive = false; };
  }, [connectionId, focus?.length, checked]);
  const names = useMemo(() => (block && structured ? block.measured.map(m => m.metric).filter(n => structured.has(n)) : []), [block, structured]);
  const key = focus?.length && block && structured ? JSON.stringify([block.key, focus, names]) : "";
  const [got, setGot] = useState<{ key: string; values: Record<string, Record<string, unknown>>; problem: string } | null>(null);
  useEffect(() => {
    if (!key || !block) return;
    let alive = true;
    const windows: [string, string, string, string | undefined][] = [["current", block.start, block.end, undefined],
      ["previous", block.previous_start, block.previous_end, sameAge(block, block.previous_end)],
      ...(block.last_year_start && block.last_year_end
        ? [["last_year", block.last_year_start, block.last_year_end, sameAge(block, block.last_year_end)] as [string, string, string, string | undefined]] : [])];
    if (!names.length) { setGot({ key, values: {}, problem: "" }); return; }
    void checked(() => Promise.all(windows.map(([, start, end, as_of]) => appCall(connectionId, "metric",
      { metrics: names, start, end, focus, ...(as_of ? { as_of } : {}) })))).then(outs => {
      if (!alive) return;
      const bad = outs.find(o => !o.ok);
      if (bad) { setGot({ key, values: {}, problem: bad.error ?? "The figures could not be cut by the filter." }); return; }
      const values: Record<string, Record<string, unknown>> = {};
      outs.forEach((o, i) => {
        const r = (o.result ?? {}) as { columns?: string[]; rows?: unknown[][] };
        const row = r.rows?.[0] ?? [];
        values[windows[i][0]] = Object.fromEntries((r.columns ?? []).map((c, j) => [c, row[j]]));
      });
      setGot({ key, values, problem: "" });
    }).catch(() => { if (alive) setGot({ key, values: {}, problem: "Cannot verify access to these figures." }); });
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- keyed above
  }, [key, checked]);
  if (!focus?.length || !block) return { block, whole: [], reading: false, problem: "" };
  const now = got && got.key === key ? got : null;
  if (!now) return { block: null, whole: [], reading: true, problem: "" };
  if (now.problem) return { block, whole: [], reading: false, problem: now.problem };
  const cut = new Set(names);
  const measured = block.measured.map(m => {
    if (!cut.has(m.metric)) return m;
    const cur = asKept(now.values.current?.[m.metric], m.unit);
    const prev = asKept(now.values.previous?.[m.metric], m.unit);
    const ly = asKept(now.values.last_year?.[m.metric], m.unit);
    const rel = (a: number | null, b: number | null) => (a === null || b === null || !b ? null : (a - b) / Math.abs(b));
    return { ...m, current: cur, previous: prev, last_year: ly, rel: rel(cur, prev), rel_last_year: rel(cur, ly),
      current_text: undefined, previous_text: undefined, last_year_text: undefined, held_to: m.held_to ? { ...m.held_to, status: "unknown" as const } : m.held_to };
  });
  return { block: { ...block, key: `${block.key}|cut:${JSON.stringify(focus)}`, measured }, whole: block.measured.filter(m => !cut.has(m.metric)).map(m => m.name),
    reading: false, problem: "" };
}
