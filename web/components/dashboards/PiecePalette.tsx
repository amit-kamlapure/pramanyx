"use client";

/**
 * The canvas's pieces, to drag in (2026-12-03, the user: "how can a USER add a new component by hand to the app? … Not with
 * a prompt.. by hand - drag & drop"; "What is the whole point of having a phenomenal repo like appsmith worked-in?").
 *
 * Every piece a canvas may hold — the one list the picker offers (`PIECE_GROUPS`) — as a tile a person drags onto the grid:
 * the box it will be follows the pointer over the canvas, cell by cell, and is set down where it is let go, its setup open
 * on that piece. A click (or Enter) picks the piece up instead, to set down with a click — the toolbar's way, for a person
 * who does not drag.
 */
import { useState } from "react";

import { Icon, type IconName } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";
import { PIECE_GROUPS } from "@/components/dashboards/PiecePicker";
import { CARRIED_TYPE, boxKindOf, carry, type Carried } from "@/lib/dashboards/placing";

const ICON: Record<string, IconName> = {
  ObjectTable: "table", ObjectList: "list", ObjectMap: "map", ObjectTimeline: "time", ObjectDetail: "viewdetail",
  Linked: "link", Drawer: "panel", ontology: "kgraph", ObjectFigure: "num", ObjectChart: "chart", ObjectBreakdown: "pie",
  MetricBreakdown: "metric", QueryView: "addchart", ProcessBoard: "process", card: "card", query: "sql", finding: "idea",
  question: "chat", CustomApp: "apps", GlobalFilter: "filter", ObjectFilters: "sliders", ObjectSearch: "search",
  ChooseOne: "pointer", ActionButtons: "bolt", note: "words", image: "image",
};

/** What a tile carries: the box its piece is set down in, and the piece. */
export const carriedOf = (piece: string, group: string): Carried => ({ kind: boxKindOf(piece, group), piece });

export function PiecePalette({ onPickUp }: {
  /** A tile clicked: the piece picked up, set down with a click on the canvas. */
  onPickUp?: (c: Carried) => void;
}) {
  const [find, setFind] = useState("");
  const q = find.trim().toLowerCase();
  const groups = PIECE_GROUPS.map(g => ({ ...g, pieces: g.pieces.filter(p => !q || `${p.label} ${p.says} ${g.group}`.toLowerCase().includes(q)) }))
    .filter(g => g.pieces.length);
  return (
    <div data-testid="piece-palette" style={{ display: "flex", flexDirection: "column", gap: 10, padding: "8px 10px" }}>
      <Input aria-label="Find a piece" placeholder="Find a piece" value={find} onChange={e => setFind(e.target.value)} />
      <div className="aug-fs-xs" style={{ color: "var(--t3)" }}>Drag a piece onto the canvas, or click it, then click where it goes.</div>
      {groups.map(g => (
        <div key={g.group} style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          <div className="aug-label" style={{ color: "var(--t3)" }}>{g.group}</div>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6 }}>
            {g.pieces.map(p => {
              const c = carriedOf(p.kind, g.group);
              return (
                <button key={p.kind} type="button" draggable data-testid="palette-piece" data-piece={p.kind} title={p.says}
                  aria-label={`${p.label}: drag onto the canvas, or click and then click where it goes`}
                  onDragStart={e => { carry(c); e.dataTransfer.setData(CARRIED_TYPE, p.kind); e.dataTransfer.effectAllowed = "copy"; }}
                  onClick={() => { carry(c); onPickUp?.(c); }}
                  className="aug-fs-sm"
                  style={{ display: "flex", flexDirection: "column", alignItems: "flex-start", gap: 4, padding: "8px 8px 7px", minHeight: 54,
                    background: "var(--bg-2)", border: "1px solid var(--card-edge)", borderRadius: "var(--r3)", color: "var(--t1)",
                    cursor: "grab", textAlign: "left", font: "inherit" }}>
                  <Icon name={ICON[p.kind] ?? "plus"} size={15} />
                  <span style={{ lineHeight: 1.2 }}>{p.label}</span>
                </button>
              );
            })}
          </div>
        </div>
      ))}
      {!groups.length && <div className="aug-fs-sm" style={{ color: "var(--t3)" }}>No piece is called that.</div>}
    </div>
  );
}
