"use client";

import { useEffect, useRef, useState } from "react";
import { NUMBER_WIDTH, SheetGrid, type EditResult } from "@/components/sheets/SheetGrid";
import type { RowBlocks } from "@/components/sheets/useRowBlocks";
import type { RowsPage, Sheet, SheetColumn } from "@/lib/sheets";
import styles from "./LiveData.module.css";

export type Limits = Record<string, { min?: number; max?: number; step?: number }>;
export function fits(value: number, limit?: Limits[string]) {
  if (!Number.isFinite(value)) return false;
  if (!limit) return true;
  const { min, max, step } = limit;
  if ((min != null && value < min) || (max != null && value > max)) return false;
  if (!step) return true;
  const steps = (value - (min ?? 0)) / step;
  return Math.abs(steps - Math.round(steps)) < 1e-7;
}

export type GridChange = { column: string; value: unknown; version: number };

/** A single record of the sheet, projected in sheet order. Only reviewed
 * changes are sent to Spreadsheets. Its normal grid edits the shared draft. */
export function PlanningTable({ sheet, page, columns, row, draft, editable, apply, open, undo, redo }: {
  sheet: Sheet; page: RowsPage; columns: SheetColumn[]; row: unknown[]; draft: Map<string,string>;
  editable: boolean; apply: (edits: GridChange[]) => EditResult; open: () => void;
  undo: () => void; redo: () => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [width,setWidth] = useState(0);
  useEffect(() => {
    if (!box.current || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.floor(entry.contentRect.width)));
    observer.observe(box.current);
    return () => observer.disconnect();
  }, []);
  const size = Math.max(104, Math.floor((width - NUMBER_WIDTH - 4) / columns.length));
  const widths = Object.fromEntries(columns.map(c => [c.id,size]));
  const key = Number(row[0]);
  const current = [key, ...page.columns.map((id,i) => draft.get(id) ?? row[i+1])];
  const rows: RowBlocks = {
    total: 1, columns: page.columns, totals: {}, stale: false, failed: null,
    rowAt: i => i === 0 ? current : undefined,
    rowByNumber: n => n === key ? current : undefined,
    changedOf: (n,id) => page.changed[n]?.[id],
    versionOf: (n,id) => page.versions?.[n]?.[id] ?? page.changed[n]?.[id]?.version ?? 0,
    marksOf: n => page.marks?.[n] ?? [], onVisible: () => {}, retry: () => {},
  };
  return <div className={styles.planningTable} ref={box}>
    <SheetGrid sheet={{...sheet,columns}} rows={rows} hidden={new Set()} editable={editable}
      comparison={{saved:id => row[page.columns.indexOf(id)+1], changed:id => draft.has(id)}}
      widths={widths}
      onEdit={async (_,c,value,version) => apply([{column:c.id,value,version}])}
      onEditMany={async cells => apply(cells)} onOpenRow={open} onUndo={undo} onRedo={redo} />
  </div>;
}
