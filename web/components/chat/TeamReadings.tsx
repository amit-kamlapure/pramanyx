"use client";

import { Fragment, useId, useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";
import { Segmented } from "@/components/ui/segmented";
import { SelectField } from "@/components/ui/select";
import { formatCount, formatPreciseNumber } from "@/lib/format";
import styles from "./TeamReadings.module.css";

type Props = { columns: string[]; rows: unknown[][] };
type Reading = {
  index: number;
  label: string;
  value: number | null;
  display: string;
  search: string;
};
type Series = {
  source: string;
  unit: string;
  breakdown: string;
  points: Reading[];
  low: number;
  high: number;
};

const PREVIEW = 6;
const precise = (n: number) => formatPreciseNumber(n, { maximumSignificantDigits: 17 });

// Matched groups alternate sources. Keep the original sequence of rows while
// sharing a scale only across the same source, unit and breakdown.
function seriesOf({ columns, rows }: Props) {
  const sourceAt = columns.indexOf("Source");
  const unitAt = columns.indexOf("Unit");
  const groupAt = columns.indexOf("Group");
  const fields = columns[1] === "Field";
  const series = new Map<string, Series>();
  rows.forEach((row, index) => {
    const source = sourceAt < 0 ? "" : String(row[sourceAt] ?? "");
    const unit = String(row[unitAt] ?? "");
    const reading = String(row[0] ?? "");
    const group = row[groupAt];
    const breakdown = group == null ? "" : reading;
    const label = group == null ? reading.replaceAll("_", " ") : String(group);
    const value = typeof row[1] === "number" && Number.isFinite(row[1]) ? row[1] : null;
    const display = fields ? [row[1], row[2]].join(" · ") : value === null ? String(row[1] ?? "—") : precise(value);
    const key = JSON.stringify([source, unit, breakdown]);
    let block = series.get(key);
    if (!block) {
      block = { source, unit, breakdown, points: [], low: 0, high: 0 };
      series.set(key, block);
    }
    if (value !== null) {
      block.low = Math.min(block.low, value);
      block.high = Math.max(block.high, value);
    }
    block.points.push({ index, label, value, display, search: [...row, label, display].join(" ").toLowerCase() });
  });
  return [...series.values()];
}

// Restore adjacent runs after filtering. Only an explicit sort may regroup rows.
function answerOrder(series: Series[]) {
  const ordered = series.flatMap(block => block.points.map(point => ({ block, point })))
    .sort((a, b) => a.point.index - b.point.index);
  const runs: Series[] = [];
  let previous: Series | undefined;
  for (const { block, point } of ordered) {
    if (block !== previous) runs.push({ ...block, points: [] });
    runs[runs.length - 1].points.push(point);
    previous = block;
  }
  return runs;
}

// Only the server's matched result can establish a pair. The mapping registry
// also has an Identity column, but contains fields and statuses, not values.
function matchedGroups(columns: string[], rows: unknown[][], series: Series[]) {
  const identity = columns.indexOf("Identity");
  const group = columns.indexOf("Group");
  if (identity < 0 || group < 0 || columns[0] !== "Reading" || columns[1] !== "Value" || series.length !== 2) return null;
  const [a, b] = series;
  const title = rows[0][identity];
  if (!title || !a.source || !b.source || a.source === b.source || a.points.length !== b.points.length ||
      rows.some(row => row[identity] !== title || typeof row[group] !== "string")) return null;
  const right = new Map(b.points.map(p => [p.label, p]));
  const groups = [];
  for (const left of a.points) {
    const partner = right.get(left.label);
    if (!partner) return null;
    right.delete(left.label);
    groups.push({ label: left.label, cells: [left, partner] });
  }
  return { title: String(title), groups };
}

function byValue(a: Reading, b: Reading, order: string) {
  if (a.value === null || b.value === null) return Number(a.value === null) - Number(b.value === null);
  return order === "high" ? b.value - a.value : a.value - b.value;
}

function byLabel(a: { label: string }, b: { label: string }) {
  return a.label.localeCompare(b.label, undefined, { numeric: true });
}

function Bar({ value, low, high }: { value: number; low: number; high: number }) {
  // Normalize first so a domain spanning opposite finite extremes cannot overflow.
  const magnitude = Math.max(-low, high) || 1;
  const extent = high / magnitude - low / magnitude || 1;
  const zero = -low / magnitude / extent * 100;
  const size = value / magnitude / extent * 100;
  return (
    <span aria-hidden className={styles.track}>
      <span className={styles.bar} style={{
        left: Math.max(0, zero + Math.min(0, size)) + "%",
        width: Math.abs(size) + "%",
        background: low >= 0 ? "var(--chart-1)" : value < 0 ? "var(--red3)" : "var(--grn3)",
      }} />
      <span className={styles.zero} style={{ left: zero + "%" }} />
    </span>
  );
}

function Filter({ field, values, value, onChange }: {
  field: "source" | "unit"; values: string[]; value: string; onChange: (key: string) => void;
}) {
  if (values.length < 2) return null;
  return (
    <SelectField aria-label={`Filter by ${field}`} value={value} onChange={e => onChange(e.target.value)}>
      <option value="">All {field}s</option>
      {values.map((text, i) => (
        <option key={i} value={String(i)}>{text || `No ${field} supplied`}</option>
      ))}
    </SelectField>
  );
}

export function TeamReadings({ columns, rows }: Props) {
  const id = useId();
  const series = useMemo(() => seriesOf({ columns, rows }), [columns, rows]);
  const match = useMemo(() => matchedGroups(columns, rows, series), [columns, rows, series]);
  const [expanded, setExpanded] = useState(false);
  const [view, setView] = useState<"chart" | "values">(match ? "values" : "chart");
  const [query, setQuery] = useState("");
  const [source, setSource] = useState("");
  const [unit, setUnit] = useState("");
  const [order, setOrder] = useState("original");
  const [sortSide, setSortSide] = useState(0);
  const [selected, setSelected] = useState<number | null>(null);
  const sources = [...new Set(series.map(s => s.source))];
  const units = [...new Set(series.map(s => s.unit))];
  const privateResult = columns.includes("Source");
  const sortableRows = series.some(s => s.points.length > 1);
  const sortable = sortableRows || sources.length > 1 || units.length > 1;
  const numeric = series.some(s => s.points.some(p => p.value !== null));
  const chart = numeric && view === "chart";
  const terms = query.trim().toLowerCase().split(/\s+/);
  const sides = series.map((_, i) => i).filter(i =>
    (!source || series[i].source === sources[Number(source)]) &&
    (!unit || series[i].unit === units[Number(unit)]));
  if (order === "source") sides.sort((a, b) => series[a].source.localeCompare(series[b].source));
  if (order === "unit") sides.sort((a, b) => series[a].unit.localeCompare(series[b].unit));
  const valueSort = order === "low" || order === "high";
  const sortIndex = sides.includes(sortSide) ? sortSide : sides[0];
  // Search the visible cells together. Sorting a value moves the entire pair.
  const groups = match?.groups.filter((pair, i) => sides.length && (expanded
    ? terms.every(term => sides.some(side => pair.cells[side].search.includes(term)))
    : i < PREVIEW)) ?? [];
  if (order === "label") groups.sort(byLabel);
  if (valueSort) groups.sort((a, b) => byValue(a.cells[sortIndex], b.cells[sortIndex], order));
  const filtered = match ? [] : sides.flatMap(i => {
    const block = series[i];
    // Filter a copy, keeping the full scale and the source row identity intact.
    const points = block.points.filter(p => expanded
      ? terms.every(term => p.search.includes(term))
      : p.index < PREVIEW);
    if (!points.length) return [];
    if (order === "label") points.sort(byLabel);
    if (valueSort) points.sort((a, b) => byValue(a, b, order));
    return [{ ...block, points }];
  });
  const visible = order === "original" ? answerOrder(filtered) : filtered;
  const count = match ? groups.length : visible.reduce((n, block) => n + block.points.length, 0);
  const total = match?.groups.length ?? rows.length;
  const noun = match ? "group" : "reading";
  const changed = Boolean(query || source || unit || order !== "original");
  function reset() {
    setQuery("");
    setSource("");
    setUnit("");
    setOrder("original");
    setSortSide(0);
    setSelected(null);
  }
  function inspect(point: Reading) {
    return (
      <div key={point.index} id={`${id}-row-${point.index}`} role="region"
        aria-label={`Source row ${point.index + 1} · ${point.label}`} className={`${styles.detail} aug-fs-sm`} ref={revealDetail}>
        <strong>Source row {formatCount(point.index + 1)}</strong>
        <dl>
          {columns.map((column, i) => (
            <div key={i}>
              <dt>{column}</dt>
              <dd>{String(rows[point.index][i] ?? "") || "—"}</dd>
            </div>
          ))}
        </dl>
      </div>
    );
  }

  return (
    <section className={styles.workspace} aria-label="Team readings" data-testid="team-readings">
      <div className={styles.toolbar}>
        {numeric ? <Segmented<"chart" | "values"> label="Reading view" value={view} onChange={setView} options={[
          { value: "chart", label: <><Icon name="chart" />Chart</> },
          { value: "values", label: <><Icon name="list" />Values</> },
        ]} /> : <strong className="aug-fs-ui">{columns[1] === "Field" ? "Matching fields" : "Readings"}</strong>}
        <Button type="button" variant="outline" aria-expanded={expanded} aria-controls={id}
          onClick={() => { reset(); setExpanded(!expanded); }}>
          <Icon name={expanded ? "restore" : "expand"} />
          {expanded ? "Collapse" : "Expand"}
        </Button>
      </div>
      {privateResult && (
        <div className={`${styles.privacy} aug-fs-sm`}>
          <Icon name="lock" /> Private result · excluded from shared history
        </div>
      )}
      <div id={id}>
        {expanded && (
          <div className={styles.filters}>
            <Input type="search" aria-label={match ? "Filter groups" : "Filter readings"} placeholder={match ? "Filter groups…" : "Filter readings…"}
              leading={<Icon name="search" />} value={query} onChange={e => setQuery(e.target.value)} />
            <Filter field="source" values={sources} value={source} onChange={setSource} />
            <Filter field="unit" values={units} value={unit} onChange={setUnit} />
            {sortable && (
              <SelectField aria-label="Sort readings" value={order} onChange={e => setOrder(e.target.value)}>
                <option value="original">Answer order</option>
                {sortableRows && numeric && <option value="high">Highest first</option>}
                {sortableRows && numeric && <option value="low">Lowest first</option>}
                {sortableRows && <option value="label">Label A–Z</option>}
                {sources.length > 1 && <option value="source">Source A–Z</option>}
                {units.length > 1 && <option value="unit">Unit A–Z</option>}
              </SelectField>
            )}
            {match && valueSort && sides.length > 1 && (
              <SelectField aria-label="Sort by source" value={sortIndex} onChange={e => setSortSide(Number(e.target.value))}>
                {sides.map(side => <option key={side} value={side}>By {series[side].source}</option>)}
              </SelectField>
            )}
          </div>
        )}
        <div className={`${styles.status} aug-fs-sm`}>
          <span role="status">
            {count !== total && `${formatCount(count)} of `}
            {formatCount(total)} {noun}{total === 1 ? "" : "s"}
          </span>
          {expanded && changed && <Button type="button" variant="link" onClick={reset}>Reset</Button>}
          {count > 0 && <span>{match ? "Select a value to inspect" : "Select a row to inspect"}</span>}
        </div>
        {series.length > 1 && (chart || (!match && expanded && sortableRows)) && (
          <p className={`${styles.note} aug-fs-sm`}>
            {chart && (match ? "Each column has its own scale." : "Scales are separate by source, unit and breakdown. ")}
            {!match && expanded && sortableRows && "Values and labels sort within each section."}
          </p>
        )}
        {!count && <p className="aug-fs-ui py-3">No {noun}s match these filters.</p>}
        <div className={expanded ? styles.scroll : undefined} key={JSON.stringify([order, sortSide, query, source, unit, expanded])}>
          {match && count > 0 && (
            <table className={`${styles.pairs} aug-fs-chrome`} aria-label={`Matched readings by ${match.title}`}>
              <thead>
                <tr>
                  <th scope="col" aria-sort={order === "label" ? "ascending" : undefined}>
                    {match.title} {order === "label" && <Icon name="sortasc" />}
                  </th>
                  {sides.map(side => {
                    const block = series[side];
                    return (
                      <th key={side} scope="col" aria-sort={valueSort && side === sortIndex
                        ? order === "high" ? "descending" : "ascending" : undefined}>
                        {block.source} {valueSort && side === sortIndex && <Icon name={order === "high" ? "sortdesc" : "sortasc"} />}
                        <span className="block aug-fs-sm">{[block.breakdown, block.unit].filter(Boolean).join(" · ")}</span>
                      </th>
                    );
                  })}
                </tr>
              </thead>
              <tbody>
                {groups.map(pair => {
                  const active = sides.map(side => pair.cells[side]).find(p => p.index === selected);
                  return (
                    <Fragment key={pair.cells[0].index}>
                      <tr>
                        <th scope="row">{pair.label}</th>
                        {sides.map(side => {
                          const block = series[side];
                          const point = pair.cells[side];
                          const open = point === active;
                          return (
                            <td key={point.index}>
                              <Button type="button" variant="secondary" className={styles.cell}
                                style={{ justifyContent: "flex-start" }}
                                aria-label={`Inspect ${pair.label} · ${block.source} · ${block.breakdown} · ${point.display} ${block.unit}`}
                                aria-expanded={open} aria-controls={open ? `${id}-row-${point.index}` : undefined}
                                onClick={() => setSelected(open ? null : point.index)}>
                                <span>{point.display} <Icon name={open ? "chevu" : "chevd"} size={12} /></span>
                                {chart && point.value !== null && <Bar value={point.value} low={block.low} high={block.high} />}
                              </Button>
                            </td>
                          );
                        })}
                      </tr>
                      {active && <tr><td colSpan={sides.length + 1}>{inspect(active)}</td></tr>}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          )}
          {visible.map(block => (
            <div key={block.points[0].index} className={styles.section}>
              {(privateResult || block.breakdown || series.length > 1) && (
                <div className={`${styles.caption} aug-fs-sm`}>
                  {privateResult && <strong><Icon name="db" /> {block.source || "Source not supplied"}</strong>}
                  {block.breakdown && <span>{block.breakdown}</span>}
                  {units.length > 1 && <span>{block.unit || "Unit not supplied"}</span>}
                  {chart && block.high !== block.low && (
                    <span className={styles.range}>{precise(block.low)} to {precise(block.high)}</span>
                  )}
                </div>
              )}
              {block.points.map(point => {
                const open = selected === point.index;
                const detailId = `${id}-row-${point.index}`;
                return (
                  <div key={point.index} className={styles.row}>
                    <Button type="button" variant="secondary" className={styles.reading}
                      style={{ justifyContent: "space-between" }}
                      aria-expanded={open} aria-controls={open ? detailId : undefined}
                      onClick={() => setSelected(open ? null : point.index)}>
                      {(block.source || block.breakdown) && (
                        <span className="sr-only">{[block.source, block.breakdown].filter(Boolean).join(" · ")} </span>
                      )}
                      <span className={styles.labels}>
                        <span className="aug-fs-ui">{point.label}</span>
                        <strong className="aug-fs-ui">{point.display}{block.unit && ` ${block.unit}`}</strong>
                        <Icon name={open ? "chevu" : "chevd"} size={13} />
                      </span>
                      {chart && point.value !== null && <Bar value={point.value} low={block.low} high={block.high} />}
                    </Button>
                    {open && inspect(point)}
                  </div>
                );
              })}
            </div>
          ))}
        </div>
        {!expanded && total > PREVIEW && (
          <Button type="button" variant="link" onClick={() => setExpanded(true)}>
            Show all {formatCount(total)} {noun}s <Icon name="chevd" />
          </Button>
        )}
      </div>
    </section>
  );
}

// The chart and the transcript can both scroll. Reveal the new content in
// both without moving a row that's already fully visible.
function revealDetail(detail: HTMLDivElement | null) {
  detail?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
}
