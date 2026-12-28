"use client";

import { useEffect, useImperativeHandle, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { watchSheet } from "@/lib/sheetEvents";
import { PlanningTable, fits, type GridChange, type Limits } from "./PlanningTable";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { isStale, readRows, readSheet, setCells, type Sheet, type SheetColumn, type RowsPage } from "@/lib/sheets";
import { type AppBinding, type AppEdits } from "@/lib/apps/edits";
import { useQueryNarrowing } from "@/components/dashboards/QueryFilters";
import { usePublishedRead } from "@/components/dashboards/PublishedVisuals";
import styles from "./LiveData.module.css";

type Snapshot = { sheet: Sheet; page: RowsPage };
type Edit = { column: string; value: string; before: unknown; version: number };
const PAGE = 30;
const versionAt = (p: RowsPage, row: number, id: string) =>
  p.versions?.[row]?.[id] ?? p.changed[row]?.[id]?.version ?? 0;
const valueAt = (p: RowsPage, row: unknown[], id: string) => {
  const index = p.columns.indexOf(id);
  return index < 0 ? undefined : row[index+1];
};
const show = (v: unknown) => v == null ? "" : String(v);
const writable = (c: SheetColumn) => c.role === "stored" && !c.expression && !c.model_writes && c.kind !== "link";

export type StageInput = (setting: string, value: string, gesture?: number) => void;

export function LiveRecords({ binding, connectionId, preview = false, onValues, onReview, stageRef, slot, limits }: {
  slot?: HTMLElement | null; limits?: Limits;
  onReview?: (active: boolean) => void;
  connectionId?: string; stageRef?: React.Ref<StageInput>;
  binding: AppBinding; preview?: boolean; onValues?: (s: AppEdits["settings"] | null) => void;
}) {
  const { sheet:id, fields, settings } = binding;
  const { changed } = useQueryNarrowing();
  const checked = usePublishedRead();
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [selected, setSelected] = useState<number>();
  const [{edits, past, future}, setHistory] = useState<{edits: Edit[]; past: Edit[][]; future: Edit[][]; gesture?:number}>({ edits:[], past:[], future:[] });
  const reset = (edits: Edit[] = []) => setHistory({edits,past:[],future:[]});
  const undo = () => { if (past.length) setHistory({edits:past[past.length-1], past:past.slice(0,-1), future:[edits,...future]}); };
  const redo = () => { if (future.length) setHistory({edits:future[0], past:[...past,edits], future:future.slice(1)}); };
  const [table, setTable] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [review, setReview] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState("");
  const [offset, setOffset] = useState(0);
  const [term,setTerm] = useState("");
  const [search, setSearch] = useState("");
  const [refresh, setRefresh] = useState(0);
  const lock = useRef(false);
  const stale = useRef("");
  const dirty = !!edits.length;
  useEffect(() => watchSheet(id, () => setRefresh(n => n+1)), [id]);
  useEffect(() => { onReview?.(review || busy); }, [onReview, review, busy]);
  useEffect(() => {
    let live = true;
    let pending = false;
    const load = async () => {
      if (pending || busy) return;
      pending = true;
      try {
        const read = async () => {
          if (!live) return;
          const sheet = await readSheet(id);
          if (!live) return;
          const page = await readRows(id, { search, offset, limit:PAGE });
          return { sheet, page };
        };
        const next = await (preview ? checked(read) : read());
        if (!live || !next) return;
        const { sheet, page } = next;
        if (fields.some(k => !sheet.columns.some(c => c.id === k && !c.hidden) || !page.columns.includes(k))) {
          throw new Error("A linked field is missing or hidden. Review the link in Edit.");
        }
        const signature = JSON.stringify([id, offset, search, page.rows, page.versions, page.columns]);
        if (stale.current && stale.current !== signature) changed();
        stale.current = signature;
        setSnapshot({sheet, page});
        setError("");
      } catch (e) {
        if (!live) return;
        setError(e instanceof Error ? e.message : String(e));
        setSnapshot(undefined);
        if ([403,404,401].includes((e as {status:number}).status)) {
          reset(); setReview(false); setSaved("");
        }
      } finally { pending = false; }
    };
    void load();
    const timer = setInterval(() => { if (!document.hidden) void load(); }, 6000);
    window.addEventListener("focus", load);
    document.addEventListener("visibilitychange", load);
    return () => {
      live = false; clearInterval(timer); window.removeEventListener("focus", load);
      document.removeEventListener("visibilitychange", load);
    };
  }, [id, offset, search, busy, refresh, changed, fields, checked, preview]);
  const data = snapshot?.sheet.id === id ? snapshot : undefined;
  const page = data?.page;
  const sheet = data?.sheet;
  const cols = sheet?.columns.filter(c => !c.hidden && (!fields.length || fields.includes(c.id))) ?? [];
  const compact = !!cols.length && cols.every(c => Object.values(settings).includes(c.id));
  const showForm = (!compact && !table) || expanded;
  const row = page?.rows.find(r => Number(r[0]) === selected) ?? (!dirty ? page?.rows[0] : undefined);
  const key = Number(row?.[0]);
  const canEdit = !preview && (sheet?.access === "own" || sheet?.access === "edit");
  const conflict = dirty && (!row || !page || !canEdit || edits.some(e =>
    versionAt(page,key,e.column) !== e.version || valueAt(page,row,e.column) !== e.before ||
    !cols.some(c => c.id === e.column && writable(c))));
  const values: AppEdits["settings"] = {};
  let missing = false;
  let invalid = "";
  for (const [setting, column] of Object.entries(settings)) {
    const c = cols.find(f => f.id === column);
    const v = edits.find(e => e.column === column)?.value ?? (row && page && valueAt(page,row,column));
    if (!c || v == null || v === "") { missing = true; continue; }
    if (c.kind === "number" || c.kind === "money") {
      if (!fits(Number(v), limits?.[setting])) {
        invalid = c.name + " is outside the app’s range or step. Correct it in the sheet or linked fields.";
      } else values[setting] = Number(v);
    } else if (c.kind === "yesno") values[setting] = ["true","yes","1"].includes(String(v).toLowerCase());
    else values[setting] = String(v);
  }
  const serialized = JSON.stringify(missing || invalid || conflict ? null : values);
  useEffect(() => {
    if (!onValues) return;
    if (slot || !dirty) { onValues(JSON.parse(serialized)); return; }
    const timer = setTimeout(() => onValues(JSON.parse(serialized)), 350);
    return () => clearTimeout(timer);
  }, [serialized, onValues, dirty, slot]);
  // A generated page can suggest a value only. The host selects the record,
  // reads its version and controls review and commit, including during refresh.
  function apply(changes: GridChange[], strict = true, gesture?: number) {
    if (!canEdit || !row || !page || conflict || busy || review || lock.current) return {ok:false};
    const next: Edit[] = [];
    for (const change of changes) {
      const c = cols.find(c => c.id === change.column);
      if (!c || !writable(c)) return {ok:false,error:"This field is read only"};
      if (change.version !== versionAt(page,key,c.id)) return {ok:false,error:"The cell changed while editing. Try again."};
      const value = show(change.value);
      if (value.length > 10000 || (c.kind === "choice" && value && !c.choices.includes(value)) ||
          (c.kind === "yesno" && !["true","false",""].includes(value))) return {ok:false};
      if (strict) {
        for (const [name,id] of Object.entries(settings)) {
          if (id !== c.id) continue;
          const bound = limits?.[name];
          if (!value.trim() || (["number","money"].includes(c.kind) && !fits(Number(value),bound))) {
            const range = bound ? [bound.min, bound.max].join(" to ") + (bound.step ? " in steps of " + bound.step : "") : "a valid value";
            return {ok:false,error:"Enter " + range + " for " + c.name};
          }
        }
      }
      next.push({ column:c.id, value, before:valueAt(page,row,c.id),version:change.version });
    }
    setSaved(""); setSelected(key);
    setHistory(state => {
      const rest = state.edits.filter(e => !next.some(n => n.column === e.column));
      const edits = [...rest, ...next.filter(e => {
        if (e.value === show(e.before)) return false;
        const c = cols.find(c => c.id === e.column);
        return !c || !["money","number"].includes(c.kind) || !e.value.trim() || e.before == null || Number(e.value) !== Number(e.before);
      })];
      if (edits.length > 32 || JSON.stringify(edits) === JSON.stringify(state.edits)) return state;
      // One preset or continuous slider drag is one undo, even when it changes several fields.
      const past = gesture && gesture === state.gesture ? state.past : [...state.past.slice(-49),state.edits];
      return {edits, past, future:[], gesture};
    });
    return {ok:true};
  }
  function stage(c: SheetColumn, value: string, strict = false, gesture?: number) {
    if (page) apply([{column:c.id, value, version:versionAt(page,key,c.id)}], strict, gesture);
  }
  useImperativeHandle(stageRef, () => (name, value, gesture) => {
    if (!Object.hasOwn(settings, name) || typeof value !== "string" || value.length > 10000) return;
    const column = cols.find(c => c.id === settings[name]);
    if (column) stage(column, value, true, gesture);
  });
  const discard = () => { reset(); setReview(false); setSaved(""); };
  const canReapply = conflict && row && page && canEdit &&
    edits.every(e => cols.some(c => c.id === e.column && writable(c)));
  function reapply() {
    if (!canReapply || !row || !page) return;
    setReview(false); setSaved(""); setExpanded(true);
    reset(edits.flatMap(e => {
      const before = valueAt(page, row, e.column);
      return show(before) === e.value ? [] : [{...e, before, version:versionAt(page, key, e.column)}];
    }));
  }
  const reload = () => { setRefresh(v => v+1); };
  const move = (start: number, term: string) => {
    if (start === offset && term === search) { reload(); return; }
    reset(); setSnapshot(undefined); setOffset(start); setSearch(term); setTerm(term); setSelected(undefined); setSaved("");
  };
  const save = async () => {
    if (invalid || missing || lock.current || !page || !row || !canEdit || !dirty || conflict || !review) return;
    lock.current = true; setBusy(true); setSaved("");
    try {
      const result = await setCells(id, edits.map(({column, value, version, before}) => ({row:key,column,value,version,app_before:before})));
      discard();
      setSaved("Saved to " + sheet.name + " · Change " + result.change_id);
      setSnapshot(undefined);
      changed();
    } catch (e) {
      setReview(false);
      setSaved(isStale(e) ? "Another edit arrived. Check the latest values before trying again." :
        "Save unconfirmed. Check the sheet before retrying. " + String(e));
    } finally { setBusy(false); lock.current = false; reload(); }
  };
  const grid = sheet && page && row && !conflict && (slot || table) && <PlanningTable key={key} sheet={sheet}
    page={page} row={row} columns={cols} draft={new Map(edits.map(e => [e.column,e.value]))}
    editable={canEdit && !busy && !review} apply={apply} open={() => setExpanded(true)} undo={undo} redo={redo} />;
  return <section className={styles.panel} aria-label="Linked records">
    <div className={styles.line}>
      <strong>{sheet?.name || "Live data"}</strong>
      {grid && !review && !conflict && (past.length > 0 || future.length > 0) && <>
        <Button size="xs" variant="ghost" disabled={!past.length} onClick={undo}>Undo</Button>
        <Button size="xs" variant="ghost" disabled={!future.length} onClick={redo}>Redo</Button>
      </>}
      {slot && dirty && !review && !conflict && <>
        <span>Unsaved preview</span>
        <Button size="xs" onClick={discard}>Discard</Button>
        <Button size="xs" variant="default" disabled={busy || missing || !!invalid} onClick={() => setReview(true)}>Review changes</Button>
      </>}
      {sheet && page && <span>{preview ? "Preview only" : canEdit ? "Editable" : "View only"} · {page.total} {page.total === 1 ? "row" : "rows"}</span>}
      {sheet && row && !slot && !review && !conflict && <Button size="xs" aria-pressed={table}
        onClick={() => { setExpanded(false); setTable(!table); }}>{table ? "Close table" : "Show table"}</Button>}
      {(compact || table) && !review && !conflict && <Button size="xs" aria-expanded={expanded} onClick={() => setExpanded(v => !v)}>
        {expanded ? "Hide fields" : "Show fields"}
      </Button>}
      {sheet && <a target="_blank" rel="noreferrer" href={`/?tab=spreadsheets&sheet=${encodeURIComponent(id)}${connectionId ? "&conn=" + encodeURIComponent(connectionId) : ""}`}>Open sheet ↗</a>}
      <Button size="xs" variant="ghost" disabled={busy} onClick={reload}>Refresh</Button>
    </div>
    {error && <div role="alert">{error}</div>}
    {saved && <div role="status">{saved}</div>}
    {!error && !data && <span>Reading records…</span>}
    {sheet && page && <>
      {invalid && <div role="alert">{invalid}</div>}
      {slot && grid && createPortal(grid,slot)}
      {sheet.source?.kind === "rows" && <span>Changes stay in this sheet. The original query source stays unchanged.</span>}
      {(page.total !== 1 || search || offset > 0) && <div className={styles.line}>
        {(page.total > PAGE || search) && <>
          <Input aria-label="Find record" placeholder="Find record" value={term} disabled={busy || dirty}
            onChange={e => setTerm(e.target.value)} onKeyDown={e => { if (e.key === "Enter") move(0,term); }} />
          <Button size="xs" disabled={dirty || busy} onClick={() => move(0,term)}>Find</Button>
        </>}
        {!!page.rows.length && <SelectField aria-label="Current record" disabled={busy || dirty}
          value={row ? String(key) : ""} onChange={e => { reset(); setSelected(Number(e.target.value)); setSaved(""); }}>
          {page.rows.map(r => <option key={String(r[0])} value={String(r[0])}>Row {String(r[0])} · {cols.slice(0,2).map(c => show(valueAt(page,r,c.id))).join(" / ").slice(0,70)}</option>)}
        </SelectField>}
        {offset > 0 && <Button size="xs" disabled={dirty || busy} onClick={() => move(offset-PAGE,search)}>Previous</Button>}
        {offset + PAGE < page.total && <Button size="xs" disabled={dirty || busy} onClick={() => move(offset+PAGE,search)}>Next</Button>}
        {!page.rows.length && <span>No matching rows. Add a record in the sheet or clear your search.</span>}
      </div>}
      {!slot && grid && !review && <div className={styles.inlineTable}>{grid}</div>}
      {row && !review && !conflict && (showForm || missing || invalid) && <div className={styles.grid}>{cols.map(c => {
        const before = valueAt(page,row,c.id);
        const edit = edits.find(e => e.column === c.id);
        const value = edit?.value ?? show(before);
        const put = (v: string) => stage(c, v);
        return <label key={c.id}><span>{c.name}</span>
          {!canEdit || !writable(c) ? <strong>{value || "—"}</strong> :
            c.kind === "yesno" || c.kind === "choice" ?
            <SelectField aria-label={c.name} disabled={busy || conflict || (!edit && edits.length >= 32)} value={value} onChange={e => put(e.target.value)}>
              <option value="">Empty</option>
              {(c.kind === "yesno" ? ["true","false"] : c.choices).map(o => <option key={o} value={o}>{o}</option>)}
            </SelectField> :
            <Input aria-label={c.name} disabled={busy || conflict || (!edit && edits.length >= 32)} value={value}
              inputMode={["number","money"].includes(c.kind) ? "decimal" : "text"}
              type={c.kind === "date" ? "date" : "text"} onChange={e => put(e.target.value)} />}
        </label>;
      })}</div>}
      {missing && <span role="status">A linked input is empty or invalid. Complete it to see the calculation.</span>}
      {dirty && <>
        {conflict && <div role="alert">The source changed. Your draft is paused to protect the newer values.</div>}
        {(review || conflict || (!showForm && !slot)) && <div className={styles.stack}>
          <strong>{sheet.name} · Row {selected}</strong>
          {edits.map(e => <div key={e.column}>{cols.find(c => c.id === e.column)?.name} · {show(e.before) || "Empty"} → <strong>{e.value || "Empty"}</strong>
            {conflict && row && " · Now " + (show(valueAt(page,row,e.column)) || "Empty")}</div>)}
        </div>}
        {(!slot || review || conflict) && <div className={styles.line}>
          {!conflict && <span>{review ? "Review before saving" : "Unsaved preview"}</span>}
          {canReapply && <Button size="xs" disabled={busy} onClick={reapply}>Reapply draft</Button>}
          <Button size="xs" disabled={busy} onClick={discard}>Discard</Button>
          {review && !conflict && <Button size="xs" disabled={busy} onClick={() => { setExpanded(true); setReview(false); }}>Back</Button>}
          {!conflict && <Button key={review ? "confirm" : "review"} size="xs" variant="default" disabled={busy || missing || !!invalid}
            onClick={review ? save : () => setReview(true)}>{busy ? "Saving…" : review ? "Save to sheet" : "Review changes"}</Button>}
        </div>}
      </>}
    </>}
  </section>;
}
