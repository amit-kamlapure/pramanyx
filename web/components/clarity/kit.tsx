"use client";

/**
 * The one kit a screen redone to CLARITY is built from (`pramanyx-v2/CLARITY.md`): the page, a card on the ground, a
 * section label (12px semibold, sentence case) with its meta at the right, a fact as a chip, a figure (label · value · one muted
 * line), the amber "Needs you" card and its rows, a bar, bars by category, columns over time, a section folded shut,
 * and the one muted line an empty section is.
 *
 * Home drew these first, inside `home/HomeDesk.tsx`. Security & Audit, Monitors, Agent Ops' Overview, Now and the
 * Inbox share them from here, so they read as one product and like Home (two kits were made the same day and are
 * one here). Nothing here fetches or decides — it only lays out.
 */
import { Children, createContext, type CSSProperties, isValidElement, type ReactNode, type Ref, useContext, useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { Tooltip } from "@/components/ui/tooltip";

/** A section of a page, not a card (the user, 2026-11-26: "do away this Card shaped curved rectangles"): no fill, no box,
 *  no rounded corners — set off by its heading and one hairline above it, the page's own `.aug-section` rule, at the
 *  full width it has. Before: a filled, outlined, rounded card on the ground (2026-11-23). */
export const CARD: CSSProperties = {
  borderTop: "1px solid var(--divide)", padding: "16px 0 8px", minWidth: 0,
};

export const MUTED: CSSProperties = { color: "var(--t3)" };
export const ONE_LINE: CSSProperties = { whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis", minWidth: 0 };
export const ROW: CSSProperties = { display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" };
export const NUM: CSSProperties = { fontVariantNumeric: "tabular-nums" };

/** The page a redone screen sits on: its sections one under the other across the whole width the screen has (the user,
 *  2026-10-12: the pages use the full page width — no column capped at the mockups' 1180). Since 2026-11-20 a section
 *  is not a card: its heading, its content on the page, and one quiet rule between whole sections (the user's
 *  inspiration that day: "fewer containers, clearer reading order"). */
export function Page({ children, testId, className }: { children: ReactNode; testId?: string; className?: string }) {
  return (
    <div style={{ flex: 1, minHeight: 0, overflowY: "auto", background: "var(--bg-0)" }}>
      <div data-testid={testId} className={className} style={{ display: "flex", flexDirection: "column", gap: 4, padding: "20px 28px 32px",
        width: "100%" }}>
        {children}
      </div>
    </div>
  );
}

/** A section's label, with what it counts (or its one tool) at its right end. 12px semibold in sentence case, as
 *  `.aug-label` and every section label on the platform (the user, 2026-11-20: "Yes, unify them" — it was 11px tracked
 *  caps beside sentence-case labels elsewhere). Its meta at the right is meta: 11px, regular. */
export function Label({ children, right, tone }: { children: ReactNode; right?: ReactNode; tone?: "amber" }) {
  return (
    <div className="aug-label" style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8, minHeight: 20,
      ...(tone === "amber" ? { color: "var(--amb4)" } : {}) }}>
      {children}
      {right != null && right !== false && (
        <span className="aug-fs-xs" style={{ marginLeft: "auto", display: "inline-flex", alignItems: "center", gap: 8,
          fontWeight: 400, color: "var(--t3)" }}>{right}</span>
      )}
    </div>
  );
}

/** A section's heading: its name at the section's size, what it counts or its tools at the right end. */
function SectionHead({ children, right, tone }: { children: ReactNode; right?: ReactNode; tone?: "amber" }) {
  return (
    <div className="aug-section-head">
      <h2 className="aug-section-title" style={tone === "amber" ? { color: "var(--amb4)", display: "inline-flex", alignItems: "center", gap: 6 } : undefined}>
        {tone === "amber" && <Icon name="warning" size={14} />}{children}
      </h2>
      <span style={{ flex: 1 }} />
      {right != null && right !== false && (
        <span style={{ display: "inline-flex", alignItems: "center", gap: 8, color: "var(--t3)" }}>{right}</span>
      )}
    </div>
  );
}

/** A section with its heading — the shape nearly every part of a page takes. Since 2026-11-20 not a card: no fill, no
 *  edge, no box; the page's ground, space around it, and a quiet rule from the section before (`.aug-section`). */
export function Card({ label, right, children, testId, style, ariaLabel, id }: {
  id?: string;
  label: ReactNode; right?: ReactNode; children: ReactNode; testId?: string; style?: CSSProperties; ariaLabel?: string;
}) {
  return (
    <section id={id} tabIndex={id ? -1 : undefined} className="aug-section" aria-label={ariaLabel ?? (typeof label === "string" ? label : undefined)} data-testid={testId}
      style={{ minWidth: 0, ...style }}>
      <SectionHead right={right}>{label}</SectionHead>
      {children}
    </section>
  );
}

export type Tone = "plain" | "up" | "down" | "amber" | "violet" | "accent";
const TONE: Record<Tone, CSSProperties> = {
  // a fact on a faint fill, no outline (2026-11-20, borders are the exception): see-through, so it reads on any surface
  plain: { background: "var(--gray-a3)", color: "var(--t2)", border: "1px solid transparent" },
  up: { background: "var(--grn1)", color: "var(--grn4)", border: "1px solid transparent" },
  down: { background: "var(--red1)", color: "var(--red4)", border: "1px solid transparent" },
  amber: { background: "var(--amb1)", color: "var(--amb4)", border: "1px solid transparent" },
  violet: { background: "var(--vio1)", color: "var(--vio4)", border: "1px solid transparent" },
  accent: { background: "var(--blue1)", color: "var(--blue4)", border: "1px solid transparent" },
};

/** A fact as a chip: a caveat, a state, a count — said in a few words. */
export function Chip({ tone = "plain", title, children, testId, size }: {
  size?: "xs" | "chrome";
  tone?: Tone; title?: string; children: ReactNode; testId?: string;
}) {
  return (
    <span className={size === "chrome" ? "aug-fs-chrome" : "aug-fs-xs"} title={title} data-testid={testId} style={{ ...TONE[tone], display: "inline-flex",
      alignItems: "center", gap: 5, padding: "1px 8px", borderRadius: "var(--r-pill)", whiteSpace: "nowrap", ...NUM }}>
      {children}
    </span>
  );
}

const HUE: Record<"green" | "amber" | "red" | "grey" | "blue", string> = {
  green: "var(--grn3)", amber: "var(--amb3)", red: "var(--red3)", grey: "var(--chart-deemph)", blue: "var(--blue3)",
};

/** A small round mark before a name: running, paused, proposed — a state by its `hue` (INSTRUMENT §3), or a series by
 *  its `color`. Colour carries the state; the title names it. */
export function Dot({ color, hue, title }: { color?: string; hue?: keyof typeof HUE; title?: string }) {
  color = color ?? HUE[hue ?? "grey"];
  return (
    <span aria-hidden={title ? undefined : true} role={title ? "img" : undefined} aria-label={title} title={title}
      style={{ width: 7, height: 7, borderRadius: "var(--r-pill)", background: color, flex: "0 0 auto",
        display: "inline-block" }} />
  );
}

/** The row of three or four figures a screen opens on: numbers first, each with its few words under it, no cards. */
export function Figures({ children, testId, className }: { children: ReactNode; testId?: string; className?: string }) {
  return (
    <div data-testid={testId} className={`aug-section ${className ?? ""}`} style={{ display: "grid",
      gridTemplateColumns: className ? undefined : "repeat(auto-fit, minmax(170px, 1fr))",
      gap: className ? "12px 18px" : "16px 32px" }}>
      {children}
    </div>
  );
}

/**
 * The same figures as one quiet line, for a screen that leads with its rows: a ledger, a log, a list of things. Its
 * figures say all they said as cards (value, label, the muted line, the chip) and take no more height than a sentence.
 */
export function Tally({ children, testId }: { children: ReactNode; testId?: string }) {
  return (
    <TallyLine.Provider value={true}>
      <div data-testid={testId} style={{ display: "flex", flexWrap: "wrap", alignItems: "baseline", gap: "4px 20px" }}>
        {children}
      </div>
    </TallyLine.Provider>
  );
}
const TallyLine = createContext(false);

/**
 * One figure: its label, the value, one muted line. `onOpen` makes the whole card the door to where the number
 * comes from (the label's `title` says so on hover). `tone` colours the value only when it means something:
 * amber — it needs a person; red — an adverse figure.
 */
export function Figure({ label, value, sub, tone, title, onOpen, testId, big = false }: {
  label: string; value: ReactNode; sub?: ReactNode; tone?: "amber" | "red"; title?: string;
  onOpen?: () => void; testId?: string;
  /** A tile's figure (2026-12-03, the app screens' reference: "Unique Customers 499.99k"): its name is the tile's title
   *  above it, so the number stands large and alone. */
  big?: boolean;
}) {
  const inline = useContext(TallyLine);
  const color = tone === "amber" ? "var(--amb4)" : tone === "red" ? "var(--red4)" : "var(--t1)";
  if (inline) {
    return (
      <span data-testid={testId} title={title} style={{ display: "inline-flex", alignItems: "baseline", gap: 6, flexWrap: "wrap", minWidth: 0 }}>
        <span className="aug-fs-chrome" data-slot="figure-value" data-testid={testId ? `${testId}-value` : undefined}
          style={{ color, fontWeight: 600, ...NUM }}>{value}</span>
        <span className="aug-fs-sm" style={{ color: "var(--t2)" }}>{label}</span>
        {sub != null && sub !== false && <span className="aug-fs-xs" style={{ ...MUTED, ...ROW, gap: 6 }}>{sub}</span>}
      </span>
    );
  }
  // The number first, its few words under it, the muted line after — on the page, not in a card (2026-11-20).
  const body = (
    <>
      {/* a tile's figure stood large is the scale's lead step (40px), never a size of its own */}
      <span className={big ? "aug-fs-lead" : "aug-fs-display"} data-slot="figure-value" data-testid={testId ? `${testId}-value` : undefined} style={{ display: "block",
        color, fontWeight: big ? 500 : 600, ...(big ? {} : { lineHeight: 1.15 }), ...NUM }}>{value}</span>
      {(label || onOpen) && (
        <span className="aug-fs-sm" style={{ color: "var(--t2)", display: "block", marginTop: 4 }}>
          {label}{onOpen && <span aria-hidden style={{ marginLeft: 4, display: "inline-flex", verticalAlign: "-1px", opacity: .7 }}><Icon name="chevr" size={11} /></span>}
        </span>
      )}
      {sub != null && sub !== false && (
        <span className="aug-fs-xs" style={{ ...MUTED, ...ROW, gap: 6, lineHeight: 1.5, marginTop: 2 }}>{sub}</span>
      )}
    </>
  );
  if (!onOpen) return <div data-testid={testId} title={title} style={{ minWidth: 0 }}>{body}</div>;
  return (
    <Button variant="plain" data-testid={testId} title={title} onClick={onOpen}
      style={{ display: "block", height: "auto", margin: "-6px -8px", padding: "6px 8px", textAlign: "left", whiteSpace: "normal",
        width: "calc(100% + 16px)", fontWeight: 400, cursor: "pointer", borderRadius: "var(--r2)" }}>
      {body}
    </Button>
  );
}

/**
 * What needs a person, together, under an amber edge and label — its buttons sit on the row each one acts on. With
 * nothing waiting it is one muted line: amber means a person is needed, so an empty section does not wear it.
 * Hand it rows and the `empty` line (it is waiting when a row is there), or its body and whether it is `waiting`.
 */
export const NEEDS_EDGE = "inset 2px 0 0 var(--amb3)";

/** How long a dismissed "Needs you" stays folded when nothing new arrives: a day, then it is said again. */
export const NEEDS_HIDDEN_FOR_MS = 24 * 60 * 60 * 1000;
const NEEDS_HIDDEN_KEY = "pramanyx.needs-hidden.";

/** What is waiting, as one string: the rows' keys and the heading's words. A new row — or a count that moves — is a
 *  different string, so a dismissed section comes back the moment something new needs the person. */
function needsPrint(items: ReactNode[], right: ReactNode): string {
  const keys = items.map((r, i) => (isValidElement(r) && r.key != null ? String(r.key) : `#${i}`)).join("|");
  return `${items.length}:${keys}:${typeof right === "string" || typeof right === "number" ? right : ""}`;
}

/** Dismissed on this page, in this browser (a convenience, never a record): until what waits changes, or a day. */
function useNeedsHidden(testId: string | undefined, print: string): [boolean, (hide: boolean) => void] {
  const key = testId ? NEEDS_HIDDEN_KEY + testId : null;
  const [kept, setKept] = useState<{ print: string; at: number } | null>(null);
  useEffect(() => {
    if (!key) return;
    try {
      const raw = window.localStorage.getItem(key);
      const read = raw ? (JSON.parse(raw) as { print: string; at: number }) : null;
      // a day old, it is said again: the fold is forgotten as it is read
      setKept(read && Date.now() - read.at < NEEDS_HIDDEN_FOR_MS ? read : null);   // eslint-disable-line react-hooks/set-state-in-effect -- read once after mount
    } catch { setKept(null); }
  }, [key]);
  const hidden = kept !== null && kept.print === print;
  const set = (hide: boolean) => {
    const next = hide ? { print, at: Date.now() } : null;
    setKept(next);
    if (!key) return;
    try {
      if (next) window.localStorage.setItem(key, JSON.stringify(next)); else window.localStorage.removeItem(key);
    } catch { /* the page still folds it for now */ }
  };
  return [hidden, set];
}

export function NeedsYou({ right, children, testId, waiting, empty }: {
  right?: ReactNode; children: ReactNode; testId?: string; waiting?: boolean; empty?: ReactNode;
}) {
  const rows = empty !== undefined ? Children.toArray(children).filter(Boolean) : null;
  const on = rows ? rows.length > 0 : waiting ?? true;
  // Dismiss (the user, 2026-11-20: "Add dismiss button to 'Needs you'"): folds the section to one line that says what it
  // holds and Show — withheld is said, never implied — until something new waits, or a day passes.
  const [hidden, setHidden] = useNeedsHidden(testId, needsPrint(rows ?? Children.toArray(children), right));
  if (on && hidden) {
    return (
      <section aria-label="Needs you" data-testid={testId} data-waiting="true" data-dismissed="true" className="aug-section"
        style={{ minWidth: 0, display: "flex", alignItems: "center", gap: 10 }}>
        <span className="aug-fs-sm" style={{ color: "var(--amb4)", display: "inline-flex", alignItems: "center", gap: 6 }}>
          <Icon name="warning" size={13} />Needs you
        </span>
        {/* what is hidden is said: the count of its rows, or — handed a body — its own heading's words ("5 items waiting") */}
        {!rows && right != null && right !== false && (
          <span className="aug-fs-sm" style={{ display: "inline-flex", alignItems: "center", gap: 8, color: "var(--t2)" }}>{right}</span>
        )}
        <span className="aug-fs-sm" style={MUTED}>
          {rows ? `${rows.length} ${rows.length === 1 ? "item" : "items"} hidden` : "hidden"} · back when something new waits
        </span>
        <Button variant="ghost" size="xs" data-testid={testId ? `${testId}-show` : undefined} onClick={() => setHidden(false)}>Show</Button>
      </section>
    );
  }
  const dismiss = (
    <Button variant="ghost" size="xs" data-testid={testId ? `${testId}-dismiss` : undefined}
      title="Fold this away until something new needs you, or for a day" onClick={() => setHidden(true)}>
      Dismiss
    </Button>
  );
  // An amber heading with its mark, never a fill (the user, 2026-11-03): a warning is not the brightest thing on the
  // page. Since 2026-11-20 not a card either — a section like the rest, set apart by space and a quiet rule.
  if (rows && !on) {
    return (
      <section aria-label="Needs you" data-testid={testId} data-waiting="false" className="aug-fs-sm aug-section" style={MUTED}>{empty}</section>
    );
  }
  return (
    <section aria-label="Needs you" data-testid={testId} data-waiting={on ? "true" : "false"} className="aug-section" style={{ minWidth: 0 }}>
      <SectionHead tone={on ? "amber" : undefined} right={on ? <>{right}{dismiss}</> : right}>Needs you</SectionHead>
      {rows ? (rows.length ? rows : <Empty>{empty}</Empty>) : children}
    </section>
  );
}

/**
 * What a page holds to act on, in the page's own words (audit R9, 2026-12-09). The one "Needs you" list — Home, Now and
 * the Inbox, its count the rail's badge — lists it and opens this page; here are its rows with the buttons that settle
 * them. So it wears no amber, no "Needs you" heading and no Dismiss: the one list is the only place that says a person is
 * needed, and saying it again here with a count of its own is what made thirty pages disagree. Nothing waiting, it draws
 * nothing — the page's own content says the rest.
 */
export function ToActOn({ title, right, children, testId }: {
  /** What the rows are, in the page's words: "Claims nobody has reviewed", "Suites to look at". */
  title: ReactNode; right?: ReactNode; children: ReactNode; testId?: string;
}) {
  const rows = Children.toArray(children).filter(Boolean);
  if (!rows.length) return null;
  return (
    <section aria-label={typeof title === "string" ? title : "To act on here"} data-testid={testId} className="aug-section" style={{ minWidth: 0 }}>
      <SectionHead right={right}>{title}</SectionHead>
      {rows}
    </section>
  );
}

/**
 * A section folded shut at the foot of a page: its name, what it holds in a few muted words, and Show. Its body is not
 * mounted until it is first opened — a live tail or a long index costs nothing until somebody asks for it — and stays
 * mounted after, hidden, so what was chosen inside it survives closing it (the Workspace keeps its layers the same way).
 * `height` bounds a body that scrolls inside itself.
 */
export function Fold({ title, meta, right, open, onOpenChange, height, children, testId, sectionRef }: {
  title: string; meta?: ReactNode; right?: ReactNode; open: boolean; onOpenChange: (open: boolean) => void;
  height?: number; children: ReactNode; testId?: string; sectionRef?: Ref<HTMLElement>;
}) {
  const [mounted, setMounted] = useState(open);
  if (open && !mounted) setMounted(true);
  return (
    <section ref={sectionRef} aria-label={title} data-testid={testId} data-open={open ? "true" : "false"}
      className="aug-section" style={{ minWidth: 0, scrollMarginTop: 12 }}>
      {/* a section folded shut: its heading, what it holds, Show — on the page, not in a card (2026-11-20) */}
      <div style={{ display: "flex", alignItems: "center", gap: 10, minWidth: 0 }}>
        <span className="aug-section-title" style={{ whiteSpace: "nowrap" }}>{title}</span>
        <span className="aug-fs-sm" style={{ ...MUTED, ...ONE_LINE, flex: "1 1 auto", ...NUM }}>{meta}</span>
        {right}
        <Button variant="ghost" size="xs" aria-expanded={open} onClick={() => onOpenChange(!open)} aria-label={`${open ? "Hide" : "Show"} ${title}`}>
          {open ? "Hide" : "Show"} <Icon name={open ? "chevu" : "chevd"} size={12} />
        </Button>
      </div>
      {mounted && (
        <div data-testid={testId ? `${testId}-body` : undefined} inert={!open} aria-hidden={!open || undefined}
          style={{ display: open ? "flex" : "none", flexDirection: "column", height, overflow: "hidden", marginTop: 12 }}>
          {children}
        </div>
      )}
    </section>
  );
}

/** An empty section: one muted line, in the place the rows would be. */
/** Label · value rows — an asset's facts, as the Evidence → Action study's Overview lists them (identifier, source,
 *  owner, tags, …): the Catalog's table page and a metric's Overview (2026-11-10). */
export function Facts({ rows, testId }: { rows: [string, ReactNode][]; testId?: string }) {
  return (
    // A value is a row's content, 13 as every row and cell is (2026-11-20); its label is meta, 11.
    <div className="aug-fs-chrome" data-testid={testId} style={{ display: "grid", gridTemplateColumns: "minmax(110px, 160px) minmax(0, 1fr)" }}>
      {rows.map(([label, value], i) => (
        <div key={label} style={{ display: "contents" }}>
          <span className="aug-fs-xs" style={{ ...MUTED, padding: "7px 12px 7px 0", ...(i ? RULE : {}) }}>{label}</span>
          <span style={{ color: "var(--t2)", padding: "6px 0", minWidth: 0, ...(i ? RULE : {}) }}>{value}</span>
        </div>
      ))}
    </div>
  );
}

/** What the platform does not record, said as such — never filled in (the study: "Not configured / Not available"). */
export function NotSet({ word = "Not configured", what }: { word?: string; what: string }) {
  return <span style={{ color: "var(--t3)" }} title={what}>{word}</span>;
}

export function Empty({ children, title }: { children: ReactNode; title?: string }) {
  return <div className="aug-fs-sm" title={title} style={{ ...MUTED, padding: "2px 0" }}>{children}</div>;
}

/** A horizontal bar: a share of a whole, drawn 8px high with a rounded data end. */
export function Bar({ value, max, color = "var(--chart-1)", hatched = false }: {
  value: number; max: number; color?: string; hatched?: boolean;
}) {
  const w = max > 0 ? Math.max(0, Math.min(100, (value / max) * 100)) : 0;
  return (
    <span aria-hidden style={{ display: "block", height: 8, borderRadius: 4, background: "var(--bg-3)", overflow: "hidden",
      minWidth: 40 }}>
      <i style={{ display: "block", height: "100%", width: `${w}%`, borderRadius: 4,
        background: hatched ? "repeating-linear-gradient(135deg, var(--chart-deemph) 0 4px, transparent 4px 7px)" : color }} />
    </span>
  );
}

/** A rule between rows of a list. */
export const RULE: CSSProperties = { borderTop: "1px solid var(--b0)" };

/** One thing that needs a person, with its buttons on the row — inside the "Needs you" card, so it wears no amber of
 *  its own. */
export function NeedsRow({ title, detail, actions, testId }: {
  title: ReactNode;
  detail?: ReactNode;
  actions?: ReactNode;
  testId?: string;
}) {
  return (
    <div data-testid={testId} style={{ display: "flex", alignItems: "center", gap: 12, padding: "6px 0", flexWrap: "wrap" }}>
      <div style={{ flex: "1 1 260px", minWidth: 0 }}>
        <div className="aug-fs-chrome" style={{ color: "var(--t1)", fontWeight: 500 }}>{title}</div>
        {detail != null && <div className="aug-fs-sm" style={{ color: "var(--t2)", ...ONE_LINE }}>{detail}</div>}
      </div>
      {actions != null && <div style={{ ...ROW, flexWrap: "nowrap" }}>{actions}</div>}
    </div>
  );
}

export interface HBar {
  key: string;
  name: ReactNode;
  /** One muted line under the name. */
  meta?: ReactNode;
  value: number;
  /** What the value reads as: "1.2K". */
  shown: string;
  /** The tooltip on the mark: every bar says what it is. */
  tip: string;
}

/** Counts by category as horizontal bars — one series, one hue, no legend; the figure at the bar's end. */
export function HBars({ bars, testId }: { bars: HBar[]; testId?: string }) {
  const max = Math.max(1, ...bars.map(b => b.value));
  return (
    <div data-testid={testId} style={{ display: "grid", gridTemplateColumns: "minmax(110px, 190px) minmax(0, 1fr) 56px",
      gap: "8px 10px", alignItems: "center" }}>
      {bars.map(b => (
        <div key={b.key} style={{ display: "contents" }}>
          <div className="aug-fs-chrome" style={{ minWidth: 0 }}>
            <div style={{ ...ONE_LINE, color: "var(--t1)" }}>{b.name}</div>
            {b.meta != null && <div className="aug-fs-sm" style={{ ...MUTED, ...ONE_LINE }}>{b.meta}</div>}
          </div>
          <Tooltip content={b.tip}>
            <div role="img" aria-label={b.tip} style={{ height: 10, borderRadius: 5, background: "var(--bg-3)", overflow: "hidden" }}>
              <div style={{ width: `${Math.max(1.5, (b.value / max) * 100)}%`, height: "100%", borderRadius: 5,
                background: "var(--chart-1)" }} />
            </div>
          </Tooltip>
          <div className="aug-fs-chrome" style={{ textAlign: "right", color: "var(--t2)", ...NUM }}>{b.shown}</div>
        </div>
      ))}
    </div>
  );
}

export interface Column {
  key: string;
  value: number;
  /** The label under the column; shown for the first, the middle and the last only. */
  label: string;
  tip: string;
}

/** Change over time as columns — one series, a recessive base line, a label on the first, middle and last column. */
export function Columns({ columns, height = 72, testId }: { columns: Column[]; height?: number; testId?: string }) {
  const max = Math.max(1, ...columns.map(c => c.value));
  const shown = new Set([0, Math.floor((columns.length - 1) / 2), columns.length - 1]);
  return (
    <div data-testid={testId}>
      <div style={{ display: "flex", alignItems: "flex-end", gap: 4, height, borderBottom: "1px solid var(--chart-grid)" }}>
        {columns.map(c => (
          <Tooltip key={c.key} content={c.tip}>
            <div role="img" aria-label={c.tip} style={{ flex: 1, height: "100%", display: "flex", alignItems: "flex-end", justifyContent: "center" }}>
              <div style={{ width: "100%", maxWidth: 28, height: c.value ? `${Math.max(4, (c.value / max) * 100)}%` : 0,
                borderRadius: "3px 3px 0 0", background: "var(--chart-1)" }} />
            </div>
          </Tooltip>
        ))}
      </div>
      <div className="aug-fs-xs" style={{ display: "flex", gap: 4, marginTop: 4, ...MUTED }}>
        {columns.map((c, i) => (
          <span key={c.key} style={{ flex: 1, textAlign: "center", whiteSpace: "nowrap", visibility: shown.has(i) ? "visible" : "hidden" }}>
            {c.label}
          </span>
        ))}
      </div>
    </div>
  );
}
