"use client";

/**
 * AugTable — Ant Design Table wired to Pramanyx's dark design tokens.
 *
 * Usage (raw SQL results):
 *   <SqlResultTable columns={["id","name","revenue"]} rows={rows} />
 *
 * Usage (typed data):
 *   <AugTable<MyRow> columns={antColumns} dataSource={data} />
 *
 * A result (`SqlResultTable`) is drawn as a grid — the Spreadsheets grid's line on every cell's edge (2026-11-09) —
 * and each of its columns carries a ▾ that sorts and filters the rows on the page (`components/query/ColumnFilterMenu`).
 */

import { ResultsGrid } from "@/components/query/ResultsGrid";
import { NumberedPager } from "@/components/dashboards/NumberedPager";
import React, { useEffect, useMemo, useState } from "react";
import { Table, ConfigProvider, theme, type ThemeConfig } from "antd";
import type { TableProps, TableColumnsType } from "antd";
import { cleanLabel, formatCount, formatMoney, formatTableNumber, formatPercent, displayCellValue } from "@/lib/format";
import { isMoneyColumn, columnCurrencySymbol, currencyFromColumn,
  unconfirmedCurrencyNote } from "@/lib/orgSettings";
import { sqlRowObjects } from "@/lib/sqlTable";
import { PERCENT_POINTS, percentScales, unitWords } from "@/lib/columnUnits";
import { useOrgSettings } from "@/lib/useOrgSettings";
import { rawCells, TableActions } from "@/components/TableActions";
import { useRowHeight } from "@/lib/look";
import { tokenColor, tokenPx } from "@/lib/tokenColor";
import { useThemeStamp } from "@/lib/useThemeStamp";
import type { TokenName } from "@/lib/tokenFallback";
import { GRID_HEAD_TOKEN, GRID_LINE_TOKEN } from "@/lib/gridLines";
import {
  columnKind, filteredWords, isFiltering, keptRows, sortRows,
  type ColumnFilter, type ColumnSort,
} from "@/lib/query/columnFilter";

import { Button } from "@/components/ui/button";

import { Badge } from "@/components/ui/badge";
import { TONE_BADGE, withSignals, type TableSignal } from "@/lib/tableSignals";

// ── Pramanyx tokens for Ant Design — READ from the live token sheet ────────────
// Ant's theme tokens must be real colours (it derives shades in script), so it cannot be
// handed `var(--bg-0)`. Both skins are built from the page's own tokens instead, read through
// `lib/tokenColor.ts` — which also turns a Radix step into sRGB, since on a wide-gamut screen
// a step is `color(display-p3 …)` and Ant's parser makes black of that. The grid is read
// again whenever <html> changes skin or look (`useThemeStamp`), so it follows a person's
// accent, grey and radius like everything else. Off the page the values are
// `lib/tokenFallback.ts`: the same steps at the default look.

// Selected-row hover: a stronger tint of the selection wash — no dedicated token.
const ROW_SELECTED_HOVER: Record<"dark" | "light", string> = {
  dark: "rgba(90, 159, 214, 0.22)",
  light: "rgba(31, 119, 180, 0.16)",
};

/** `grid`: a result's cells, drawn as the Spreadsheets grid draws them — its line on every edge and its head's ground
 *  (`lib/gridLines.ts`). Without it, a list of things: hairline rows, the head a step down. */
function buildAntTheme(mode: "dark" | "light", grid = false, rowHeight = 36): ThemeConfig {
  const v = (name: TokenName) => tokenColor(name, mode);
  return {
    algorithm: mode === "light" ? theme.defaultAlgorithm : theme.darkAlgorithm,
    token: {
      // Backgrounds
      colorBgBase:          v("--bg-0"),
      colorBgContainer:     v("--bg-1"),
      colorBgElevated:      v("--bg-2"),
      colorBgLayout:        v("--bg-0"),
      // Borders (hairlines)
      colorBorder:          v("--b1"),
      colorBorderSecondary: v("--b0"),
      colorSplit:           v("--b0"),
      // Text
      colorText:            v("--t1"),
      colorTextSecondary:   v("--t2"),
      colorTextDescription: v("--t3"),
      colorTextDisabled:    v("--t4"),
      // Brand (interaction accent)
      colorPrimary:         v("--blue3"),
      colorPrimaryHover:    v("--blue4"),
      // Misc — the page's own face and the row size every table has (2026-11-20: a cell is 13 on every page). The face was
      // written 'Inter', a name the self-hosted font is never registered under, so these tables fell back to the system face.
      fontSize:             13,
      fontFamily:           "var(--font-ui)",
      borderRadius:         tokenPx("--r2", 6),   // the Theme's radius, as a control wears it
      borderRadiusSM:       tokenPx("--r1", 4),
      controlHeight:        30,
      lineWidth:            1,
    },
    components: {
      Table: {
        // Header
        headerBg:           v(grid ? GRID_HEAD_TOKEN : "--bg-3"),
        headerColor:        v(grid ? "--t1" : "--t2"),
        headerSortActiveBg: v(grid ? GRID_HEAD_TOKEN : "--bg-3"),
        headerSortHoverBg:  v("--bg-4"),
        headerSplitColor:   v(grid ? GRID_LINE_TOKEN : "--b1"),
        // Rows
        rowHoverBg:         v("--bg-hover"),
        rowSelectedBg:      v("--bg-sel"),
        rowSelectedHoverBg: ROW_SELECTED_HOVER[mode],
        bodySortBg:         v("--bg-1"),
        // Borders — every edge of every cell, in a grid
        borderColor:        v(grid ? GRID_LINE_TOKEN : "--b0"),
        // Cell sizing
        cellFontSize:       12,
        cellPaddingInline:  14,
        // A 20px line padded to the person's Rows height (32 · 36 · 44px, 2026-11-10), as the other tables are.
        cellPaddingBlock:   Math.max(4, Math.round((rowHeight - 20) / 2)),
      },
      Pagination: {
        colorBgContainer:   v("--bg-1"),
        itemActiveBg:       v("--bg-sel"),
      },
    },
  };
}

// ── Helpers ──────────────────────────────────────────────────────────────────

const ORDINAL_COL = /\bid\b|_id$|^id$|id$|Id$|ID$/i;
// …and a part of a whole, `contribution_to_total_change` (theLook's deep report, 2026-12-10: it read "$0.15")
const SHARE_COL   = /pct|percent|share|rate|ratio|proportion|(?:of|to)_total/i;
// Temporal/grouping KEY columns (departure_month=6, departure_quarter=2, year=2024). These are
// labels, not measures: summing them is meaningless and metric-formatting turns a year into
// "2.02K" (and a `yr` column read "2,019", theLook's deep answer, 2026-11-30). Treat as identifiers — render the raw value and exclude from the Σ totals.
const DIMENSION_KEY_COL = /(?<![a-z])(?:year|yr|yyyy|fy|quarter|qtr|month|week|weekday|dow|day_of_week|hour|fiscal_period|period_no)(?![a-z])/i;

/** A present cell's words as the table shows them, and whether they are a figure (set in tabular numerals). The cells
 *  and the checklist of a column's values in its ▾ menu read the same words. */
function cellText(col: string, v: unknown, unit?: string): { text: string; figure: boolean } {
  const s = String(v);
  // What the answer SAYS a column is comes before any guess from its name (`unitWords`, the one rule a figure reads too).
  const said = unitWords(v, unit, { preservePrecision: true });
  if (said !== null) return { text: said, figure: true };
  // Percentage columns: stored ratio (|v|≤1) ×100, else already a percentage.
  if (SHARE_COL.test(col)) {
    const n = Number(v);
    if (!isNaN(n)) return { text: formatPercent(n, 1), figure: true };
  }
  // Monetary columns — to the cent, with the currency symbol when one is known. A column that names
  // its own currency (refund_chf → CHF) overrides the workspace default. 359,224.30 read "359,224.3"
  // (2026-10-02): an amount that drops its last zero reads unlike the cents beside it.
  if (isMoneyColumn(col)) {
    const money = Number(v);
    if (!isNaN(money) && s.trim() !== "") return { text: formatMoney(money, columnCurrencySymbol(col)), figure: true };
  }
  // Large / numeric cells — the FULL number with separators, never K/M/B: a column is read
  // down, and a per-row magnitude suffix makes two cells incomparable at a glance. Skip key
  // columns (ids + temporal grouping keys) so a month "6" or year "2024" renders raw.
  const n = Number(v);
  if (!isNaN(n) && !ORDINAL_COL.test(col) && !DIMENSION_KEY_COL.test(col) && s.trim() !== "") {
    return { text: formatTableNumber(n), figure: true };
  }
  // Collapse a DATE_TRUNC'd midnight timestamp ("2025-04-01 00:00:00") to its date.
  return { text: displayCellValue(s), figure: false };
}

function fmt(col: string, v: unknown, unit?: string): React.ReactNode {
  if (v == null) {
    return <span style={{ color: "var(--t3)", userSelect: "none" }}>—</span>;
  }
  const { text, figure } = cellText(col, v, unit);
  return figure ? <span style={{ fontVariantNumeric: "tabular-nums" }}>{text}</span> : text;
}

// ── Core AugTable component ──────────────────────────────────────────────────

export function AugTable<T extends object = Record<string, unknown>>(
  { grid = false, ...props }: TableProps<T> & {
    /** Draw every cell's edges as the Spreadsheets grid does — a result's cells. A list of things leaves it off. */
    grid?: boolean;
  },
) {
  // Re-read the tokens whenever <html> changes skin or look: the stamp is its attributes.
  const stamp = useThemeStamp();
  const mode = stamp.startsWith("light") ? "light" : "dark";
  // eslint-disable-next-line react-hooks/exhaustive-deps -- the stamp IS the dependency: tokens are read from the page
  const rowHeight = useRowHeight();
  const antTheme = useMemo(() => buildAntTheme(mode, grid, rowHeight), [mode, stamp, grid, rowHeight]);
  return (
    <ConfigProvider theme={antTheme}>
      <Table<T>
        size="small"
        showSorterTooltip={false}
        bordered={grid}
        {...props}
      />
    </ConfigProvider>
  );
}

// ── SqlResultTable — converts raw SQL columns/rows ───────────────────────────

interface SqlResultTableProps {
  columns: string[];
  rows: unknown[][];
  maxHeight?: number;
  /** Extra column overrides, keyed by column name */
  columnOverrides?: Record<string, Partial<TableColumnsType<Record<string, unknown>>[number]>>;
  /** Show the "Σ Totals" on/off toggle (when there's at least one summable column). Default true. */
  totals?: boolean;
  /** Max rendered width (px) per cell — long text truncates with an ellipsis + tooltip. Default 320. */
  maxColWidth?: number;
  /** Names the CSV a reader downloads from the table's Copy / CSV actions. Default "table". */
  name?: string;
  /** What the answer says each column is — `{sale_total: "currency:USD", share: "percent"}` — before any name guess. */
  columnUnits?: Record<string, string> | null;
  /** The table's signals (`lib/tableSignals.ts`): a column's values drawn as badges, or a new column worked out by rules
   *  over the others — added to the rows before anything reads them, so sort, the ▾ menu, Copy and CSV read them too. */
  signals?: TableSignal[] | null;
  /** A row the reader can pick (a dashboard's table that filters the page by its row): each row is then a stop in the tab
   *  order, and Enter or Space picks it as a click does. Called with the row's place in `rows`, whatever is sorted. */
  onRowPick?: (row: number) => void;
  faded?: (row: number) => boolean;
  renderCell?: (value: unknown, col: number, row: number) => React.ReactNode;
  cellStyle?: (value: unknown, col: number) => React.CSSProperties;
  header?: (column: string) => string;
  typeHints?: boolean;
  pageSize?: number;
  tile?: { more: boolean };

}

export function SqlResultTable({
  columns: givenColumns,
  rows: givenRows,
  maxHeight = 320,
  columnOverrides,
  totals = true,
  maxColWidth = 320,
  name = "table",
  columnUnits: givenUnits,
  signals = null,
  onRowPick, typeHints, faded, renderCell, cellStyle, header = cleanLabel, pageSize = 100, tile,
}: SqlResultTableProps) {
  const signed = useMemo(() => withSignals(givenColumns, givenRows as unknown[][], signals), [givenColumns, givenRows, signals]);
  const columns = signed.columns;
  const rows = signed.rows as SqlResultTableProps["rows"];
  // what each column is, with every share column read at ONE scale for the whole column (`percentScales`)
  const columnUnits = useMemo(() => percentScales(columns, rows as unknown[][], givenUnits, SHARE_COL),
    [columns, rows, givenUnits]);
  // Re-render when org settings change (currency/date) so the inline cell formatting
  // below re-reads them — tables previously read at render but never subscribed.
  useOrgSettings();
  // Each column's ▾ — its two sorts, a checklist of its values, a condition — over all the rows. Every caller
  // shows a result's rows, so every one has it (measured 2026-11-09: the visual builder, a chat answer, a report's
  // exhibits, the catalog's and the Configure tab's samples, an object's linked rows, the fact-check, a chart card's
  // table, the calibration classes); a table of one row has nothing to sort or narrow, and draws none.
  const filterable = rows.length > 1;
  const [showTotals, setShowTotals] = useState(false);
  // Sort and filter across all pages by column position.
  const [sort, setSort] = useState<ColumnSort | null>(null);
  const [colFilters, setColFilters] = useState<Record<number, ColumnFilter | undefined>>({});
  const [page, setPage] = useState(1);
  const shape = JSON.stringify(columns);
  useEffect(() => { setSort(null); setColFilters({}); }, [shape]);
  useEffect(() => { setPage(1); }, [shape, sort, colFilters, givenRows.length]);

  // Each column's kind — text, number or date — for its sort, its conditions and the words of both.
  const kinds = useMemo(() => columns.map((_c, i) => columnKind(rows.map(r => (r as unknown[])[i]))), [columns, rows]);
  const filtering = Object.values(colFilters).some(isFiltering);
  // The rows on screen, by position in `rows`: the filters keep them, the sort orders them.
  const shownIdx = useMemo(
    () => sortRows(rows, filtering ? keptRows(rows, colFilters, kinds) : rows.map((_r, i) => i), sort, kinds),
    [rows, colFilters, kinds, sort, filtering],
  );
  const shownRows = useMemo(() => shownIdx.map(i => rows[i] as unknown[]), [shownIdx, rows]);

  // Per-column summable detection, over every row; the sums over the rows shown — a total under a filtered table
  // adds up what is above it, and says so.
  // Summable = every non-blank value is numeric, and the column is not an
  // identifier (id/_id) nor a share/percent/rate column (summing those is meaningless).
  const summable = useMemo(
    () =>
      columns.map((col, idx) => {
        if (ORDINAL_COL.test(col) || SHARE_COL.test(col) || DIMENSION_KEY_COL.test(col)) return false;
        if (["percent", "ratio", "pp", PERCENT_POINTS].includes(columnUnits?.[col] ?? "")) return false;   // a share, or a gap between two, adds up to nothing
        let saw = false;
        for (const r of rows) {
          const v = (r as unknown[])[idx];
          if (v == null || v === "") continue;
          if (isNaN(Number(v))) return false;
          saw = true;
        }
        return saw;
      }),
    [columns, rows, columnUnits],
  );
  const sums = useMemo(
    () => summable.map((ok, idx) => (ok ? shownRows.reduce((a, r) => (r[idx] == null || r[idx] === "" ? a : a + Number(r[idx])), 0) : null)),
    [summable, shownRows],
  );
  const hasSummable = summable.some(Boolean);
  const firstTextCol = summable.findIndex(s => !s);

  const showToggle = totals && hasSummable && rows.length > 0;
  const clearAll = () => setColFilters({});
  const pages = Math.max(1, Math.ceil(shownIdx.length / pageSize));
  const at = Math.min(pages, page);
  const from = (at - 1) * pageSize;
  const slice = useMemo(() => shownRows.slice(from, from + pageSize), [shownRows, from, pageSize]);
  const sourceIndex = (i: number) => shownIdx[from + i];
  const objects = useMemo(() => columnOverrides && Object.keys(columnOverrides).length ? sqlRowObjects(columns, rows) : [], [columns, rows, columnOverrides]);
  type GridRows = React.ComponentProps<typeof ResultsGrid>["rows"];

  return (
    <div className="flex min-h-0 min-w-0 flex-col gap-1.5">
      {rows.length > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          {showToggle && (<Button
            variant={showTotals ? "secondary" : "outline"} aria-pressed={showTotals} size="xs"
            onClick={() => setShowTotals(v => !v)}
            title="Show a totals row summing numeric columns"
          >
            Σ Totals {showTotals ? "on" : "off"}
          </Button>)}
          {/* Withheld is said: while a filter is on, how many rows it leaves of how many, and the way back to all. */}
          {filtering && (
            <>
              <span className="aug-fs-xs" data-testid="table-filtered" style={{ color: "var(--t2)", fontVariantNumeric: "tabular-nums" }}>
                {filteredWords(shownRows.length, rows.length)}
              </span>
              <Button variant="ghost" size="xs" onClick={clearAll} data-testid="table-clear-filters">Clear filters</Button>
            </>
          )}
          {/* The rows shown, in the order shown — every one, raw: the grid pages a hundred at a time and its header is a
              separate table. Filtered, the actions say they take the rows shown. */}
          <div className="ml-auto">
            <TableActions name={name} read={() => ({ columns, rows: rawCells(shownRows) })}
              shown={filtering ? { rows: shownRows.length, of: rows.length } : undefined} />
          </div>
        </div>
      )}
      <ResultsGrid columns={columns} rows={slice as GridRows} maxHeight={maxHeight}
        columnFilters={filterable ? {
          rows: rows as GridRows,
          filterOf: i => colFilters[i],
          isFiltered: i => isFiltering(colFilters[i]),
          others: i => filtering ? keptRows(rows, colFilters, kinds, i) : undefined,
          apply: (i, _, f) => setColFilters(old => ({...old, [i]: f ?? undefined})),
          clear: i => setColFilters(old => ({...old, [i]: undefined})),
        } : undefined}
        page={{
          name, sort, maxWidth: maxColWidth, kinds, typeHints,
          onSort: (col, dir) => setSort(dir ? { col, dir } : null),
          label: (col, v) => cellText(columns[col], v, columnUnits?.[columns[col]]).text,
          header: i => header(columns[i]),
          pick: onRowPick && (i => onRowPick(sourceIndex(i))),
          faded: faded && (i => faded(sourceIndex(i))),
          cellStyle: cellStyle && ((i, j) => cellStyle(slice[i][j], j)),
          render: (i, j, value) => {
            const col = columns[j];
            const override = columnOverrides?.[col]?.render;
            if (override) return override(value, objects[sourceIndex(i)], i) as React.ReactNode;
            if (signed.tones[col] && value != null && value !== "") {
              return <Badge data-testid="table-signal" variant={TONE_BADGE[signed.tones[col][String(value)] ?? "neutral"]}>{String(value)}</Badge>;
            }
            return renderCell ? renderCell(value, j, sourceIndex(i)) : fmt(col, value, columnUnits?.[col]);
          },
          summary: showToggle && showTotals ? i => sums[i] !== null
            ? fmt(columns[i], sums[i], columnUnits?.[columns[i]])
            : i === firstTextCol ? (filtering ? "Total of those shown" : "Total") : null : undefined,
        }} />
      {!slice.length && <span className="aug-fs-sm">{filtering ? "No rows match these filters" : "No rows"}</span>}
      {pages > 1 && <div data-testid={tile ? "query-tile-pages" : "table-pages"}
        className="aug-fs-xs flex flex-wrap items-center justify-between gap-2">
        <span>{from + 1}–{from + slice.length} of {tile?.more ? "the first " : ""}{formatCount(shownRows.length)}</span>
        <NumberedPager testid={tile ? "query-tile-pager" : "table-pager"} page={at} pages={pages} onPage={setPage} />
      </div>}
      {/* Said once, beside the amounts it is about: a money column whose dataset's currency no person has
          confirmed prints plain, never under a default "$" (2026-10-23, the Olist study's Gap 14). */}
      {/* a column the answer or the page says is in a currency is not a guess, and needs no note */}
      {rows.length > 0 && columns.some(c => isMoneyColumn(c) && !currencyFromColumn(c) && !columnUnits?.[c]?.toLowerCase().startsWith("currency:"))
        && unconfirmedCurrencyNote() && (
        <span className="aug-fs-xs" data-testid="table-currency-note" style={{ color: "var(--t3)" }}>
          {unconfirmedCurrencyNote()}
        </span>
      )}
      {signed.said.length > 0 && (
        <span className="aug-fs-xs" data-testid="table-signal-said" style={{ color: "var(--t3)" }}>{signed.said.join(" ")}</span>
      )}
    </div>
  );
}
