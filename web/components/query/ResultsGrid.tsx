"use client";

/**
 * SE-3 G — the results grid, now TanStack Table + Virtual behind the SE-1 seam.
 *
 * The seam existed for exactly this: SE-1 wrapped the antd `SqlResultTable` and said
 * the swap would be "a change to ONE file rather than to every caller". It was. The
 * contract above it is unchanged — `columns`, `columnsTyped`, `rows`, `maxHeight` —
 * and both things that layer owns are still owned here:
 *
 * **Nulls survive as nulls.** The typed endpoint distinguishes a SQL NULL from an
 * empty string, and that distinction is the whole reason `format:"typed"` exists.
 * NULL renders as `∅`, never as a blank cell that reads as an empty string.
 *
 * **Numerics right-align from the DECLARED type**, not from sniffing rendered text,
 * so a numeric column of all-nulls still aligns as a number.
 *
 * **Why virtualize.** The old grid mounted a DOM node per cell, so a 10k-row result —
 * which SE-3's raised limit makes ordinary — was ~100k nodes and a locked tab. Only
 * the visible window is mounted now, so cost tracks the viewport instead of the result.
 *
 * **v9, not v8.** `@tanstack/react-table@9` removed `useReactTable` and the
 * `getCoreRowModel` family; it is `useTable`, `tableFeatures({...})` with features
 * registered explicitly, `createSortedRowModel()`, and `table.FlexRender`. Written
 * from the package's own shipped docs after checking the installed exports — v8
 * idioms from memory compile to nothing here, the same way the Langfuse v2 calls did.
 */
import { pressKeys } from "@/lib/pressable";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { useRowHeight } from "@/lib/look";
import {
  createColumnHelper,
  createSortedRowModel,
  columnResizingFeature,
  columnSizingFeature,
  rowSortingFeature,
  tableFeatures,
  useTable,
} from "@tanstack/react-table";
import { useVirtualizer } from "@tanstack/react-virtual";
import { formatCount, formatNumberAs, isNumericType, namesAThing, type NumberFormat } from "@/lib/format";
import { effectiveCurrencySymbol } from "@/lib/orgSettings";
import { cellStats, selectionToTsv, statText, type Cell as StatCell } from "@/lib/query/cellStats";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { ColumnTypeIcon } from "@/components/icons/columnType";
import { CellMenu, type CellMenuTarget } from "@/components/query/CellMenu";
import { ColumnValuePicker, type LiveDistinct } from "@/components/query/ColumnValuePicker";
import { ValueViewer } from "@/components/query/ValueViewer";
import { RelatedRowsPicker } from "@/components/query/RelatedRowsPicker";
import { NULL_GLYPH } from "@/lib/query/cellMenu";
import type { RelatedJoin, RelatedJoinsAnswer, TypedColumn } from "@/lib/api";
import { Input } from "@/components/ui/input";
import { Checkbox } from "@/components/ui/checkbox";
import { ColumnFilterButton, ColumnFilterMenu } from "@/components/query/ColumnFilterMenu";
import { GRID_HEAD_BG, GRID_LINE } from "@/lib/gridLines";
import { columnKind, compareForSort, type ColumnFilter, type ColumnKind } from "@/lib/query/columnFilter";

/** The ▾ menu at each column's head speaks to the filter chips, as the right-click menu and the value picker do: the
 *  panel that owns the chips says what a column's menu filter is, which rows the OTHER chips leave (its checklist's
 *  values), and what OK and Clear do. Columns are by their position in the result. */
export interface ResultColumnFilters {
  /** Every row the run returned — the rows the chips narrow. */
  rows: readonly Cell[][];
  /** The column's own menu filter, to open the menu with. */
  filterOf: (col: number) => ColumnFilter | undefined;
  /** Whether any chip narrows by the column — its head's funnel. */
  isFiltered: (col: number) => boolean;
  /** The positions in `rows` that every chip but the column's menu filter keeps; undefined when that is every row. */
  others: (col: number) => number[] | undefined;
  /** OK: the column's menu filter, or null when it keeps every row. */
  apply: (col: number, kind: ColumnKind, filter: ColumnFilter | null) => void;
  /** Clear filter: every chip that narrows by the column. */
  clear: (col: number) => void;
}

/** The glyph for a real SQL NULL. Distinct from "" on purpose — defined beside the cell helpers (DE-5b),
 *  so the menu and the picker share it without importing the grid. */
export { NULL_GLYPH };

type Cell = string | number | boolean | null;
type Row = Record<string, Cell>;

/** Only the features this grid actually uses — v9 requires them declared, and an
 *  unregistered feature is dead weight in the table model. */
const features = tableFeatures({
  rowSortingFeature,
  sortedRowModel: createSortedRowModel(),
  columnSizingFeature,
  columnResizingFeature,
});

const helper = createColumnHelper<typeof features, Row>();

/** The sticky header's height — the scroll maths has to allow for it. Two lines when the declared
 *  types are shown under the names (DE-5a). */
const HEADER_H = 30;
/** The row-number column (DE-5a): wide enough for the row count's digits, never narrower than a glyph. */
const rowNumberWidth = (n: number) => Math.max(36, String(n).length * 8 + 20);
/** The control bar's height, which the value picker sits under. */
const CONTROL_BAR_H = 31;

// ── The data editor's own state ──────────────────────────────────────────────

/** A rectangular block of cells, in row/column indices of the RENDERED grid. */
interface Sel { r0: number; c0: number; r1: number; c1: number }

const norm = (s: Sel) => ({
  top: Math.min(s.r0, s.r1), bottom: Math.max(s.r0, s.r1),
  left: Math.min(s.c0, s.c1), right: Math.max(s.c0, s.c1),
});

/** How many rows transpose will show. Transposing a 500-row result would produce 500
 *  columns, which is not a view of anything; DataGrip transposes a page for the same
 *  reason. The cap is STATED on screen rather than silently applied. */
const TRANSPOSE_ROWS = 30;

/** A paged host filters and sorts the full result before passing a page to the grid.
 * Row positions here always address that page. SQL Editor uses the virtual viewport. */
export interface TablePage {
  name: string;
  sort: { col: number; dir: "asc" | "desc" } | null;
  onSort: (col: number, dir: "asc" | "desc" | null) => void;
  label: (col: number, value: unknown) => string;
  header: (col: number) => string;
  render: (row: number, col: number, value: unknown) => React.ReactNode;
  cellStyle?: (row: number, col: number) => React.CSSProperties;
  pick?: (row: number) => void;
  faded?: (row: number) => boolean;
  summary?: (col: number) => React.ReactNode;
  typeHints?: boolean;
  maxWidth: number;
  kinds: ColumnKind[];
}

export function ResultsGrid({
  page,
  columns,
  columnsTyped,
  rows,
  maxHeight,
  onAddFilter,
  truncated,
  fetchDistinct,
  columnSource,
  fetchRelated,
  onOpenRelated,
  columnFilters,
  onInspectColumn,
  onSelectColumn,
  footLead,
  footTail,
}: {
  page?: TablePage;
  columns: string[];
  columnsTyped?: TypedColumn[];
  rows: Cell[][];
  /** The ▾ at each column's head — sort, a checklist of the values, a condition — feeding the filter chips. Absent, the
   *  heads have none. */
  columnFilters?: ResultColumnFilters;
  /** DE-5f — the table column a result column reads, when one is known (the statement's one table, or
   *  DE-4's lineage on a joined statement); null for a column no table owns. The related-rows entry needs it. */
  columnSource?: (column: string) => { table: string; column: string } | null;
  /** DE-5f — the joins touching a column of that table, with their evidence. */
  fetchRelated?: (column: string) => Promise<RelatedJoinsAnswer>;
  /** DE-5f — open the rows on the other side of one join for one value. */
  onOpenRelated?: (join: RelatedJoin, column: string, value: Cell) => void;
  /** DE-5b/c — a phrase for the filter chips (the grammar in `lib/query/resultFilter`). Absent, the
   *  right-click menu offers only copy and open, and no column has a value picker. */
  onAddFilter?: (phrase: string) => void;
  /** DE-5c — the result was cut at its row limit, so the rows are a sample of each column. */
  truncated?: boolean;
  /** DE-5c — read a column's distinct values from the table itself; the panel provides it when the
   *  statement reads exactly one table. Resolves null when the table could not be read. */
  fetchDistinct?: (column: string) => Promise<LiveDistinct | null>;
  /** Omit to FILL the parent and scroll internally — which is what virtualization
   *  needs. The virtualizer measures the element it is told to scroll; if that
   *  element never scrolls (because an ancestor does, or because the height is
   *  effectively unbounded) it sees a viewport as tall as the data and mounts every
   *  row. Measured: 500 rows returned, 500 rows in the DOM. */
  maxHeight?: number;
  /** Open one column — by its index in `columns` — in the shell's inspector (2026-11-10, the SQL Editor mockup). Absent,
   *  the menus offer no "Inspect column". */
  onInspectColumn?: (column: number) => void;
  /** The column the selection now sits in — by its index in `columns` — so an open inspector follows the reader. */
  onSelectColumn?: (column: number) => void;
  /** When given, the grid's bar is its FOOT (2026-11-10, the SQL Editor mockup's strip under the grid): this leads it —
   *  the result's figures — and `footTail` ends it — the ways the rows leave. Absent, the bar heads the grid, as before. */
  footLead?: React.ReactNode;
  footTail?: React.ReactNode;
}) {
  // The row's height is the person's Rows setting (32 · 36 · 44px, 2026-11-10); the virtualiser sizes by it.
  const ROW_HEIGHT = useRowHeight();
  const scrollRef = useRef<HTMLDivElement>(null);
  const [sorting, setSorting] = useState<{ id: string; desc: boolean }[]>([]);
  // ── SE-6: the data-editor state ────────────────────────────────────────────
  const [sel, setSel] = useState<Sel | null>(null);
  const dragging = useRef(false);
  const [hidden, setHidden] = useState<Set<string>>(() => new Set());
  const [showColumnMenu, setShowColumnMenu] = useState(false);
  const [transposed, setTransposed] = useState(false);
  const [showValue, setShowValue] = useState(false);
  const [copied, setCopied] = useState(false);
  // SE-7 — find-on-page and go-to-row, the grid's own ⌘F / ⌘G. The result filter bar
  // above NARROWS the rows; this one MOVES you to a cell and leaves the result alone.
  // They answer different questions ("which rows match" vs "where is that value") and
  // conflating them means you cannot see a match in its context.
  const [find, setFind] = useState<string | null>(null);
  const [findIdx, setFindIdx] = useState(0);
  const [goto, setGoto] = useState<string | null>(null);
  const findRef = useRef<HTMLInputElement>(null);
  // DE-5b/c — the right-click menu and the value picker. The picker is keyed by the VISIBLE column
  // index, like the selection, so a hidden column cannot leave it pointing at the wrong one.
  const [menu, setMenu] = useState<CellMenuTarget | null>(null);
  const [picker, setPicker] = useState<number | null>(null);
  // DE-5f — the related-rows picker: which cell asked, and where the menu was.
  const [related, setRelated] = useState<{ column: string; value: Cell; x: number; y: number } | null>(null);
  // The ▾ menu open at a column's head, by the column's position in the result, under its arrow.
  const [filterMenu, setFilterMenu] = useState<{ col: number; anchor: DOMRect } | null>(null);
  // The column's ▾ menu also pins it at the left and sets how a number column is shown (the user,
  // 2026-11-09). By the column's position in the result; a display format changes what a cell shows, never what it holds.
  const [pinned, setPinned] = useState<number[]>([]);
  const [formats, setFormats] = useState<Record<number, NumberFormat>>({});
  const canRelate = !!columnSource && !!fetchRelated && !!onOpenRelated && !transposed;
  const fetchJoinsFor = useCallback(() => fetchRelated!(related!.column), [fetchRelated, related]);

  const numeric = useMemo(() => {
    const out = new Set<string>();
    for (const c of columnsTyped ?? []) if (isNumericType(c.type)) out.add(c.name);
    return out;
  }, [columnsTyped]);

  // A new result is a new grid: a selection or a hidden column carried over from the
  // previous one would point at cells that no longer exist.
  const paged = !!page;
  const shapeKey = JSON.stringify([columns, paged ? null : rows.length]);
  useEffect(() => { if (paged) { setSel(null); setShowValue(false); scrollRef.current?.scrollTo?.(0, 0); } }, [rows, paged]);
  useEffect(() => {
    setSel(null); setHidden(new Set()); setTransposed(false); setShowValue(false);
    setMenu(null); setPicker(null); setRelated(null); setFilterMenu(null); setPinned([]); setFormats({});
  }, [shapeKey]);

  // ── Transpose ──────────────────────────────────────────────────────────────
  // Column names become the first column; each source row becomes a column. Done on
  // the DATA, before the table model, so sorting/virtualization/selection all keep
  // working on whatever is on screen without knowing which way round it is.
  const view = useMemo(() => {
    if (!transposed) return { columns, rows, numeric, transposeCut: 0 };
    const take = Math.min(rows.length, TRANSPOSE_ROWS);
    const cols = ["column", ...Array.from({ length: take }, (_, i) => `row ${i + 1}`)];
    const out = columns.map((name, c) => [name, ...rows.slice(0, take).map(r => r[c])] as Cell[]);
    // Nothing is numeric in a transposed grid: every column now mixes the types of
    // whatever fields the source rows held, so right-aligning any of it would lie.
    return { columns: cols, rows: out, numeric: new Set<string>(), transposeCut: rows.length - take };
  }, [transposed, columns, rows, numeric]);

  // The columns on screen: the pinned ones first, in the order they were pinned, then the rest as the result has them.
  // A transposed grid's columns are not the result's, so nothing is pinned there.
  const visibleIdx = useMemo(() => {
    const shown = view.columns.map((_, i) => i).filter(i => !hidden.has(String(i)));
    const pins = transposed ? [] : pinned.filter(i => shown.includes(i));
    return [...pins, ...shown.filter(i => !pins.includes(i))];
  }, [view.columns, hidden, pinned, transposed]);
  const pinCount = transposed ? 0 : pinned.filter(i => visibleIdx.includes(i)).length;
  // An open inspector follows the reader: the column the selection now sits in, said once per move.
  const selCol = sel && !transposed ? visibleIdx[sel.c1] : undefined;
  const onSelectColumnRef = useRef(onSelectColumn);
  useEffect(() => { onSelectColumnRef.current = onSelectColumn; });
  useEffect(() => { if (selCol !== undefined) onSelectColumnRef.current?.(selCol); }, [selCol]);

  // DE-5a — the declared type of each column, from the typed payload: an icon before its name, as a sheet's column
  // head draws its kind (the user, 2026-11-09: "Shouldnt the data type be an icon similar to the ones in spreadsheet?"),
  // the type's own word in its title. Nothing is shown for a legacy result (it declared none) or a transposed grid (its
  // columns are not the result's).
  const typedShown = !transposed && !!columnsTyped?.length;
  const typeOf = (i: number): string => (typedShown ? (columnsTyped?.[i]?.type ?? "") : "");
  // A measure shows its thousands separators until its ▾ menu says otherwise; a column that names a thing does not
  // (the user, 2026-11-10). Display only — the title, ⌘C and every filter read the value itself.
  const defaultFormat = (i: number): NumberFormat =>
    isNumericType(columnsTyped?.[i]?.type) && !namesAThing(columns[i] ?? "") ? "grouped" : "";
  const headerH = HEADER_H;

  // Rows arrive positionally; the table model is keyed. Index-based keys rather than
  // column names, because a result set may legally repeat a name (`SELECT a, a`) and
  // an object would silently drop the duplicate.
  const data = useMemo<Row[]>(
    () => view.rows.map(r => {
      const o: Row = {};
      r.forEach((v, i) => { o[String(i)] = v; });
      return o;
    }),
    [view.rows],
  );

  // Each column's kind — its declared type first, else its values — for its sort and its ▾ menu's words. A transposed
  // grid's columns each mix the source fields' types, so every one is text.
  const kinds = useMemo<ColumnKind[]>(
    () => page?.kinds ?? view.columns.map((_c, i) => (transposed ? "text"
      : columnKind(view.rows.map(r => r[i]), columnsTyped?.[i]?.type))),
    [view.columns, view.rows, transposed, columnsTyped, page?.kinds],
  );
  const cols = useMemo(
    () => helper.columns(visibleIdx.map(i => helper.accessor(String(i), {
      id: String(i),
      header: view.columns[i],
      // A number lands wider than a flag; guessing from the header alone gets `n`
      // wrong. The declared type is what we have before any row is measured.
      size: page ? Math.min(page.maxWidth, Math.max(104, page.header(i).length * 8 + 44,
        ...view.rows.slice(0, 50).map(r => page.label(i, r[i]).length * 8 + 32))) : view.numeric.has(view.columns[i]) ? 120 : 180,
      minSize: 64,
      // By kind — numbers by size, dates by the instant — with blanks last whichever way it runs, which needs the
      // direction the table is about to flip the answer for.
      sortFn: (a, b, id) => compareForSort(a.getValue(id), b.getValue(id), kinds[i] ?? "text",
        !!sorting.find(s => s.id === id)?.desc),
    }))),
    [visibleIdx, view.columns, view.numeric, kinds, sorting, page, view.rows],
  );

  const table = useTable({
    features,
    columns: cols,
    data,
    state: { sorting },
    onSortingChange: setSorting,
    columnResizeMode: "onChange",
  });

  const modelRows = table.getRowModel().rows;
  const virtualizer = useVirtualizer({
    count: page ? 0 : modelRows.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => ROW_HEIGHT,
    getItemKey: index => modelRows[index].id,
    overscan: 12,
  });

  const totalWidth = table.getTotalSize();
  const rowW = page ? 0 : rowNumberWidth(modelRows.length);
  const headers0 = table.getHeaderGroups()[0]?.headers ?? [];
  const pickerLeft = picker === null ? 0 : headers0.slice(0, picker).reduce((a, h) => a + h.getSize(), 0);
  /** Where the k-th column on screen sits when it is pinned: after the row numbers and the pinned columns before it. */
  const pinLeft = (k: number) => rowW + headers0.slice(0, k).reduce((a, h) => a + h.getSize(), 0);
  const currency = effectiveCurrencySymbol();

  // ── Selection ──────────────────────────────────────────────────────────────
  // Indices are into the RENDERED grid (`modelRows` order, `visibleIdx` order), so a
  // sort or a hidden column moves the selection with what the eye sees rather than
  // leaving it pointing at the underlying array.
  const cellAt = useCallback((r: number, c: number): Cell => {
    const row = modelRows[r];
    if (!row) return null;
    return (row.original as Row)[String(visibleIdx[c])] ?? null;
  }, [modelRows, visibleIdx]);

  const selBlock = useMemo(() => {
    if (!sel) return null;
    const { top, bottom, left, right } = norm(sel);
    const grid: Cell[][] = [];
    for (let r = top; r <= bottom; r++) {
      const line: Cell[] = [];
      for (let c = left; c <= right; c++) line.push(cellAt(r, c));
      grid.push(line);
    }
    const allNumeric = Array.from({ length: right - left + 1 }, (_, i) =>
      view.numeric.has(view.columns[visibleIdx[left + i]])).every(Boolean);
    return { grid, stats: cellStats(grid.flat() as StatCell[], allNumeric) };
  }, [sel, cellAt, view.numeric, view.columns, visibleIdx]);

  const copySelection = useCallback(() => {
    if (!selBlock) return;
    navigator.clipboard?.writeText(selectionToTsv(selBlock.grid as StatCell[][]))
      .then(() => { setCopied(true); setTimeout(() => setCopied(false), 1200); })
      .catch(() => {});
  }, [selBlock]);

  // ── Whole rows, and the whole result (the user, 2026-11-09) ──────────────────────────────────────────────────────
  // A row's number selects the row — with Shift, every row from the one selected first; the corner selects every row.
  // They are ordinary selections, so ⌘C, the aggregate readout and the selection's menu work on them unchanged.
  const lastCol = Math.max(0, visibleIdx.length - 1);
  const selectAll = useCallback((): Sel => {
    const all = { r0: 0, c0: 0, r1: Math.max(0, modelRows.length - 1), c1: lastCol };
    setSel(all);
    return all;
  }, [modelRows.length, lastCol]);
  const selectRows = useCallback((r: number, extend: boolean): Sel => {
    const next = { r0: r, c0: 0, r1: r, c1: lastCol };
    setSel(prev => (extend && prev ? { r0: prev.r0, c0: 0, r1: r, c1: lastCol } : next));
    return next;
  }, [lastCol]);
  /** The selection's menu, opened where the right-click was, about the selection's last cell. */
  const openSelectionMenu = useCallback((e: React.MouseEvent, s: Sel) => {
    setShowColumnMenu(false);
    setMenu({ x: e.clientX, y: e.clientY, col: s.c1, column: view.columns[visibleIdx[s.c1]] ?? "", value: cellAt(s.r1, s.c1) });
  }, [view.columns, visibleIdx, cellAt]);

  const move = useCallback((dr: number, dc: number, extend: boolean) => {
    setSel(prev => {
      const base = prev ?? { r0: 0, c0: 0, r1: 0, c1: 0 };
      const r1 = Math.max(0, Math.min(modelRows.length - 1, base.r1 + dr));
      const c1 = Math.max(0, Math.min(visibleIdx.length - 1, base.c1 + dc));
      return extend ? { ...base, r1, c1 } : { r0: r1, c0: c1, r1, c1 };
    });
  }, [modelRows.length, visibleIdx.length]);

  const onKeyDown = useCallback((e: React.KeyboardEvent) => {
    if (e.defaultPrevented || e.target !== e.currentTarget) return;
    const k = e.key;
    if (k === "Escape") { setSel(null); setShowValue(false); setFind(null); setGoto(null); return; }
    if ((e.metaKey || e.ctrlKey) && (k === "f" || k === "F")) {
      e.preventDefault();
      setFind(f => f ?? "");
      setTimeout(() => findRef.current?.focus(), 0);
      return;
    }
    if ((e.metaKey || e.ctrlKey) && (k === "g" || k === "G")) { e.preventDefault(); setGoto(g => g ?? ""); return; }
    if ((e.metaKey || e.ctrlKey) && (k === "c" || k === "C")) { e.preventDefault(); copySelection(); return; }
    if ((e.metaKey || e.ctrlKey) && (k === "a" || k === "A")) {
      e.preventDefault();
      setSel({ r0: 0, c0: 0, r1: modelRows.length - 1, c1: visibleIdx.length - 1 });
      return;
    }
    // Shift+Enter opens the value viewer — DataGrip's own binding for "show me this
    // cell properly", which is the whole reason a truncated cell is tolerable.
    if (k === "Enter" && e.shiftKey) { e.preventDefault(); setShowValue(v => !v); return; }
    const step: Record<string, [number, number]> = {
      ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1],
      PageUp: [-20, 0], PageDown: [20, 0],
    };
    if (step[k]) { e.preventDefault(); move(step[k][0], step[k][1], e.shiftKey); return; }
    if (k === "Home") { e.preventDefault(); move(0, -visibleIdx.length, e.shiftKey); return; }
    if (k === "End") { e.preventDefault(); move(0, visibleIdx.length, e.shiftKey); return; }
  }, [copySelection, move, modelRows.length, visibleIdx.length]);

  // Keep the focused cell on screen when the keyboard moved it out of view.
  useEffect(() => {
    if (!sel || !scrollRef.current) return;
    const top = sel.r1 * ROW_HEIGHT;
    const el = scrollRef.current;
    if (top < el.scrollTop) el.scrollTop = top;
    else if (top + ROW_HEIGHT > el.scrollTop + el.clientHeight - headerH) {
      el.scrollTop = top + ROW_HEIGHT - el.clientHeight + headerH;
    }
  }, [sel, headerH]);

  // Every cell matching the find query, in reading order. Computed over the MODEL, not
  // the DOM: only ~30 rows are mounted at a time, so a DOM search would find matches
  // only in what you can already see.
  const matches = useMemo(() => {
    const q = (find ?? "").trim().toLowerCase();
    if (!q) return [] as { r: number; c: number }[];
    const out: { r: number; c: number }[] = [];
    for (let r = 0; r < modelRows.length; r++) {
      for (let c = 0; c < visibleIdx.length; c++) {
        const v = cellAt(r, c);
        if (v !== null && v !== undefined && String(v).toLowerCase().includes(q)) out.push({ r, c });
      }
    }
    return out;
  }, [find, modelRows.length, visibleIdx.length, cellAt]);

  const gotoMatch = useCallback((i: number) => {
    if (!matches.length) return;
    const n = ((i % matches.length) + matches.length) % matches.length;
    setFindIdx(n);
    const m = matches[n];
    setSel({ r0: m.r, c0: m.c, r1: m.r, c1: m.c });
  }, [matches]);

  // A new query starts from the top rather than wherever the last one ended.
  useEffect(() => { if (matches.length) gotoMatch(0); }, [matches, gotoMatch]);

  const focused = sel ? cellAt(sel.r1, sel.c1) : null;
  const focusedName = sel ? view.columns[visibleIdx[sel.c1]] : "";
  // Every cell draws its own right and bottom edge in the Spreadsheets grid's line, inside its row — the head and the
  // row numbers too (the user, 2026-11-09: "Let the table be similar to spreadsheets.. properly bordered cells..").
  const cellBase: React.CSSProperties = {
    padding: "0 10px", lineHeight: `${ROW_HEIGHT}px`, height: ROW_HEIGHT,
    overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap",
    borderRight: GRID_LINE, borderBottom: GRID_LINE, boxSizing: "border-box",
  };

  const st = selBlock?.stats;
  const atFoot = footLead !== undefined || footTail !== undefined;
  const controlBar = (
    <div data-testid={atFoot ? "grid-foot" : undefined} style={{ display: "flex", alignItems: "center", gap: 6, flexShrink: 0,
      // one quiet line under the rows, on the panel's own ground — not a toolbar of its own (2026-11-20)
      padding: "4px 12px", position: "relative", flexWrap: atFoot || page ? "wrap" : undefined,
      ...(atFoot ? { minHeight: 33 } : {}) }}>
      {!page && <>
      {footLead}
      <Button size="xs" variant={transposed ? "secondary" : "soft"} aria-pressed={transposed}
        // `hidden` is keyed by column INDEX, and transposing changes what an index
        // means — keeping it would hide a different column than the one the user
        // ticked. Cleared with the selection, for the same reason.
        onClick={() => { setTransposed(t => !t); setSel(null); setHidden(new Set()); }}
        title="Swap rows and columns — read one record down the page instead of across it"
        data-testid="grid-transpose">
        <Icon name="flow" size={12} /> Transpose
      </Button>
      <Button size="xs" variant={hidden.size ? "secondary" : "soft"} aria-pressed={hidden.size > 0}
        onClick={() => setShowColumnMenu(m => !m)} data-testid="grid-columns">
        <Icon name="column" size={12} />
        {hidden.size ? `Columns · ${hidden.size} hidden` : "Columns"}
      </Button>
      </>}
      {showColumnMenu && (
        <>
          <div style={{ position: "fixed", inset: 0, zIndex: 8 }} onClick={() => setShowColumnMenu(false)} />
          <div className="aug-fs-sm" style={{ position: "absolute", ...(atFoot ? { bottom: "100%" } : { top: "100%" }), left: 60, zIndex: 9,
            maxHeight: 280, overflowY: "auto", minWidth: 200, padding: 6,
            background: "var(--bg-2)", border: "1px solid var(--b2)",
            borderRadius: "var(--r2)", boxShadow: "var(--shadow-md)" }}>
            {view.columns.map((name, i) => (
              <label key={i} style={{ display: "flex", alignItems: "center", gap: 7,
                padding: "3px 6px", cursor: "pointer", color: "var(--t2)" }}>
                <Checkbox checked={!hidden.has(String(i))}
                  onChange={() => setHidden(prev => {
                    const next = new Set(prev);
                    // Never hide the last one: a grid with no columns is not a view.
                    if (next.has(String(i))) next.delete(String(i));
                    else if (view.columns.length - next.size > 1) next.add(String(i));
                    return next;
                  })} />
                <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{name}</span>
              </label>
            ))}
            {hidden.size > 0 && (
              <Button size="xs" variant="soft" onClick={() => setHidden(new Set())}
                style={{ marginTop: 4 }}>Show all</Button>
            )}
          </div>
        </>
      )}
      {sel && (
        <Button size="xs" variant={showValue ? "secondary" : "soft"} aria-pressed={showValue}
          onClick={() => setShowValue(v => !v)}
          title="Show this cell in full — ⇧↵" data-testid="grid-value-viewer">
          <Icon name="text" size={12} /> Value
        </Button>
      )}
      <Button size="xs" variant={find !== null ? "secondary" : "soft"} aria-pressed={find !== null}
        onClick={() => { setFind(f => (f === null ? "" : null)); setTimeout(() => findRef.current?.focus(), 0); }}
        title="Find a value in these rows — ⌘F" data-testid="grid-find-toggle">
        <Icon name="search" size={12} /> Find
      </Button>
      {find !== null && (
        <>
          <Input aria-label="Find in these rows" bespoke
            ref={findRef}
            className="aug-fs-sm"
            value={find}
            onChange={e => setFind(e.target.value)}
            onKeyDown={e => {
              if (e.key === "Enter") { e.preventDefault(); gotoMatch(findIdx + (e.shiftKey ? -1 : 1)); }
              if (e.key === "Escape") { e.preventDefault(); setFind(null); scrollRef.current?.focus(); }
            }}
            placeholder="Find in these rows"
            data-testid="grid-find"
            style={{ width: 180, background: "var(--bg-0)", border: "1px solid var(--b1)",
              borderRadius: "var(--r1)", color: "var(--t1)", padding: "2px 7px", outline: "none" }}
          />
          <span className="aug-fs-xs" style={{ color: find.trim() && !matches.length ? "var(--amb4)" : "var(--t3)",
            whiteSpace: "nowrap", fontVariantNumeric: "tabular-nums" }} data-testid="grid-find-count">
            {!find.trim() ? "" : matches.length ? `${findIdx + 1} of ${formatCount(matches.length)}` : "no match"}
          </span>
          <Button size="xs" variant="plain" onClick={() => gotoMatch(findIdx - 1)}
            disabled={!matches.length} title="Previous match — ⇧↵"><Icon name="chevu" size={12} /></Button>
          <Button size="xs" variant="plain" onClick={() => gotoMatch(findIdx + 1)}
            disabled={!matches.length} title="Next match — ↵"><Icon name="chevd" size={12} /></Button>
        </>
      )}
      {goto !== null && (
        <Input aria-label="Go to row" bespoke
          autoFocus
          className="aug-fs-sm"
          value={goto}
          onChange={e => setGoto(e.target.value.replace(/[^0-9]/g, ""))}
          onKeyDown={e => {
            if (e.key === "Enter") {
              const n = parseInt(goto, 10);
              // 1-based, like the row numbers a person reads off the screen.
              if (Number.isFinite(n) && n >= 1) {
                const r = Math.min(modelRows.length, n) - 1;
                setSel({ r0: r, c0: 0, r1: r, c1: 0 });
              }
              setGoto(null);
              scrollRef.current?.focus();
            }
            if (e.key === "Escape") { setGoto(null); scrollRef.current?.focus(); }
          }}
          placeholder={`Row 1–${modelRows.length}`}
          data-testid="grid-goto"
          style={{ width: 120, background: "var(--bg-0)", border: "1px solid var(--b1)",
            borderRadius: "var(--r1)", color: "var(--t1)", padding: "2px 7px", outline: "none" }}
        />
      )}
      <span style={{ flex: 1 }} />
      {/* The aggregate readout — the thing that replaces writing a second query.
          Shown only for a real selection: repeating "1 cell" beside every click is
          noise, and a single cell has no statistics worth the name. */}
      {st && st.count > 1 && (
        <span className="aug-fs-xs" style={{ color: "var(--t3)", fontFamily: "var(--font-mono)",
          display: "flex", gap: 10, whiteSpace: "nowrap", overflow: "hidden" }}
          data-testid="grid-aggregate">
          <span>{statText(st.count)} cells</span>
          <span>{statText(st.distinct)} distinct</span>
          {st.nulls > 0 && <span style={{ color: "var(--amb4)" }}>{statText(st.nulls)} null</span>}
          {st.numeric && <>
            <span>Σ {statText(st.numeric.sum)}</span>
            <span>x̄ {statText(st.numeric.avg)}</span>
            <span>min {statText(st.numeric.min)}</span>
            <span>max {statText(st.numeric.max)}</span>
          </>}
        </span>
      )}
      {sel && (
        <Button size="xs" variant="soft" onClick={copySelection} title="Copy the selection as TSV — ⌘C">
          <Icon name="copy" size={12} /> {copied ? "Copied" : "Copy"}
        </Button>
      )}
      {footTail}
    </div>
  );

  // Paged tables are bounded, so every row on the page is reachable by keyboard.
  const items = page ? modelRows.map((_, index) => ({ index, start: index * ROW_HEIGHT })) : virtualizer.getVirtualItems();
  const width = (size: number, pinned: boolean) => ({
    width: size, flexShrink: 0, flexGrow: page && !pinned ? 1 : 0,
  });
  const grid = (
    <div
      ref={scrollRef}
      tabIndex={0}
      onKeyDown={onKeyDown}
      onMouseUp={() => { dragging.current = false; }}
      onMouseLeave={() => { dragging.current = false; }}
      style={{
        ...(maxHeight === undefined
          ? { flex: 1, minHeight: 0, overflow: "auto" }
          : { maxHeight, overflow: "auto" }),
        position: "relative",
        // the one focus ring when the keyboard arrives (`globals.css`), inside the frame so the scroller does not clip it;
        // a click shows the cell it picked instead
        outlineOffset: -2,
        // The browser's own text selection has to be off, or a shift-click paints a
        // second, different highlight across every column between the two cells —
        // measured on screen: the cell selection was one column of 13, and the page
        // showed three columns highlighted. Two selection models on one grid, one of
        // them invisible to the code. ⌘C is handled here, so nothing is lost.
        userSelect: "none",
      }}
      // the head and the cells at 13px, as a sheet's are — every table cell on every page (the user, 2026-11-20)
      className="aug-fs-chrome"
    >
      <table data-module="Table" aria-label={page?.name ?? "Query results"} style={{ display: "block", width: totalWidth + rowW, minWidth: "100%", borderCollapse: "collapse" }}>
        <thead style={{ display: "block", position: "sticky", top: 0, zIndex: 2 }}>
        {/* Sticky header. `position: sticky` on the scroll container's own child keeps
            the column names visible through a 10k-row scroll — the thing that made the
            old grid unreadable past the first screen. */}
        {table.getHeaderGroups().map(group => (
          <tr
            key={group.id}
            style={{
              display: "flex", position: "sticky", top: 0, zIndex: 2,
              width: page ? "100%" : totalWidth + rowW, background: GRID_HEAD_BG, borderBottom: GRID_LINE,
            }}
          >
            {/* DE-5a — the row-number column's head, pinned at the left: a click selects the whole result, and a right-click
                opens the selection's menu on it (the user, 2026-11-09). */}
            {!page && <th className="aug-fs-xs" data-testid="grid-rownum-header" aria-label="Row number — select every row"
              role="button" tabIndex={-1}
              onMouseDown={e => { if (e.button !== 0) return; e.preventDefault(); scrollRef.current?.focus(); selectAll(); }}
              onContextMenu={e => { e.preventDefault(); scrollRef.current?.focus(); const all = selectAll(); openSelectionMenu(e, all); }}
              title="Select every row"
              style={{ ...cellBase, width: rowW, flexShrink: 0, borderBottom: "none", height: headerH,
                lineHeight: `${headerH}px`, color: "var(--t2)", textAlign: "right", userSelect: "none", cursor: "pointer",
                position: "sticky", left: 0, zIndex: 3, background: GRID_HEAD_BG }}>
              #
            </th>}
            {group.headers.map((header, ci) => {
              const sorted = page ? (page.sort?.col === Number(header.column.id) ? page.sort.dir : false) : header.column.getIsSorted();
              const toggle = page ? () => page.onSort(Number(header.column.id), sorted === "asc" ? "desc" : sorted ? null : "asc")
                : header.column.getToggleSortingHandler();
              const name = page?.header(Number(header.column.id)) ?? String(header.column.columnDef.header);
              const colIdx = Number(header.column.id);
              const type = typeOf(colIdx);
              const filtered = !!columnFilters && !transposed && columnFilters.isFiltered(colIdx);
              const menuOpen = filterMenu?.col === colIdx;
              const isPinned = ci < pinCount;
              // what shows at rest, and what only where the pointer (or the keyboard) is: the sort and the ▾ at the head's
              // right edge, each drawn while it is in force — a sort, a filter, an open menu — so nothing in force is hidden
              const onHover = "hidden group-hover/head:inline-flex group-focus-within/head:inline-flex";
              return (
                <th scope="col" aria-sort={sorted ? sorted === "asc" ? "ascending" : "descending" : undefined}
                  key={header.id}
                  className="group/head"
                  data-testid="grid-col-head"
                  style={{
                    ...cellBase, ...width(header.getSize(), isPinned), textAlign: page && kinds[colIdx] === "number" ? "right" : "left",
                    borderBottom: "none", position: isPinned ? "sticky" : "relative", height: headerH, lineHeight: "18px",
                    ...(isPinned ? { left: pinLeft(ci), zIndex: 3, background: GRID_HEAD_BG } : {}),
                    ...(isPinned && ci === pinCount - 1 ? { boxShadow: "2px 0 0 var(--b2)" } : {}),
                    display: "flex", alignItems: "center", gap: 4, paddingRight: 4,
                    color: "var(--t1)", fontWeight: 600, cursor: "pointer",
                    userSelect: "none",
                  }}
                  onClick={toggle}
                  {...pressKeys(header.column.getCanSort() && (e => toggle?.(e)))}
                  onContextMenu={e => {
                    e.preventDefault();
                    setMenu({ x: e.clientX, y: e.clientY, col: ci, column: name, value: null, header: true });
                  }}
                  title={`${name}${type ? ` · ${type}` : ""} — click to sort`}
                >
                  {/* The type's icon, then the name — where a sheet's column head puts them */}
                  <span style={{ display: "flex", alignItems: "center", gap: 6, flex: "1 1 auto", minWidth: 0 }}>
                    {page?.typeHints && <span className="aug-fs-xs" style={{color:"var(--t3)"}}>{kinds[colIdx] === "number" ? "1.2" : "Ac"}</span>}
                    {typedShown && <ColumnTypeIcon type={type} size={14} title={type || undefined} />}
                    {isPinned && <Icon name="pin" size={10} label="Pinned" />}
                    <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {header.isPlaceholder ? null : page ? name : <table.FlexRender header={header} />}
                    </span>
                  </span>
                  {/* The sort, at the head's right edge: drawn while the column is sorted, else only where the pointer is. */}
                  <span className={sorted ? "inline-flex" : onHover} data-testid="grid-col-sort"
                    style={{ flexShrink: 0, marginRight: page && !sorted ? 22 : 0, color: sorted ? "var(--blue4)" : "var(--t3)" }}>
                    <Button variant="ghost" size="icon-xs" tabIndex={-1}
                      aria-label={sorted === "asc" ? `${name}: lowest first — sort highest first`
                        : sorted === "desc" ? `${name}: highest first — back to the result's order` : `Sort by ${name}`}
                      title={sorted === "asc" ? "Lowest first" : sorted === "desc" ? "Highest first" : "Unsorted"}
                      onClick={e => { e.stopPropagation(); toggle?.(e); }}
                      style={{ width: 18, height: 18 }}>
                      <Icon name={sorted === "asc" ? "sortasc" : sorted === "desc" ? "sortdesc" : "sort"} size={13} />
                    </Button>
                  </span>
                  {/* The column's ▾ — its sorts, its values, a condition, and the column's own actions (copy its name, pin
                      it, how a number shows) — at the head's right edge. Drawn at rest from 2026-11-09 morning ("a
                      Downward arrow displaying…"); the same day the user asked for it where the pointer is, at the edge,
                      as a column menu is drawn — so it is drawn at rest only while it says something: the column filtered
                      (the funnel) or its menu open. Only where a chip bar exists to feed, never on a transposed grid. */}
                  {columnFilters && !transposed && (
                    <span data-testid="head-controls" className={filtered || menuOpen ? "inline-flex" : page && sorted ? "inline-flex invisible group-hover/head:visible group-focus-within/head:visible" : onHover}
                      style={{ flexShrink: 0, ...(page && !sorted && !filtered && !menuOpen ? { position: "absolute", right: 0, paddingRight: 5, background: GRID_HEAD_BG } : {}) }}>
                      <ColumnFilterButton column={name} filtered={filtered} open={menuOpen}
                        onOpen={anchor => { setMenu(null); setFilterMenu(m => (m?.col === colIdx ? null : { col: colIdx, anchor })); }} />
                    </span>
                  )}
                  <div
                    onMouseDown={header.getResizeHandler?.()}
                    onTouchStart={header.getResizeHandler?.()}
                    onClick={e => e.stopPropagation()}   // resizing is not sorting
                    style={{
                      position: "absolute", right: 0, top: 0, height: "100%",
                      width: 5, cursor: "col-resize", touchAction: "none",
                    }}
                  />
                </th>
              );
            })}
          </tr>
        ))}
        </thead>
        <tbody style={{ display: "block", height: page ? undefined : virtualizer.getTotalSize(), position: "relative" }}>
          {items.map(item => {
            const row = modelRows[item.index];
            return (
              <tr
                key={row.id}
                data-index={item.index}
                data-row-key={row.index}
                data-faded={page?.faded?.(row.index) || undefined}
                onClick={page?.pick ? () => page.pick?.(row.index) : undefined}
                {...pressKeys(page?.pick && (() => page.pick?.(row.index)))}
                style={{
                  display: "flex", width: "100%", opacity: page?.faded?.(row.index) ? 0.35 : 1,
                  ...(page ? {} : { position: "absolute", top: 0, left: 0, transform: `translateY(${item.start}px)` }),
                }}
              >
                {/* DE-5a — the row's number, in the order on screen: the same number the value viewer says and go-to-row
                    takes, pinned at the left. A click selects the whole row (Shift: every row from the first selected);
                    a right-click opens the selection's menu on it. */}
                {!page && <td className="aug-fs-xs" data-testid="grid-rownum" role="button" tabIndex={-1}
                  aria-label={`Row ${item.index + 1} — select the row`}
                  onMouseDown={e => {
                    if (e.button !== 0) return;              // a right-click's press: the menu decides, not the press
                    e.preventDefault(); scrollRef.current?.focus(); setShowColumnMenu(false); selectRows(item.index, e.shiftKey);
                  }}
                  onContextMenu={e => {
                    e.preventDefault();
                    scrollRef.current?.focus();
                    const box = sel ? norm(sel) : null;
                    const inside = !!box && item.index >= box.top && item.index <= box.bottom && box.left === 0 && box.right === lastCol;
                    openSelectionMenu(e, inside && sel ? sel : selectRows(item.index, false));
                  }}
                  style={{ ...cellBase, width: rowW, flexShrink: 0, textAlign: "right", cursor: "pointer",
                    fontVariantNumeric: "tabular-nums", userSelect: "none", position: "sticky", left: 0, zIndex: 1,
                    ...((() => {
                      const box = sel ? norm(sel) : null;
                      const whole = !!box && item.index >= box.top && item.index <= box.bottom && box.left === 0 && box.right === lastCol;
                      return whole ? { background: "var(--bg-sel)", color: "var(--t1)" } : { background: GRID_HEAD_BG, color: "var(--t2)" };
                    })()) }}>
                  {item.index + 1}
                </td>}
                {row.getAllCells().map((cell, ci) => {
                  const value = cell.getValue() as Cell;
                  const isNull = value === null;
                  const name = String(cell.column.columnDef.header);
                  // how the column shows a number, chosen in its ▾ menu: what the cell SHOWS — its title, ⌘C, Copy as and
                  // every filter read the value itself
                  const fmt = transposed ? "" : (formats[Number(cell.column.id)] ?? defaultFormat(Number(cell.column.id)));
                  const isPinnedCell = ci < pinCount;
                  const box = sel ? norm(sel) : null;
                  const inSel = !!box && item.index >= box.top && item.index <= box.bottom
                    && ci >= box.left && ci <= box.right;
                  const isFocus = !!sel && sel.r1 === item.index && sel.c1 === ci;
                  return (
                    <td
                      key={cell.id}
                      // mousedown, not click: a drag has to start selecting before the
                      // button comes back up, which is what makes "drag across a column
                      // and read the sum" work at all.
                      onMouseDown={e => {
                        // a right-click presses the button before its menu opens: that press must not make the cell the
                        // selection, or the menu is never about the rows selected (seen live, 2026-11-09)
                        if (e.button !== 0 || (e.target as HTMLElement).closest("a,button,input")) return;
                        e.preventDefault();          // no native drag-select
                        dragging.current = true;
                        scrollRef.current?.focus();  // arrows and ⌘C need the focus
                        setShowColumnMenu(false);
                        setSel(prev => (e.shiftKey && prev)
                          ? { ...prev, r1: item.index, c1: ci }
                          : { r0: item.index, c0: ci, r1: item.index, c1: ci });
                      }}
                      onMouseEnter={() => {
                        if (dragging.current) setSel(prev => prev ? { ...prev, r1: item.index, c1: ci } : prev);
                      }}
                      onDoubleClick={() => setShowValue(true)}
                      // DE-5b — the right-click menu: the cell becomes the selection, so "open
                      // value" and the viewer agree on which cell is meant.
                      onContextMenu={e => {
                        e.preventDefault();
                        scrollRef.current?.focus();
                        setShowColumnMenu(false);
                        // inside the selection, the menu is about the selection; outside it, the cell becomes it
                        if (!inSel) setSel({ r0: item.index, c0: ci, r1: item.index, c1: ci });
                        setMenu({ x: e.clientX, y: e.clientY, col: ci, column: name, value });
                      }}
                      style={{
                        ...cellBase, ...width(cell.column.getSize(), isPinnedCell),
                        textAlign: (page ? kinds[Number(cell.column.id)] === "number" : view.numeric.has(name)) ? "right" : "left",
                        fontVariantNumeric: view.numeric.has(name) ? "tabular-nums" : undefined,
                        color: isNull ? "var(--t3)" : "var(--t2)",
                        cursor: page?.pick ? "pointer" : "cell",
                        ...page?.cellStyle?.(row.index, Number(cell.column.id)),
                        // a pinned cell is opaque, so what scrolls under it never shows through
                        ...(isPinnedCell ? { position: "sticky", left: pinLeft(ci), zIndex: 1, backgroundColor: "var(--bg-0)" } : {}),
                        ...(isPinnedCell && ci === pinCount - 1 ? { boxShadow: "2px 0 0 var(--b2)" } : {}),
                        ...(inSel ? { backgroundImage: "linear-gradient(var(--bg-sel), var(--bg-sel))" } : {}),
                        ...(isFocus ? { boxShadow: "inset 0 0 0 1px var(--blue4)" } : {}),
                      }}
                      title={isNull ? "NULL" : String(value)}
                    >
                      {page && !fmt ? page.render(row.index, Number(cell.column.id), value)
                        : isNull ? NULL_GLYPH : fmt ? formatNumberAs(value, fmt, currency) : String(value)}
                    </td>
                  );
                })}
              </tr>
            );
          })}
        </tbody>
        {page?.summary && <tfoot style={{ display: "block", position: "sticky", bottom: 0, background: GRID_HEAD_BG }}>
          <tr style={{ display: "flex" }}>{headers0.map((h,i) => <td key={h.id}
            style={{ ...cellBase, ...width(h.getSize(), i < pinCount), textAlign: kinds[Number(h.column.id)] === "number" ? "right" : "left",
              ...(i < pinCount ? { position:"sticky", left:pinLeft(i), background:GRID_HEAD_BG } : {}) }}>
            {page.summary?.(Number(h.column.id))}</td>)}</tr>
        </tfoot>}
      </table>
    </div>
  );

  return (
    <div style={maxHeight === undefined
      ? { flex: 1, minHeight: 0, display: "flex", flexDirection: "column", position: "relative" }
      : { display: "flex", flexDirection: "column", position: "relative" }}>
      {!atFoot && !page && controlBar}
      {menu && (
        <CellMenu
          target={menu}
          selection={selBlock && selBlock.grid.length * (selBlock.grid[0]?.length ?? 0) > 1 && sel ? {
            cells: selBlock.grid.length * (selBlock.grid[0]?.length ?? 0),
            rows: selBlock.grid.length,
            columns: Array.from({ length: norm(sel).right - norm(sel).left + 1 },
              (_, i) => view.columns[visibleIdx[norm(sel).left + i]]),
            grid: selBlock.grid,
          } : undefined}
          onCopySelection={copySelection}
          valueOpen={showValue}
          canFilter={!!onAddFilter && !transposed}
          onFilter={phrase => onAddFilter?.(phrase)}
          onPickValues={() => setPicker(menu.col)}
          onOpenValue={() => setShowValue(v => !v)}
          onRelated={canRelate && columnSource!(menu.column)
            ? () => setRelated({ column: menu.column, value: menu.value, x: menu.x, y: menu.y })
            : undefined}
          onInspect={onInspectColumn && !transposed && visibleIdx[menu.col] !== undefined
            ? () => onInspectColumn(visibleIdx[menu.col]) : undefined}
          onClose={() => setMenu(null)}
        />
      )}
      {related && canRelate && (
        <RelatedRowsPicker
          key={`${shapeKey}|${related.column}|${String(related.value)}`}
          table={columnSource!(related.column)?.table ?? ""} column={related.column} value={related.value}
          fetchJoins={fetchJoinsFor}
          onOpen={join => onOpenRelated!(join, related.column, related.value)}
          onClose={() => setRelated(null)}
          x={related.x} y={related.y}
        />
      )}
      {picker !== null && onAddFilter && !transposed && visibleIdx[picker] !== undefined && (
        <ColumnValuePicker
          key={`${shapeKey}|${picker}`}
          column={view.columns[visibleIdx[picker]]}
          rows={view.rows}
          columnIndex={visibleIdx[picker]}
          truncated={!!truncated}
          fetchDistinct={fetchDistinct}
          onApply={onAddFilter}
          onClose={() => setPicker(null)}
          style={{
            top: (atFoot ? 0 : CONTROL_BAR_H) + headerH,
            left: Math.max(0, Math.min(rowW + pickerLeft, (scrollRef.current?.clientWidth ?? Infinity) - 300)),
          }}
        />
      )}
      {filterMenu && columnFilters && !transposed && filterMenu.col < columns.length && (() => {
        const col = filterMenu.col;
        const shownAt = visibleIdx.indexOf(col);
        // A cut result's rows are a sample of the column: the menu says so, and — when the statement reads one table —
        // offers that table's own values through the value picker (DE-5c), which reads them live.
        const live = !!truncated && !!fetchDistinct && !!onAddFilter && shownAt >= 0;
        return (
          <ColumnFilterMenu
            key={`${shapeKey}|${col}`}
            column={page?.header(col) ?? columns[col]}
            label={page ? v => page.label(col, v) : undefined}
            kind={kinds[col] ?? "text"}
            rows={columnFilters.rows}
            col={col}
            only={columnFilters.others(col)}
            filter={columnFilters.filterOf(col)}
            filtered={columnFilters.isFiltered(col)}
            sortDir={page ? (page.sort?.col === col ? page.sort.dir : null) : (() => { const s = sorting.find(x => x.id === String(col)); return s ? (s.desc ? "desc" : "asc") : null; })()}
            note={truncated ? "the result was cut, so more values may exist" : undefined}
            extra={live ? (
              <Button size="xs" variant="ghost" data-testid="column-filter-live" style={{ marginTop: 6, alignSelf: "flex-start" }}
                onClick={() => { setFilterMenu(null); setPicker(shownAt); }}>
                <Icon name="db" size={12} /> Read the table&apos;s own values…
              </Button>
            ) : undefined}
            anchor={filterMenu.anchor}
            onCopyName={() => { navigator.clipboard?.writeText(columns[col]).catch(() => {}); }}
            pinned={pinned.includes(col)}
            onPin={() => setPinned(p => (p.includes(col) ? p.filter(x => x !== col) : [...p, col]))}
            format={formats[col] ?? defaultFormat(col)}
            onFormat={kinds[col] === "number" ? f => setFormats(m => ({ ...m, [col]: f })) : undefined}
            currency={currency}
            onSort={dir => page ? page.onSort(col, dir) : setSorting([{ id: String(col), desc: dir === "desc" }])}
            onApply={f => columnFilters.apply(col, kinds[col] ?? "text", f)}
            onClear={() => columnFilters.clear(col)}
            onClose={() => setFilterMenu(null)}
          />
        );
      })()}
      {transposed && view.transposeCut > 0 && (
        <div className="aug-fs-xs" style={{ padding: "3px 10px", color: "var(--t3)",
          background: "var(--bg-1)", borderBottom: "1px solid var(--b0)" }}>
          Showing the first {TRANSPOSE_ROWS} rows as columns — {formatCount(view.transposeCut)} more
          are in the result but not in this view.
        </div>
      )}
      {grid}
      {(atFoot || (page && (sel || find !== null || goto !== null))) && controlBar}
      {/* ── The value viewer ────────────────────────────────────────────────
          A cell is one line high and clips; this is where a JSON blob, a long
          description or a stack trace is actually readable. Pinned to the bottom of
          the grid rather than floating over it, so the row it came from stays on
          screen beside it. */}
      {showValue && sel && (
        // DE-5e — by what the value is: a JSON tree, an image once asked, a geometry's outline, or the text.
        <ValueViewer value={focused} column={focusedName} row={sel.r1 + 1}
          declaredType={transposed ? null : (columnsTyped?.find(c => c.name === focusedName)?.type ?? null)}
          onClose={() => setShowValue(false)} />
      )}
    </div>
  );
}
