import { cleanLabel } from "./format";
import { percentScales, type ColumnUnits } from "./columnUnits";
import { currencyFromColumn } from "./orgSettings";
import { isIdLike, rateParts, TOO_FEW_TO_COMPARE } from "@/components/charts/columnRoles";

type Grid = { columns: string[]; rows: unknown[][]; column_units?: ColumnUnits | null };
const numeric = (v: unknown) => (typeof v === "number" || typeof v === "string") &&
  /^[+-]?(?:\d+\.?\d*|\.\d+)$/.test(String(v).trim()) && Number.isFinite(Number(v));
const missing = (v: unknown) => v == null || v === "NULL";
const total = /^(?:overall|(?:grand )?total(?:\s+\([^()]+\))?|all)$/i;
const key = (s: string) => s.toLowerCase().trim().replace(/[ -]+/g, "_");

// Some older answers shipped a column of printable bars. Never estimate the
// numbers from glyph lengths. Keep the unprojected query on the source drawer.
export function withoutTextCharts<T extends Grid>(grid: T): T {
  const keep = grid.columns.flatMap((name, i) => {
    const named = /(?:^|[ _])(?:bar[s]?|sparkline|histogram|chart|blocks?)(?:[ _]|$)/i.test(name);
    const bars = grid.rows.some(r => typeof r[i] === "string" &&
      (/[▁-█▓▒░]{2,}/u.test(r[i]) || (named && /[▁-█▓▒░]|[#*=]{3,}/u.test(r[i]))));
    return bars ? [] : [i];
  });
  if (keep.length === grid.columns.length) return grid;
  return { ...grid, columns: keep.map(i => grid.columns[i]), rows: grid.rows.map(r => keep.map(i => r[i])) };
}

function unit(grid: Grid, i: number) {
  const c = grid.columns[i];
  const code = currencyFromColumn(c);
  return grid.column_units?.[c] || (code ? "currency:" + code.toUpperCase() : "");
}

function categories(grid: Grid, forPlot = false) {
  const { columns, rows } = grid;
  if (rows.length < 2 || rows.length > 100 || rows.some(r => r.length !== columns.length) ||
      new Set(columns.map(key)).size !== columns.length) return null;
  let dims = columns.flatMap((name, i) => !(/(?:^|_)(?:controls|checks)$/.test(key(name)) &&
      rows.filter(r => !missing(r[i])).length === 1 && rows.some(r => /^\{/.test(String(r[i])))) &&
    rows.some(r => !missing(r[i]) && !numeric(r[i])) &&
    rows.some(r => r[i] !== rows[0][i]) ? [i] : []);
  if (forPlot && dims.length > 1) {
    // A date or other metadata present only on the overall row is not a
    // grouping field. Preserve it in the source and leave real splits alone.
    const labels = dims.filter(i => rows.every(r => !missing(r[i])) &&
      rows.filter(r => total.test(String(r[i]).trim())).length === 1);
    if (labels.length === 1) {
      const detail = rows.filter(r => !total.test(String(r[labels[0]]).trim()));
      dims = dims.filter(i => detail.some(r => !missing(r[i])));
    }
  }
  let dim = dims[0];
  if (forPlot && dims.length === 2) {
    // A row type can repeat the total marker already in the category.
    // Ignore it only for plotting, and only if all detail rows share one type.
    const marker = dims.find(i => /^(row_type|row_kind)$/.test(key(columns[i])));
    if (marker === undefined) return null;
    dim = dims[0] === marker ? dims[1] : dims[0];
    const isTotal = (v: unknown) => total.test(String(v).trim());
    if (!rows.some(r => isTotal(r[marker])) ||
        rows.some(r => missing(r[marker]) || isTotal(r[marker]) !== isTotal(r[dim])) ||
        new Set(rows.filter(r => !isTotal(r[marker])).map(r => r[marker])).size !== 1) return null;
  } else if (dims.length !== 1) return null;
  const labels = rows.map(r => String(r[dim] ?? "").trim());
  if (new Set(labels).size !== rows.length || labels.some(s => !s || s === "NULL")) return null;
  // A combined result can carry both a total and a check against that total.
  // Neither is a peer. Preserve both rows (including any discrepancy) in the table.
  const totals = labels.filter(label => total.test(label)).length;
  const check = /^(?:control|reconciliation)(?:[ _-]+(?:delta|difference|residual)(?:$|\s*[:(])|\s*[:(].*\b(?:minus|difference|delta|residual)\b)/i;
  const peers = rows.filter((_, i) => !total.test(labels[i]) && !(totals && check.test(labels[i])));
  return peers.length >= 2 && totals <= 1 && rows.length - peers.length - totals <= 1 ? { dim, peers } : null;
}

// Require one direct plotting instruction and a unique field. A measure
// mentioned elsewhere in the question is not necessarily the requested plot.
function requestedMeasure(question: string, columns: string[], dim: number) {
  if (!question) return;
  const requests = [...question.matchAll(/(?:^|[.!?,;:]|\b(?:please|then|and|also|can you|could you))\s*(?:plot|graph|chart|visuali[sz]e)\s+(?:the\s+)?([^.!?;:]+)/gi)];
  if (requests.length !== 1) return;
  const [what, by] = requests[0][1].split(/\s+(?:by|across|over)\s+/i);
  if (by) {
    const group = key(by.split(/\s+and\s+/i)[0].replace(/^the\s+/i, ""));
    const dimension = key(columns[dim]);
    if (dimension !== group && !dimension.endsWith("_" + group)) return;
  }
  const field = key(what);
  const matches = columns.flatMap((column, i) => {
    if (i === dim || isIdLike(column)) return [];
    const name = key(column);
    const stem = currencyFromColumn(name) ? name.slice(0, -4) : name.replace(/_(pct|percent|pp)$/, "");
    return field === name || field === stem || field === stem + "s" ? [i] : [];
  });
  if (matches.length === 1) return matches[0];
}

/** Select only plottable columns. Exact figures and totals stay in the table.
 * The normal Viz store owns the spec, renderer, editor and preferences. */
export function comparisonChart(grid: Grid, question = "") {
  const groups = categories(grid, true);
  if (!groups) return null;
  const { dim, peers } = groups;
  const names = grid.columns.map(key);
  const measures = names.flatMap((_, i) => i !== dim && peers.every(r => numeric(r[i])) ? [i] : []);
  // A reconciliation may have a single per-category change and several
  // checks populated only on its total row. Keep those checks in the table.
  const onlySummaryChecks = measures.length === 1 && peers.length < grid.rows.length &&
    grid.columns.every((_, i) => i === dim || i === measures[0] || peers.every(r => missing(r[i])));
  if (measures.length < 2 && !onlySummaryChecks) return null;
  const series = (indices: number[]) => ({
    columns: [grid.columns[dim], ...indices.map(i => grid.columns[i])],
    rows: peers.map(r => [r[dim], ...indices.map(i => Number(r[i]))]),
    chartType: indices.length === 2 ? "grouped_bar" : "bar",
    columnUnits: Object.fromEntries(indices.filter(i => unit(grid, i)).map(i => [grid.columns[i], unit(grid, i)])),
  });
  let requested = requestedMeasure(question, grid.columns, dim);
  // A comparison may carry dates and audit deltas on its total row.
  // Prefer a single measured rate with an accompanying point difference
  // over a sparse baseline gap or the check itself. Verify the parts.
  if (requested === undefined && grid.rows.length > peers.length &&
      !/\b(?:plot|graph|chart|visuali[sz]e)\b/i.test(question) &&
      names.some((k, i) => /(?:^|_)reconciliation(?:_|$)/.test(k) && peers.every(r => missing(r[i])))) {
    const rates = measures.filter(i => {
      if (!/_(?:pct|percent)$/.test(names[i])) return false;
      const stem = names[i].replace(/_(?:pct|percent)$/, "");
      return names.some((k, j) => k.startsWith(stem + "_") &&
        /^(?:gap|difference|diff|change|delta)_pp(?:_|$)/.test(k.slice(stem.length + 1)) && peers.some(r => numeric(r[j])));
    });
    if (rates.length === 1 && rateParts(grid.columns, peers, measures).some(p => p.rate === rates[0])) {
      requested = rates[0];
    }
  }
  if (requested !== undefined && measures.includes(requested)) {
    const chart = series([requested]);
    const field = grid.columns[requested];
    const part = rateParts(grid.columns, peers, measures).find(p => p.rate === requested);
    if (!chart.columnUnits[field]) {
      const scale = part?.scaled ? "percent-points"
        : part && peers.every(r => Number(r[requested]) >= 0 && Number(r[requested]) <= 1) ? "ratio"
        : percentScales(chart.columns, chart.rows, null, /_(?:pct|percent)$/i)[field];
      // With no unit or supporting parts, 0.5 pct could mean 0.5% or 50%.
      // Leave ambiguous shorthand on the query's own numeric scale.
      if (scale && (part || scale !== "ratio" || peers.some(r => Math.abs(Number(r[requested])) > 1))) {
        chart.columnUnits[field] = scale;
      }
    }
    // Keep the checked parts when Viz needs them to flag a small sample.
    if (part && peers.some(r => Number(r[part.den]) < TOO_FEW_TO_COMPARE)) {
      const fields = [dim, requested, part.num, part.den];
      chart.columns = fields.map(i => grid.columns[i]);
      chart.rows = peers.map(r => fields.map(i => r[i]));
    }
    if (chart.columnUnits[field] === "pp") {
      return { ...chart, custom: { yTitle: cleanLabel(field).replace(/ Pp$/i, "") + " (pp)" } };
    }
    return chart;
  }
  // An explicit swing can be accompanied by its directional components
  // and several reconciliation deltas. Keep those as table evidence.
  const changes = measures.filter(i => /(^|_)(shift|delta|change|difference|swing|adjustment)(_|$)/.test(names[i])
    && !/(^|_)(pct|percent|rate|rank|residual|reconciliation|check|absolute|abs)(_|$)/.test(names[i]));
  const hasSwing = changes.some(i => /(^|_)swing(_|$)/.test(names[i]));
  const delta = changes.filter(i => !hasSwing || !/(^|_)(incoming|outgoing)_change(_|$)/.test(names[i]));

  // Pair opposite versions of the same measure, never two unrelated amounts.
  const pairs: number[][] = [];
  for (const i of measures) {
    if (/^(?:total|overall)_|(?:^|_)(?:gap|rank|delta|difference)(?:_|$)/.test(names[i])) continue;
    const cutoff = /^day_(\d+)_(.+)$/.exec(names[i]);
    if (cutoff) {
      for (const j of measures) {
        const later = /^day_(\d+)_(.+)$/.exec(names[j]);
        if (later && later[2] === cutoff[2] && Number(later[1]) > Number(cutoff[1]) &&
            unit(grid, i) === unit(grid, j)) pairs.push([i, j]);
      }
      continue;
    }
    const tag = /(^|_)(gross|before|original|uncapped|same)(?=_|$)/.exec(names[i]);
    if (!tag) continue;
    if (tag[2] === "same" && !/(?:^|_)(?:rate|pct|percent)(?:_|$)/.test(names[i])) continue;
    const opposite: Record<string, string[]> = { gross: ["net", "retained"], before: ["after"], original: ["adjusted"], uncapped: ["capped"], same: ["any"] };
    for (const other of opposite[tag[2]]) {
      const j = names.indexOf(names[i].replace(tag[0], tag[1] + other));
      if (measures.includes(j) && unit(grid, i) === unit(grid, j)) pairs.push([i, j]);
    }
  }
  if (pairs.length !== 1) {
    // A display alias can repeat the signed series beside the exact reconciliation.
    // Project it once only when every value and unit agrees.
    const [first, ...others] = delta;
    if (delta.length && peers.some(r => Number(r[first]) < 0) &&
        others.every(i => unit(grid, i) === unit(grid, first) &&
          peers.every(r => String(r[i]) === String(r[first])))) return series([first]);
    return null;
  }
  const pair = pairs[0];
  const percent = pair.every(i => /(?:^|_)(?:pct|percent)$/.test(names[i]));
  const amountUnit = unit(grid, pair[0]) || (percent ? "percent-points" : "");
  const amount = amountUnit.startsWith("currency:") ? "Amount (" + amountUnit.slice(9) + ")" :
    percent ? "Percentage" : "Value";
  const labels = pair.map(i => {
    const name = currencyFromColumn(names[i]) ? names[i].slice(0, -4) : names[i];
    // The shared percentage axis already carries the unit.
    return cleanLabel((percent ? name.replace(/_(pct|percent)$/, "") : name).replace(/^subset_/, ""));
  });
  if (labels[0] === labels[1] || ["measure", key(amount)].includes(names[dim])) return null;
  return {
    chartType: "grouped_bar",
    columns: [grid.columns[dim], "Measure", amount],
    rows: peers.flatMap(r => pair.map((i, j) => [r[dim], labels[j], Number(r[i])])),
    columnUnits: amountUnit ? { [amount]: amountUnit } : {},
  };
}

type Finding = Grid & { row_count: number; chart_type: string; chart_config?: Record<string, unknown>;
  error?: string; trust_caveat?: string | null; stat_note?: string; exhibit?: unknown };

// A second numeric result is redundant only if every named series and every
// category value is already present, at the same unit and category grain.
function keysFor(grid: Finding, peersOnly = false) {
  if (grid.chart_type !== "auto" || grid.chart_config?.x || grid.chart_config?.y || grid.exhibit ||
      grid.error || grid.trust_caveat || grid.stat_note || grid.rows.length !== grid.row_count) return [];
  const groups = categories(grid);
  if (!groups) return [];
  const { dim } = groups;
  return grid.columns.flatMap((c, i) => {
    if (i === dim) return [];
    const pts = (peersOnly ? groups.peers : grid.rows).map(r => [r[dim], missing(r[i]) ? null : String(r[i])]);
    return [JSON.stringify([key(grid.columns[dim]), key(c), unit(grid, i), pts.sort()])];
  });
}

export function visibleResults<T extends Finding>(items: T[]) {
  const clean = items.map(withoutTextCharts);
  const keys = clean.map(g => keysFor(g));
  const peers = clean.map(g => keysFor(g, true));
  return clean.flatMap((grid, i) => {
    const stripped = grid !== items[i];
    if (stripped && !grid.rows.some(r => r.some(numeric)) && !grid.error && !grid.trust_caveat && !grid.stat_note) return [];
    const duplicate = keys[i].length && keys.some((other, j) =>
      (other.length > keys[i].length || (other.length === keys[i].length &&
        (clean[j].rows.length > grid.rows.length || (clean[j].rows.length === grid.rows.length && j < i)))) &&
      keys[i].every(k => other.includes(k) || peers[j].includes(k)));
    return duplicate ? [] : [{ grid, index: i }];
  });
}

/** A generated scatter or grouped series hint may represent a side-by-side comparison.
 * Honor explicit chart requests, filters and edits. Bind only the two named
 * measures, retaining the full grid, including checks, for inspection. */
export function pairedHint(grid: Grid, hint: Record<string, unknown>, question: string) {
  if (/\b(?:scatter|correlation|relationship|bubble|regression|trendline|stacked)\b/i.test(question)) return null;
  const fields = (hint.layout === "grouped" || hint.stacked === false) && Array.isArray(hint.series) && hint.series.length === 2
    ? [hint.category, ...hint.series.map(s => typeof s === "string" ? s : s?.field)]
    : [hint.color ?? hint.label, hint.x, hint.y];
  if (!fields.every((c): c is string => typeof c === "string" && grid.columns.includes(c))) return null;
  const positions = fields.map(c => grid.columns.indexOf(c));
  const filter = hint.filter as {field?: string; oneOf?: unknown[]; operator?: string; value?: unknown} | undefined;
  let data = grid.rows;
  if (filter) {
    const index = grid.columns.indexOf(filter.field ?? "");
    if (index < 0) return null;
    const { oneOf, operator, value } = filter;
    if (Array.isArray(oneOf) && Object.keys(filter).length === 2) {
      data = data.filter(r => oneOf.includes(r[index]));
    } else if (operator === ">" && numeric(value) && Object.keys(filter).length === 3) {
      data = data.filter(r => numeric(r[index]) && Number(r[index]) > Number(value));
    } else return null;
  }
  const exclude = hint.exclude as Record<string, unknown[]> | undefined;
  if (exclude && (Object.keys(exclude).length !== 1 || !Array.isArray(exclude[fields[0]]))) return null;
  const categoriesToSkip = hint.exclude_categories ?? [];
  if (!Array.isArray(categoriesToSkip)) return null;
  data = data.filter(r => !categoriesToSkip.includes(r[positions[0]]) && !exclude?.[fields[0]].includes(r[positions[0]]));
  const pair = comparisonChart({ columns: fields, rows: data.map(r => positions.map(i => r[i])), column_units: grid.column_units });
  return pair?.chartType === "grouped_bar" ? pair : null;
}

// A saved Markdown section can be a second chart, even if the grid is clean.
// Remove the drawing and its scale key, preserving the surrounding narrative.
export function chartFreeProse(text: string) {
  const bars = /[▀-▟■▪●▮]{2,}|^.*\S[ \t]+([#*=|])\1{3,}/m;
  if (!bars.test(text)) return text;
  return text.replace(/```[\s\S]*?(?:```|$)/g, block => bars.test(block) ? "" : block)
    .split("\n").filter(line => !bars.test(line) && !/\b(?:each|one|per) block\b|\b(?:scale|bars?)\b.*[▀-▟]/i.test(line)).join("\n").trim();
}
