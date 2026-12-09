"use client";

/**
 * DashboardBuilder — a dashboard built in place (Arc AP-1; ROADMAP §3.57;
 * design-mockups/cockpit-builder.html, screen 2).
 *
 * The user, 2026-10-10: "In the current nothing is editable." A dashboard opens to be read; Edit opens this — the
 * dashboard between its layout and the setup of what is chosen:
 *
 *   - left, the layout: the dashboard as a tree of lines, each named by what it reads (`lib/dashboards/names.ts`), and at
 *     its foot the change asked in words, which a model may only arrange;
 *   - middle, the canvas: the dashboard as its reader sees it, live — a table still lists, a filter still narrows — with
 *     the chosen element outlined, and above it a bar to move it, take it off, and step its width and height one grade
 *     at a time. The dashboard is laid out at least as wide as the mockup's page and fits a narrower screen, saying the
 *     zoom; at 1920 × 1080 it draws at 100%;
 *   - right, the setup of the element chosen (`PieceSetup`), or the history while it is open.
 *
 * It holds no store and keeps nothing itself: every change is handed to `onChange` as the next spec, checked by the
 * rules first so a change they refuse is said and never drawn. The page keeps it — one version for a burst.
 */
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { CanvasScale } from "@/components/dashboards/cellBox";
import type { DashboardHandle, ReadState } from "@/components/dashboards/ComposedDashboard";
import { PlacementShown, type PlacementView } from "@/components/dashboards/placementView";
import {
  CARRIED_TYPE, PLACE_SIZE, PLACE_WORDS, carriedNow, carry, cellOf, freeSpot, measureSection, type Carried, type PlaceKind, type PlacedBox,
} from "@/lib/dashboards/placing";
import { PiecePalette } from "@/components/dashboards/PiecePalette";
import { DataView, OpenDatasetContext } from "@/components/dashboards/Datasets";
import { DataTabShown, pagesOf, type DataTab } from "@/components/dashboards/dataTab";
import { PieceSetup, type CardDate } from "@/components/dashboards/PieceSetup";
import type { CardHolds } from "@/lib/dashboards/cardHolds";
import { ChoiceSetup, DataPane, SetSetup, ValueSetup, readingElements } from "@/components/dashboards/WiringSetup";
import { BrandSpark } from "@/components/ui/brand";
import { Segmented } from "@/components/ui/segmented";
import { Button } from "@/components/ui/button";
import { Icon, type IconName } from "@/components/ui/icon";
import { toast } from "@/components/ui/toast";
import { FILTER_DEFAULT_PX, FILTER_WIDTH, GRADE, GRID, LIMITS, type GridKind } from "@/lib/dashboards/catalog";
import {
  addSectionInside, canMove, duplicate, inColumns, moveWithin, outline, sectionsOf, setFilterWidth, setSectionWidth, splitSection, takeOffAll,
  type Box, type DashboardDataset, type DashboardSpec, type Side,
} from "@/lib/dashboards/edit";
import { lineOf, nameOf, setTitles } from "@/lib/dashboards/names";
import { checkDashboardSpec } from "@/lib/dashboards/rules";
import { withUniqueKeys } from "@/lib/listKeys";
import { sentenceCase } from "@/lib/format";
import { cachedObjectCatalog } from "@/lib/objects";

/** The name the ontology gives each entity, by its id and its api name — "Customer Order" for `order` — read once a
 *  connection from the object catalog the pieces already read. An entity it does not name keeps its id, in words. */
function useEntityTitles(connectionId: string): (id: string) => string | undefined {
  const [names, setNames] = useState<Record<string, string>>({});
  useEffect(() => {
    let alive = true;
    cachedObjectCatalog(connectionId).then(c => {
      if (!alive || !c) return;
      const out: Record<string, string> = {};
      for (const t of c.object_types) for (const k of [t.object_type, t.id]) if (k && t.display_name) out[k.toLowerCase()] = t.display_name;
      setNames(out);
    }).catch(() => { /* the ids stand, in words */ });
    return () => { alive = false; };
  }, [connectionId]);
  return id => names[id.toLowerCase()];
}

/** The narrowest the canvas lays a dashboard out: the mockup's page. A narrower canvas draws it scaled to fit. */
export const MIN_LAYOUT = 1100;
/** The canvas's own margin around the dashboard. */
const PAD = 16;

const ICON: Record<string, IconName> = {
  Cockpit: "gauge", Tab: "panel", Section: "layers", Card: "metric", Note: "text", Image: "attach", ProcessBoard: "process",
  ObjectTable: "table", ObjectDetail: "list", ActionButton: "bolt", ObjectFilters: "filter", GlobalFilters: "filter", GlobalFilter: "filter", ObjectFigure: "num", ObjectChart: "chart", ObjectBreakdown: "column",
};

/** The pane's section label (12px semibold sentence case). */
function PaneLabel({ children }: { children: ReactNode }) {
  return (
    <div className="aug-label" style={{ padding: "12px 12px 6px" }}>
      {children}
    </div>
  );
}

/** The dashboard as a tree of lines: each named by what it reads, the chosen one marked. */
export function LayoutTree({ spec, selected, onSelect, cardTitle, entityTitle }: {
  spec: DashboardSpec; selected: string | null; onSelect: (key: string) => void; cardTitle?: (id: string) => string | undefined;
  entityTitle?: (id: string) => string | undefined;
}) {
  const lines = outline(spec);
  return (
    <div role="tree" aria-label="The dashboard's layout" data-testid="builder-layout" style={{ padding: "0 6px 8px" }}>
      {lines.map(line => {
        const { kind, title } = nameOf(spec.elements, line.key, cardTitle, entityTitle, setTitles(spec));
        const el = spec.elements[line.key];
        const room = el.props.w && el.props.h ? `${el.props.w} × ${el.props.h}` : "";
        const on = selected === line.key;
        return (
          <button key={line.key} type="button" role="treeitem" aria-selected={on} data-testid="builder-line" data-key={line.key}
            onClick={() => onSelect(line.key)} className="aug-fs-chrome"
            style={{ display: "flex", alignItems: "center", gap: 7, width: "100%", padding: `4px 6px 4px ${6 + line.depth * 14}px`,
              border: 0, borderRadius: "var(--r2)", background: on ? "var(--accent-a3, var(--bg-3))" : "transparent", cursor: "pointer",
              color: on ? "var(--t1)" : "var(--t2)", textAlign: "left", font: "inherit" }}>
            <span aria-hidden="true" style={{ display: "inline-flex", color: on ? "var(--accent-11, var(--t1))" : "var(--t3)" }}>
              <Icon name={ICON[line.type] ?? "dot"} size={13} />
            </span>
            <span style={{ flex: 1, minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
              {title || kind.charAt(0).toUpperCase() + kind.slice(1)}
            </span>
            <span className="aug-fs-xs" style={{ color: "var(--t3)", flex: "none", fontVariantNumeric: "tabular-nums" }}>{room || (title ? kind : "")}</span>
          </button>
        );
      })}
    </div>
  );
}

/** − n + : one grade less or more of a width or a height, never past what the kind may take. */
function Steps({ label, value, least, most, onStep }: { label: string; value: number | null; least: number; most: number; onStep: (d: number) => void }) {
  return (
    <span data-testid={`builder-steps-${label.toLowerCase()}`} title="One grade at a time · Alt+arrows"
      style={{ display: "inline-flex", alignItems: "center", gap: 3 }}>
      <span className="aug-fs-xs" style={{ color: "var(--t3)", marginRight: 2 }}>{label}</span>
      <Button size="xs" variant="outline" aria-label={`${label}: one grade less`} disabled={value === null || value <= least} onClick={() => onStep(-1)}>−</Button>
      <span className="aug-fs-sm" data-testid={`builder-${label.toLowerCase()}`} style={{ minWidth: 22, textAlign: "center", color: "var(--t1)", fontVariantNumeric: "tabular-nums" }}>
        {value ?? "—"}
      </span>
      <Button size="xs" variant="outline" aria-label={`${label}: one grade more`} disabled={value === null || value >= most} onClick={() => onStep(1)}>+</Button>
    </span>
  );
}

const Rule = () => <span aria-hidden="true" style={{ width: 1, height: 16, background: "var(--b2)", margin: "0 6px" }} />;

export function DashboardBuilder({ spec, onChange, cardTitle, bar, tools, words, aside, above, connectionId, schema,
  onAddPiece, checks, cardSetup, cardChart, cardSql, cardReads, queryCards, onUndo, onRedo, cardDates, cardHolds, release, placing, onFollow,
  copyCard, children }: {
  spec: DashboardSpec;
  /** A copy of a card, as a new card; its id. A duplicated chart is given its own card through this, so changing the
   *  copy's chart never changes the original's — before, both pieces read one card and a viz changed on either changed
   *  both (audit 2026-12-08, R7a). Without it, the copy reads the original's card. */
  copyCard?: (cardId: string) => Promise<string>;
  /** A box being placed (the user, 2026-11-19): the kind the strip picked up, the box set down and waiting for what it is,
   *  and where a box set down, let go, or clicked goes. */
  placing?: { kind: PlaceKind | null; box: PlacedBox | null; onPlaced: (box: PlacedBox) => void; onCancel: () => void; onBox: () => void;
    /** A box picked up by a click in the palette or the toolbar: set down with a click on the canvas. */
    onArm?: (kind: PlaceKind) => void;
    /** The piece just made in a box: chosen, so its own setup opens. */
    chosen?: string | null } | null;
  /** The ontology release its pieces read, when it is the one the dashboard was composed against: said on its own setup. */
  release?: string | null;
  /** v15 — each placed card and the date the period cuts it by, for the Period piece's setup. */
  cardDates?: () => CardDate[];
  /** v17 — what a placed card holds that its panel offers to draw: number columns, and fields whose values it colours. */
  cardHolds?: (cardId: string) => CardHolds;
  /** Undo and Redo, on the canvas toolbar and the editing keys (the dashboards study, R2 and R3, 2026-11-18). The door to
   *  change a piece in words (R19) is the piece's own prompt on the canvas since 2026-11-20, not a block in this panel. */
  onUndo?: () => void;
  onRedo?: () => void;
  /** The canvas toolbar's doors the page keeps — words, a picture, buttons, asking in words — and which one is open. */
  tools?: CanvasTools;
  /** Every change, as the next spec and the version's note. */
  onChange: (next: DashboardSpec, note: string) => void;
  cardTitle?: (id: string) => string | undefined;
  /** The edit bar, drawn by the page that keeps the dashboard. */
  bar: ReactNode;
  /** The change asked in words, at the foot of the layout. */
  words?: ReactNode;
  /** The history while it is open, in the setup's place. */
  aside?: ReactNode;
  /** What is drawn above the dashboard on the canvas: a composer open, what a keep said. */
  above?: ReactNode;
  connectionId: string;
  schema?: string;
  /** Arc AP-4 — open the piece picker for a section: the one chosen, the one a chosen piece sits in, or none. */
  onAddPiece?: (section: string | null, what?: AddWhat) => void;
  /** Arc AP-6 — what each element drawn read, by key: the checks chip counts them and lists the ones to fix. */
  checks?: Record<string, ReadState>;
  /** Arc AP-7 — the setup of a card the page knows more of (a card of a person's own query), by its id; null for none. */
  cardSetup?: (cardId: string) => ReactNode | null;
  /** The board study — a card's own chart editor and the statement it ran, the inspector's Chart and SQL tabs. */
  cardChart?: (cardId: string) => ReactNode | null;
  cardSql?: (cardId: string) => ReactNode | null;
  /** Arc AP-8 — the dashboard's values a card of the person's own query reads, by the card's id. */
  /** A dataset's statement changed in the Data pane: kept on every chart built on it, or each reason one cannot follow. */
  onFollow?: (name: string, def: DashboardDataset) => Promise<string[]>;
  cardReads?: (cardId: string) => string[];
  /** Arc AP-8c — the cards of the person's own query the dashboard places: a value may read one's first value. */
  queryCards?: { id: string; title: string }[];
  /** The dashboard, drawn with the element chosen, the door that chooses one, the handle the steps use, and — while a
   *  set, a value or a choice is chosen — the pieces that read it. */
  children: (p: { selected: string | null; onSelect: (key: string) => void; handle: { current: DashboardHandle | null }; reads: string[] }) => ReactNode;
}) {
  const [chosen, setSelected] = useState<string | null>(null);
  const [tab, setTab] = useState<"layout" | "data" | "pieces">("layout");
  // the layout pane, folded to a strip so the canvas has the room (the dashboards study, R7, 2026-11-18); one click opens it
  const [paneOpen, setPaneOpen] = useState(false);
  const openPane = (t: "layout" | "data" | "pieces") => { setTab(t); setPaneOpen(true); if (t === "layout") setWire(null); };
  // the Data tab (2026-11-19): the data that backs the dashboard on a view of its own, in place of the canvas; a dataset
  // opened from a chart built on it is chosen there, and a page chosen there brings the canvas back on it
  const [dataView, setDataView] = useState(false);
  const [dataOpen, setDataOpen] = useState<{ name: string; n: number } | null>(null);
  const [askedPage, setAskedPage] = useState<{ name: string; n: number } | null>(null);
  const openDataset = useCallback((name: string) => {
    setDataView(true); setDataOpen(o => ({ name, n: (o?.n ?? 0) + 1 }));
  }, []);
  const [queryOpen, setQueryOpen] = useState<{ name: string; n: number } | null>(null);
  const dataTab = useMemo<DataTab>(() => ({ show: () => setDataView(true), page: askedPage,
    showQuery: (name: string) => { setDataView(true); setQueryOpen(o => ({ name, n: (o?.n ?? 0) + 1 })); } }), [askedPage]);
  // a set, a value or a choice chosen in the Variables pane: `set:<name>`, `value:<name>`, `choice:<name>` — a query is
  // the Data tab's, in SQL only (2026-12-04)
  const [wire, setWire] = useState<string | null>(null);
  // another piece chosen is set up from its top — never wherever the last one's setup was scrolled to
  const setupEl = useRef<HTMLElement | null>(null);
  const wireName = wire ? wire.slice(wire.indexOf(":") + 1) : "";
  const wireKind = wire ? wire.slice(0, wire.indexOf(":")) : "";
  const reads = wire ? readingElements(spec, wireName, cardReads) : [];
  const entityTitle = useEntityTitles(connectionId);
  const handle = useRef<DashboardHandle | null>(null);
  // an element taken off, by hand or by an undo, is no longer chosen; nor is an element while a set is
  const selected = !wire && chosen && spec.elements[chosen] ? chosen : null;
  // the setup panel is there only for something chosen — a module, a variable, the app itself — or a panel the page asks
  // for (its history); with nothing chosen the canvas has the width
  const setupOpen = !dataView && (aside != null || !!wire || !!selected);
  useEffect(() => { if (setupEl.current) setupEl.current.scrollTop = 0; }, [selected, wire]);
  const choose = (key: string) => { setWire(null); setSelected(key); };
  const justPlaced = placing?.chosen ?? null;
  useEffect(() => { if (justPlaced) { setWire(null); setSelected(justPlaced); } }, [justPlaced]);
  // add, then set up (the dashboards study, R2, 2026-11-18): the one element a change brings is chosen, so the panel
  // turns to its setup — a piece placed from the toolbar, a card pinned, a piece an undo puts back
  const seen = useRef<Set<string> | null>(null);
  useEffect(() => {
    const now = new Set(Object.keys(spec.elements));
    const before = seen.current;
    seen.current = now;
    if (!before) return;
    const fresh = [...now].filter(k => !before.has(k) && spec.elements[k]?.type !== "GlobalFilters");
    if (fresh.length === 1) { setWire(null); setSelected(fresh[0]); }
  }, [spec]);

  /** Hand a change on — or say why the rules refuse it, and draw nothing of it. */
  /** Duplicate the chosen element: the copy flows in beside it, and every card it places is copied too. */
  const duplicateChosen = async (from: DashboardSpec, key: string) => {
    const d = duplicate(from, key);
    if (!d.key) return;
    const next = d.spec;
    if (copyCard) {
      const under = (k: string): string[] => [k, ...(next.elements[k]?.children ?? []).flatMap(under)];
      try {
        for (const k of under(d.key)) {
          const el = next.elements[k];
          const card = el?.type === "Card" ? el.props?.card : undefined;
          if (typeof card === "string" && card) el.props = { ...el.props, card: await copyCard(card) };
        }
      } catch (e) {
        toast.error("Not duplicated: its card could not be copied", { description: (e as Error).message.slice(0, 160) });
        return;
      }
    }
    apply(next, "duplicated by hand");
    setSelected(d.key);
  };
  const apply = (next: DashboardSpec, note: string) => {
    const check = checkDashboardSpec(next);
    if (!check.valid) {
      toast.error("That change is not made", { description: check.issues[0]?.message.slice(0, 200) });
      return;
    }
    onChange(next, note);
  };

  // the canvas: laid out at least as wide as the mockup's page; scaled to fit a narrower canvas, unless the person asks 100%
  const canvas = useRef<HTMLDivElement>(null);
  const page = useRef<HTMLDivElement>(null);
  // a box picked up from the strip follows the pointer, a grid cell at a time, over the section under it; a click sets it down
  const [ghost, setGhost] = useState<PlacementView["ghost"]>(null);
  const placingKind = placing?.kind ?? null;
  useEffect(() => { setGhost(null); }, [placingKind]);
  useEffect(() => {
    if (!placingKind) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") placing?.onCancel(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [placingKind, placing]);
  const cellUnder = (cx: number, cy: number, kind: PlaceKind | null = placingKind): { el: HTMLElement | null; ghost: NonNullable<PlacementView["ghost"]> } | null => {
    const at = page.current;
    if (!at || !kind) return null;
    const size = PLACE_SIZE[kind];
    // the section under the pointer, or — below a section's last row — the nearest one above it, in the same column of the page
    let best: HTMLElement | null = null;
    let bestTop = -Infinity;
    for (const g of Array.from(at.querySelectorAll<HTMLElement>("section[data-key] > [data-columns]"))) {
      if (!g.offsetWidth) continue;
      const r = g.getBoundingClientRect();
      if (cx < r.left || cx > r.right) continue;
      if (cy >= r.top && cy <= r.bottom) { best = g; break; }
      if (r.top <= cy && r.top > bestTop) { best = g; bestTop = r.top; }
    }
    const section = best?.parentElement?.getAttribute("data-key");
    if (!best || !section) {
      // no section under the pointer — an empty page, say: the first that holds pieces, from its first row
      const first = sectionsOf(spec).find(sec => (spec.elements[sec.key]?.children ?? []).every(k => spec.elements[k]?.type !== "Section"));
      return first ? { el: null, ghost: { section: first.key, x: 1, y: 1, ...size, kind } } : null;
    }
    const cell = cellOf(best.getBoundingClientRect(), best.offsetWidth, cx, cy, size);
    // over a piece already there, the box shows — and goes — in the first free rows below it: nothing placed moves
    const { x, y } = freeSpot({ ...cell, ...size }, Object.values(measureSection(best)));
    return { el: best, ghost: { section, x, y, ...size, kind } };
  };
  // a piece dragged in from the palette or the toolbar: its box follows the pointer over the canvas and is set down where it
  // is let go, its setup open on that piece (2026-12-03, the user: "by hand - drag & drop")
  const carrying = (e: React.DragEvent): Carried | null =>
    (placing && e.dataTransfer.types.includes(CARRIED_TYPE) ? carriedNow() : null);
  const setDown = (c: Carried, cx: number, cy: number) => {
    const at = cellUnder(cx, cy, c.kind);
    carry(null);
    setGhost(null);
    if (at) placing?.onPlaced({ ...at.ghost, measured: at.el ? measureSection(at.el) : {}, ...(c.piece ? { piece: c.piece } : {}) });
  };
  const pickUp = (c: Carried) => { carry(c); placing?.onArm?.(c.kind); };
  // the keyboard's way to the same place (the unslop audit, 2026-12-04: a box could be set down only by a pointer): the
  // layer takes focus while a box is carried, the box starts at the first free spot of the first section, the arrows move
  // it a grid cell at a time — past a placed piece as the pointer's box does, never onto it — and Enter sets it down
  const sectionGrid = (key: string) => page.current?.querySelector<HTMLElement>(`section[data-key="${CSS.escape(key)}"] > [data-columns]`) ?? null;
  const keyGhost = (): NonNullable<PlacementView["ghost"]> | null => {
    if (ghost) return ghost;
    const first = page.current?.querySelector<HTMLElement>("section[data-key] > [data-columns]");
    const r = first?.getBoundingClientRect();
    return (r ? cellUnder(r.left + 1, r.top + 1) : cellUnder(0, 0))?.ghost ?? null;
  };
  const onPlaceKey = (e: React.KeyboardEvent) => {
    const at = keyGhost();
    if (!at) return;
    const step: Record<string, [number, number]> = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
    if (step[e.key]) {
      e.preventDefault();
      const [dx, dy] = step[e.key];
      const x = Math.min(Math.max(1, at.x + dx), GRID.columns - Math.min(at.w, GRID.columns) + 1);
      const y = Math.max(1, at.y + dy);
      const el = sectionGrid(at.section);
      // moving up into a piece goes above it no further than the rows above it allow; down, past it
      const spot = el ? freeSpot({ x, y, w: at.w, h: at.h }, Object.values(measureSection(el))) : { x, y };
      setGhost({ ...at, x: spot.x, y: dy < 0 && spot.y > at.y ? at.y : spot.y });
      return;
    }
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      const el = sectionGrid(at.section);
      const piece = carriedNow()?.kind === placingKind ? carriedNow()?.piece : undefined;
      carry(null);
      setGhost(null);
      placing?.onPlaced({ ...at, measured: el ? measureSection(el) : {}, ...(piece ? { piece } : {}) });
    }
  };
  const placeLayer = useRef<HTMLDivElement>(null);
  useEffect(() => { if (placingKind) placeLayer.current?.focus({ preventScroll: true }); }, [placingKind]);
  const view = useMemo<PlacementView | null>(() => (placing ? { ghost, box: placing.box, onBox: placing.onBox } : null), [placing, ghost]);
  const [room, setRoom] = useState({ width: 0, height: 0 });
  const [whole, setWhole] = useState(false);
  useEffect(() => {
    const c = canvas.current, p = page.current;
    if (!c || !p || typeof ResizeObserver === "undefined") return;
    const read = () => setRoom({ width: c.clientWidth, height: p.offsetHeight });
    const ro = new ResizeObserver(read);
    ro.observe(c);
    ro.observe(p);
    read();
    return () => ro.disconnect();
  }, []);
  const avail = Math.max(0, room.width - 2 * PAD);
  const fits = avail > 0 ? Math.min(1, avail / MIN_LAYOUT) : 1;
  const scale = whole ? 1 : fits;
  const layout = avail > 0 ? Math.max(avail, MIN_LAYOUT) : undefined;
  const zoom = Math.round(scale * 100);

  // the chosen element's room, read again whenever the dashboard changes: its own on the grid, measured off it
  const el = selected ? spec.elements[selected] : undefined;
  const kind = el && el.type in LIMITS ? (el.type as GridKind) : null;
  const [box, setBox] = useState<Box | null>(null);
  useLayoutEffect(() => {
    setBox(kind && selected ? handle.current?.room(selected) ?? null : null);
  }, [kind, selected, spec, room.width]);
  const filterGrades = el?.type === "ObjectFilters" ? Number(el.props.w) || Math.round(FILTER_DEFAULT_PX / GRADE) : null;
  const named = selected ? nameOf(spec.elements, selected, cardTitle, entityTitle, setTitles(spec)) : null;
  const movable = !!selected && el?.type !== "Cockpit";
  const lines = useMemo(() => outline(spec).length, [spec]);

  const step = (dw: number, dh: number) => {
    if (selected && kind) handle.current?.step(selected, dw, dh);
  };
  // Arc AP-4 — a section chosen: where it may be split, what it holds, its width among columns
  const section = el?.type === "Section" ? selected : null;
  const laidOut = !!section && !!el?.props.layout;
  const sectionW = section && inColumns(spec, section) ? Number(el?.props.w) || null : null;
  const split = (side: Side) => {
    if (!section) return;
    const done = splitSection(spec, section, side);
    if (!done.key) return;
    const check = checkDashboardSpec(done.spec);
    if (!check.valid) { toast.error("That change is not made", { description: check.issues[0]?.message.slice(0, 200) }); return; }
    onChange(done.spec, `split ${side} by hand`);
    setSelected(done.key);
  };
  // the section a piece goes in — or a drawer (Arc AP-4): the one chosen, or the one a chosen piece sits in
  const holds = (k: string) => (spec.elements[k]?.type === "Section" && !spec.elements[k].props.layout) || spec.elements[k]?.type === "Drawer";
  const target = selected && holds(selected) ? selected
    : selected ? Object.keys(spec.elements).find(k => holds(k) && spec.elements[k].children.includes(selected)) ?? null : null;

  // The editing keys (the dashboards study, R3, 2026-11-18), each a door the builder already has: Cmd/Ctrl-Z and
  // Shift-Cmd/Ctrl-Z (or Ctrl-Y) undo and redo; Delete or Backspace takes the chosen element off, as Take off does, and
  // an undo puts it back; Cmd/Ctrl-D duplicates it; Escape lets it go. Never while a person types in a field.
  const keys = useRef({ spec, selected, el, onUndo, onRedo, apply, setSelected, setWire, tools, duplicateChosen });
  keys.current = { spec, selected, el, onUndo, onRedo, apply, setSelected, setWire, tools, duplicateChosen };
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const at = e.target as HTMLElement | null;
      if (e.defaultPrevented || (at && (at.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(at.tagName)))) return;
      const k = keys.current;
      const mod = e.metaKey || e.ctrlKey;
      const key = e.key.toLowerCase();
      if (mod && !e.altKey && ((key === "z" && e.shiftKey) || (key === "y" && e.ctrlKey && !e.metaKey))) {
        if (k.onRedo) { e.preventDefault(); k.onRedo(); }
      } else if (mod && !e.altKey && key === "z") {
        if (k.onUndo) { e.preventDefault(); k.onUndo(); }
      } else if (mod && !e.altKey && !e.shiftKey && key === "d") {
        if (!k.selected || k.el?.type === "ObjectFilters" || k.el?.type === "Drawer") return;
        e.preventDefault();
        void k.duplicateChosen(k.spec, k.selected);
      } else if (!mod && !e.altKey && (e.key === "Delete" || e.key === "Backspace")) {
        if (!k.selected) return;
        e.preventDefault();
        k.apply(takeOffAll(k.spec, k.selected), "taken off by hand");
      } else if (e.key === "Escape" && !mod) {
        // Esc lets go: what the toolbar opened is put away, then the chosen element
        if (k.tools?.active) k.tools.onChoose?.();
        else if (k.selected) { k.setSelected(null); k.setWire(null); }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <OpenDatasetContext.Provider value={openDataset}>
    <DataTabShown.Provider value={dataTab}>
    <div data-testid="dashboard-builder" style={{ flex: 1, minHeight: 0, display: "flex", flexDirection: "column" }}>
      {bar}
      {/* the setup panel is the canvas's: a chosen piece set up beside it. The Data view is set up where it stands — its
          queries listed and opened there — so the panel goes, and the data has the width (2026-12-03, the user: "do we need
          this right panel section really?") */}
      {/* and with nothing chosen there is no panel at all (the user, 2026-12-04: "Only viz editor should appear here once a
          module is selected"): a module, a variable, or the app's own line in the layout opens it; Esc lets go and closes it */}
      <div style={{ flex: 1, minHeight: 0, display: "grid", gridTemplateColumns: `${paneOpen ? 264 : 44}px minmax(0, 1fr)${setupOpen ? " 304px" : ""}` }}>
        {!paneOpen ? (
          <aside aria-label="Layout, folded" data-testid="builder-pane-folded"
            style={{ minHeight: 0, borderRight: "1px solid var(--divide)", background: "var(--bg-1)", display: "flex", flexDirection: "column", alignItems: "center", gap: 6, paddingTop: 10 }}>
            <Button size="icon-sm" variant="outline" aria-label="Open the layout" title={`Open the layout · ${lines} ${lines === 1 ? "line" : "lines"}`}
              data-testid="builder-open-layout" onClick={() => openPane("layout")}><Icon name="unfold" size={16} /></Button>
            <Button size="icon-sm" variant="outline" aria-label="Open the variables" title="Open the variables: values, sets and choices"
              data-testid="builder-open-variables" onClick={() => openPane("data")}><Icon name="json" size={16} /></Button>
          </aside>
        ) : (
        // layout | canvas | setup are panes worked side by side: a --divide rule between them, none inside (2026-11-20)
        <aside aria-label="Layout" style={{ minHeight: 0, overflow: "auto", borderRight: "1px solid var(--divide)", background: "var(--bg-1)", display: "flex", flexDirection: "column" }}>
          <div style={{ padding: "10px 10px 0", display: "flex", alignItems: "center", gap: 6 }}>
            <div style={{ flex: 1, minWidth: 0 }}>
              <Segmented label="The left pane" value={tab}
                options={[{ value: "layout", label: "Layout" }, { value: "pieces", label: "Modules" }, { value: "data", label: "Variables" }]}
                onChange={v => { setTab(v as "layout" | "data" | "pieces"); if (v === "layout") setWire(null); }} />
            </div>
            <Button size="icon-sm" variant="ghost" aria-label="Fold the layout" title="Fold the layout away: the canvas takes the room"
              data-testid="builder-fold" onClick={() => setPaneOpen(false)}><Icon name="fold" size={16} /></Button>
          </div>
          {tab === "pieces" ? (
            <PiecePalette onPickUp={placing?.onArm ? pickUp : undefined} />
          ) : tab === "data" ? (
            <DataPane spec={spec} selected={wire} onSelect={key => { setWire(key); setSelected(null); }} onChange={apply}
              connectionId={connectionId} schema={schema} cardReads={cardReads} />
          ) : (
            <>
              <PaneLabel>Layout · {lines} {lines === 1 ? "line" : "lines"}</PaneLabel>
              <LayoutTree spec={spec} selected={selected} onSelect={choose} cardTitle={cardTitle} entityTitle={entityTitle} />
            </>
          )}
          <div style={{ flex: 1 }} />
          {words && <div style={{ padding: "12px 12px 10px" }}>{words}</div>}
        </aside>
        )}

        <div style={{ minWidth: 0, minHeight: 0, display: "flex", flexDirection: "column", background: "var(--bg-0)", position: "relative" }}>
          {/* the selection's own row while a piece or a variable is chosen; with nothing chosen, only what the canvas says of
              itself (what read cleanly, its zoom), floating at its top right — the canvas starts at the top, as the app
              screens' reference draws it (2026-12-03) */}
          {/* the canvas's selection and zoom are the canvas's: the Data view has none, as a peer product's has none (2026-12-03,
              the user: the move between the two "a bit off, especially on the upper side of the page") */}
          <div data-testid="builder-selection" data-idle={!wire && !named ? "" : undefined} className="aug-fs-sm" hidden={dataView}
            style={!wire && !named
              ? { position: "absolute", top: 8, right: 16, zIndex: 6, display: "flex", alignItems: "center", gap: 4, padding: "2px 4px",
                  borderRadius: 8, background: "var(--bg-1)" }
              : { display: "flex", alignItems: "center", gap: 4, padding: "6px 12px", minHeight: 40, flexWrap: "wrap" }}>
            {wire ? (
              <>
                <span className="aug-fs-xs" style={{ color: "var(--accent-11)", marginRight: 6 }}>
                  {wireKind === "set" ? "Set" : wireKind === "value" ? "Variable" : "Chosen"}
                </span>
                <span style={{ color: "var(--t1)" }}>{wireKind === "set" ? spec.sets?.[wireName]?.label : wireKind === "value" ? spec.values?.[wireName]?.label : wireName.replace(/[-_]/g, " ")}</span>
                <span className="aug-fs-xs" style={{ color: "var(--t3)", marginLeft: 10, flex: 1 }}>
                  {reads.length ? `the ${reads.length === 1 ? "module that reads it is" : `${reads.length} modules that read it are`} dashed` : "nothing on the dashboard reads it yet"}
                </span>
              </>
            ) : named ? (
              <>
                <span className="aug-fs-xs" style={{ color: "var(--accent-11)", marginRight: 6 }}>{sentenceCase(named.kind)}</span>
                {/* a set width, whatever the name: the doors after it stay where they were when a piece is renamed or another
                    chosen (2026-12-03: Duplicate moved under the pointer, and a click meant for it took the piece off) */}
                <span title={named.title} style={{ color: "var(--t1)", width: 200, flexShrink: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{named.title}</span>
                <span style={{ flex: 1 }} />
                {movable && (
                  <>
                    <Button size="xs" variant="plain" aria-label="Move earlier" disabled={!canMove(spec, selected!, -1)}
                      onClick={() => apply(moveWithin(spec, selected!, -1), "moved by hand")}><Icon name="chevu" size={13} /></Button>
                    <Button size="xs" variant="plain" aria-label="Move later" disabled={!canMove(spec, selected!, 1)}
                      onClick={() => apply(moveWithin(spec, selected!, 1), "moved by hand")}><Icon name="chevd" size={13} /></Button>
                    <Rule />
                    {section && (
                      <>
                        <span className="aug-label" style={{ margin: "0 4px" }}>Split</span>
                        {(["above", "below", "left", "right"] as const).map(side => (
                          <Button key={side} size="xs" variant="ghost" aria-label={`Split it: a new section ${side === "left" || side === "right" ? `to the ${side}` : side}`}
                            data-testid={`builder-split-${side}`} onClick={() => split(side)}>
                            <Icon name={side === "above" ? "chevu" : side === "below" ? "chevd" : side === "left" ? "chevl" : "chevr"} size={13} />
                          </Button>
                        ))}
                        {laidOut && (
                          <Button size="xs" variant="ghost" data-testid="builder-add-section"
                            onClick={() => { const d = addSectionInside(spec, section); if (d.key) { apply(d.spec, "a section added inside by hand"); setSelected(d.key); } }}>
                            <Icon name="plus" size={13} /> Section inside
                          </Button>
                        )}
                        <Rule />
                      </>
                    )}
                    {el?.type !== "ObjectFilters" && el?.type !== "Drawer" && (
                      <Button size="xs" variant="ghost" data-testid="builder-duplicate" title="Duplicate it · ⌘D"
                        onClick={() => void duplicateChosen(spec, selected!)}>
                        <Icon name="copy" size={13} /> Duplicate
                      </Button>
                    )}
                    <Button size="xs" variant="ghost" data-testid="builder-take-off" title="Take it off · Delete (an undo puts it back)"
                      onClick={() => apply(takeOffAll(spec, selected!), "taken off by hand")}><Icon name="trash" size={13} /> Take off</Button>
                  </>
                )}
                {sectionW !== null && (
                  <>
                    <Rule />
                    <Steps label="Width" value={sectionW} least={1} most={12}
                      onStep={d => apply(setSectionWidth(spec, section!, sectionW + d), "a section's width stepped by hand")} />
                    <span className="aug-fs-xs" style={{ color: "var(--t3)", marginLeft: 4 }}>of 12</span>
                  </>
                )}
                {kind && (
                  <>
                    <Rule />
                    <Steps label="Width" value={box?.w ?? null} least={LIMITS[kind].w[0]} most={LIMITS[kind].w[1]} onStep={d => step(d, 0)} />
                    <Steps label="Height" value={box?.h ?? null} least={LIMITS[kind].h[0]} most={LIMITS[kind].h[1]} onStep={d => step(0, d)} />
                  </>
                )}
                {filterGrades !== null && (
                  <>
                    <Rule />
                    <Steps label="Width" value={filterGrades} least={FILTER_WIDTH.least} most={FILTER_WIDTH.most}
                      onStep={d => apply(setFilterWidth(spec, filterGrades + d), "the filter column resized by hand")} />
                    <span className="aug-fs-xs" style={{ color: "var(--t3)", marginLeft: 4 }}>{filterGrades * GRADE} px</span>
                  </>
                )}
              </>
            ) : null}
            {checks && <ChecksChip spec={spec} checks={checks} onChoose={choose} cardTitle={cardTitle} entityTitle={entityTitle} />}
            <Rule />
            <Button size="xs" variant="ghost" data-testid="builder-zoom" disabled={fits >= 1}
              title={fits >= 1 ? "The dashboard is drawn at its full size" : whole ? "Fit the dashboard to the canvas" : "Draw the dashboard at its full size"}
              onClick={() => setWhole(w => !w)}>
              {scale < 1 ? `Fit · ${zoom}%` : "100%"}
            </Button>
          </div>
          {dataView && (
            <div style={{ flex: 1, minHeight: 0, display: "flex", background: "var(--bg-0)" }}>
              <DataView spec={spec} connectionId={connectionId} onChange={apply} onFollow={onFollow} opened={dataOpen} openedQuery={queryOpen}
                pages={pagesOf(spec.elements, true)}
                onPage={name => { setDataView(false); if (name) setAskedPage(p => ({ name, n: (p?.n ?? 0) + 1 })); }} />
            </div>
          )}
          {/* the canvas stays drawn under the Data view, as it was: back on a page, nothing is read again */}
          <div ref={canvas} data-testid="builder-canvas" data-dashboard-ground="" hidden={dataView}
            onDragOver={e => {
              const c = carrying(e);
              if (!c) return;
              e.preventDefault();
              e.dataTransfer.dropEffect = "copy";
              setGhost(cellUnder(e.clientX, e.clientY, c.kind)?.ghost ?? null);
            }}
            onDragLeave={e => { if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setGhost(null); }}
            onDrop={e => { const c = carrying(e); if (!c) return; e.preventDefault(); setDown(c, e.clientX, e.clientY); }}
            style={{ flex: 1, minHeight: 0, overflow: "auto", padding: PAD, background: "var(--bg-0)", display: dataView ? "none" : undefined }}>
            {above}
            <div style={{ position: "relative", width: layout ? layout * scale : undefined, height: room.height ? room.height * scale : undefined }}>
              <div ref={page} data-testid="builder-page" data-zoom={zoom}
                style={{ width: layout, transform: scale < 1 ? `scale(${scale})` : undefined, transformOrigin: "0 0" }}>
                <CanvasScale.Provider value={scale}>
                  <PlacementShown.Provider value={view}>
                    {children({ selected, onSelect: choose, handle, reads })}
                  </PlacementShown.Provider>
                </CanvasScale.Provider>
              </div>
              {placingKind && (
                // over the whole page while a box is carried: it follows the pointer, a click sets it down, Esc lets it go
                <div data-testid="place-layer" ref={placeLayer} tabIndex={0} onKeyDown={onPlaceKey}
                  // only when the keyboard brought it here: a pointer's box keeps following the pointer, as it did
                  onFocus={e => { if (!ghost && e.currentTarget.matches(":focus-visible")) setGhost(keyGhost()); }}
                  aria-label={`${PLACE_WORDS[placingKind]}: click where it goes, or move it with the arrow keys and press Enter · Esc lets it go`} role="application"
                  title={`${PLACE_WORDS[placingKind]}: click where it goes · Esc lets it go`}
                  // the page and twelve rows under it: a box goes below the last piece as readily as beside it
                  style={{ position: "absolute", top: 0, left: 0, right: 0, bottom: -GRADE * PLACE_BELOW * scale, zIndex: 20, cursor: "crosshair" }}
                  onPointerMove={e => setGhost(cellUnder(e.clientX, e.clientY)?.ghost ?? null)}
                  onPointerLeave={() => setGhost(null)}
                  onClick={e => {
                    const at = cellUnder(e.clientX, e.clientY);
                    if (!at) return;
                    // a piece picked up in the palette is set down as that piece; a toolbar's box asks what it is
                    const piece = carriedNow()?.kind === placingKind ? carriedNow()?.piece : undefined;
                    carry(null);
                    setGhost(null);
                    placing?.onPlaced({ ...at.ghost, measured: at.el ? measureSection(at.el) : {}, ...(piece ? { piece } : {}) });
                  }}>
                  {/* where the box is, said to a reader who cannot see it */}
                  <span className="sr-only" aria-live="polite">{ghost ? `Column ${ghost.x}, row ${ghost.y}` : ""}</span>
                </div>
              )}
            </div>
            {/* room under the dashboard, so the floating toolbar never covers its last row */}
            <div aria-hidden="true" style={{ height: 72 }} />
          </div>
          {/* the canvas's own tools: nothing to place on the Data view */}
          {!dataView && (
            <CanvasToolbar tools={tools} onUndo={onUndo} onRedo={onRedo} drags={!!placing}
              onChart={onAddPiece ? () => { carry(null); onAddPiece(target, "chart"); } : undefined}
              onFilter={onAddPiece ? () => { carry(null); onAddPiece(target, "filter"); } : undefined} />
          )}
        </div>

        <aside ref={setupEl} aria-label="Setup" data-testid="builder-setup" hidden={!setupOpen}
          style={{ minHeight: 0, overflow: "auto", borderLeft: "1px solid var(--divide)", background: "var(--bg-1)" }}>
          {aside ?? (wireKind === "set" ? <SetSetup spec={spec} name={wireName} onChange={apply} onGone={() => setWire(null)} connectionId={connectionId} schema={schema} />
            : wireKind === "value" ? <ValueSetup spec={spec} name={wireName} onChange={apply} onGone={() => setWire(null)}
              connectionId={connectionId} schema={schema} cardReads={cardReads} cardTitle={cardTitle}
              onRenamed={n => setWire(`value:${n}`)} queryCards={queryCards} />
              : wireKind === "choice" ? <ChoiceSetup spec={spec} name={wireName} />
                : <><PieceSetup spec={spec} selected={selected} onChange={apply} connectionId={connectionId} schema={schema} cardTitle={cardTitle}
                  // the variables have one home, the left pane's Variables — never a second list here (2026-12-03, the user:
                  // "Doesnt this section the same as Variables on left side… do we really need this section on the right")
                  entityTitle={entityTitle} cardSetup={cardSetup} cardChart={cardChart} cardSql={cardSql}
                  cardDates={cardDates} cardHolds={cardHolds} release={release} /></>)}
        </aside>
      </div>
    </div>
    </DataTabShown.Provider>
    </OpenDatasetContext.Provider>
  );
}

/** Arc AP-6 — the checks chip: how many elements read cleanly, how many are still reading, and the ones to fix — each
 *  with why, a click choosing it. Counted over what the dashboard holds now, as each cell said it. */
function ChecksChip({ spec, checks, onChoose, cardTitle, entityTitle }: {
  spec: DashboardSpec; checks: Record<string, ReadState>; onChoose: (key: string) => void;
  cardTitle?: (id: string) => string | undefined; entityTitle?: (id: string) => string | undefined;
}) {
  const [open, setOpen] = useState(false);
  const held = Object.entries(checks).filter(([k]) => k in spec.elements);
  const fix = held.filter(([, c]) => c.status === "refused");
  const reading = held.filter(([, c]) => c.status === "reading").length;
  const clean = held.filter(([, c]) => c.status === "ok").length;
  if (!held.length) return null;
  return (
    <span style={{ position: "relative", marginLeft: 6 }}>
      <Button size="xs" variant={fix.length ? "secondary" : "ghost"} data-testid="builder-checks" aria-expanded={open} disabled={!fix.length}
        title={fix.length ? "The modules that could not be read, and why" : "Every module read cleanly"} onClick={() => setOpen(o => !o)}>
        <Icon name={fix.length ? "alert" : "check"} size={13} />
        {`${clean} read cleanly`}{reading ? ` · ${reading} reading` : ""}{fix.length ? ` · ${fix.length} to fix` : ""}
      </Button>
      {open && fix.length > 0 && (
        <span role="list" data-testid="builder-checks-list" style={{ position: "absolute", right: 0, top: "calc(100% + 4px)", zIndex: 30, width: 340,
          display: "flex", flexDirection: "column", gap: 2, padding: 6, background: "var(--bg-1)", border: "1px solid var(--b1)",
          borderRadius: "var(--r3)", boxShadow: "var(--shadow-md)" }}>
          {withUniqueKeys(fix, ([k]) => k).map(([id, [key, c]]) => (
            <Button key={id} role="listitem" variant="plain" data-testid="builder-checks-item" onClick={() => { setOpen(false); onChoose(key); }}
              style={{ height: "auto", justifyContent: "flex-start", textAlign: "left", whiteSpace: "normal", padding: "6px 8px" }}>
              <span style={{ display: "flex", flexDirection: "column", gap: 2, minWidth: 0 }}>
                <span className="aug-fs-chrome" style={{ color: "var(--t1)" }}>{lineOf(spec.elements, key, cardTitle, entityTitle, setTitles(spec))}</span>
                <span className="aug-fs-sm" style={{ color: "var(--t3)" }}>{c.reason || "It could not be read."}</span>
              </span>
            </Button>
          ))}
        </span>
      )}
    </span>
  );
}

/** What a page hands its edit bar. */
export interface EditBarProps {
  picker: ReactNode;
  saved: ReactNode;
  actions: ReactNode;
  onDone: () => void;
}

/** The rows under the dashboard's last piece a box may be set down in. */
const PLACE_BELOW = 12;

/** What the canvas toolbar opens in the setup panel: the pieces that measure or show, the filters, or every piece. */
export type AddWhat = "chart" | "filter" | "all";

/** The canvas toolbar's doors the page keeps, and which is open now (none: choosing, the pointer). */
export interface CanvasTools {
  active?: "ask" | "chart" | "filter" | "text" | "image" | null;
  /** Back to choosing: whatever the toolbar opened is put away. */
  onChoose?: () => void;
  onAsk?: () => void;
  onText?: () => void;
  onImage?: () => void;
  onButtons?: () => void;
  busy?: boolean;
}

/**
 * The canvas toolbar (the dashboards study, R2, 2026-11-18; the user, of a peer product's editor: "Also the floating menu"): a
 * pill floating at the canvas's foot, a card's tone on the dashboard's ground — ask in words · choose · a chart · words ·
 * a filter · a picture · buttons · undo · redo. Each is a door the builder already had, moved here from the layout pane's
 * Add list and the edit bar (nothing is gone): a chart and a filter open their pieces in the setup panel, placed in the
 * section chosen; words, a picture and buttons open the page's own composers. The open one is filled; each says its name.
 */
/** The toolbar's tools that drag a box onto the canvas, and the box each is. */
const DRAGS: Record<string, PlaceKind> = { "builder-add-piece": "chart", "dashboard-note-new": "text", "builder-tool-filter": "filter", "dashboard-image-new": "image" };

function CanvasToolbar({ tools, onChart, onFilter, onUndo, onRedo, drags = false }: {
  tools?: CanvasTools; onChart?: () => void; onFilter?: () => void; onUndo?: () => void; onRedo?: () => void;
  /** Its tools may be dragged onto the canvas, a box of their kind (2026-12-03). */
  drags?: boolean;
}) {
  const active = tools?.active ?? null;
  const tool = (testid: string, icon: IconName, label: string, onClick: (() => void) | undefined, on = false, accent = false, keys = "") => (
    <Button key={testid} size="icon" variant="ghost" data-testid={testid} aria-label={label} title={keys ? `${label} · ${keys}` : label} aria-pressed={on}
      draggable={drags && !!DRAGS[testid] && !!onClick}
      onDragStart={drags && DRAGS[testid] ? e => { carry({ kind: DRAGS[testid] }); e.dataTransfer.setData(CARRIED_TYPE, DRAGS[testid]); e.dataTransfer.effectAllowed = "copy"; } : undefined}
      disabled={!onClick || (tools?.busy && testid !== "builder-tool-choose")} onClick={onClick}
      style={{ width: 34, height: 34, borderRadius: 8, color: accent ? "var(--accent-11)" : undefined,
        background: on ? "color-mix(in srgb, var(--accent) 24%, transparent)" : undefined }}>
      {testid === "builder-tool-ask" ? <BrandSpark size={18} /> : <Icon name={icon} size={18} />}
    </Button>
  );
  const rule = (k: string) => <span key={k} aria-hidden="true" style={{ width: 1, height: 20, background: "var(--b1)", margin: "0 4px" }} />;
  return (
    <div role="toolbar" aria-label="Add to the dashboard" data-testid="builder-toolbar" data-dashboard-ground=""
      style={{ position: "absolute", left: "50%", bottom: 16, transform: "translateX(-50%)", zIndex: 5, display: "flex",
        alignItems: "center", gap: 2, padding: 6, borderRadius: 12, background: "var(--bg-2)", border: "1px solid var(--card-edge)" }}>
      {tool("builder-tool-ask", "spark", "Change it in words", tools?.onAsk, active === "ask", true)}
      {rule("r1")}
      {tool("builder-tool-choose", "pointer", "Choose", tools?.onChoose, active === null, false, "Esc")}
      {tool("builder-add-piece", "addchart", "Add a chart, a figure, a card or a table", onChart, active === "chart")}
      {tool("dashboard-note-new", "words", "Add words: a note of your own", tools?.onText, active === "text")}
      {tool("builder-tool-filter", "filter", "Add a filter", onFilter, active === "filter")}
      {tool("dashboard-image-new", "image", "Add a picture of your own", tools?.onImage, active === "image")}
      {tool("dashboard-buttons-new", "bolt", "Add buttons that run declared actions", tools?.onButtons)}
      {rule("r2")}
      {tool("builder-undo", "undo", "Undo", onUndo, false, false, "⌘Z")}
      {tool("builder-redo", "redo", "Redo", onRedo, false, false, "⇧⌘Z")}
    </div>
  );
}

/** The one bar of Edit mode: which dashboard, that it is being edited and when it was last kept, undo and redo, what may
 *  be added or done to it, and Done. */
export function EditBar({ picker, saved, actions, onDone }: EditBarProps) {
  // Undo and Redo moved to the canvas toolbar (2026-11-18), beside what they undo
  const doneDoor = <Button size="sm" data-testid="builder-done" onClick={onDone}>Done</Button>;
  return (
    <div data-testid="builder-bar" className="aug-fs-sm"
      style={{ display: "flex", alignItems: "center", gap: 8, padding: "7px 14px", background: "var(--bg-1)", flexWrap: "wrap" }}>
      {picker}
      <span className="aug-tag" style={{ color: "var(--accent-11)" }}>Editing</span>
      <span data-testid="builder-saved" style={{ color: "var(--t3)" }}>{saved}</span>
      <span style={{ flex: 1 }} />
      {actions}
      {doneDoor}
    </div>
  );
}
