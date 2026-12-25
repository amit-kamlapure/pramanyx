"use client";

/**
 * Report modules drawn in Apps and the prebuilt Briefing.
 *
 * The model chose each block's type and words; this file draws them, and only from the sources the server ran:
 * a sentence's cited numbers open their source, a chart reads its source's rows, a control fades the rows of every
 * other value in the blocks that listen to it, a drill redraws its card one level deeper with the way back to what the
 * model wrote. A block of a type this page does not know is said, never silently skipped. Every part that says or draws
 * something has "Ask about this", which points the one ask under the page at it (ROADMAP §6 item 46).
 */
import styles from "./ReportModules.module.css";
import { useExperience } from "@/lib/profiles";
import { Fragment, useEffect, useMemo, useRef, useState } from "react";

import { Bridge, LineMark, Multiples, PairRows, ProgressBars, RangeBars } from "@/components/brief/EditionFigure";
import { VegaChart } from "@/components/charts/vega/VegaChart";
import { SqlResultTable } from "@/components/AugTable";
import { Button } from "@/components/ui/button";
import { Segmented } from "@/components/ui/segmented";
import type { EditionBlock, EditionFigure, EditionGiven, EditionSource } from "@/lib/api";
import { bridgeSteps, measuredBeforeWords, drillLabel, drillOptions, fmtChange, fmtValue, isAskable, parseCited, word, type DrillStep } from "@/lib/briefingEdition";
import { withUniqueKeys } from "@/lib/listKeys";
import { requestTab } from "@/lib/navigate";
import { getObjectCatalog } from "@/lib/objects";
import { objectHref, objectKeyColumns } from "@/lib/objectLinks";
import { matchPlaces, SHAPES } from "@/components/charts/geo/places";

export const BLOCK_TYPES = ["lead", "figure", "bridge", "compare", "table", "map", "multiples", "heat", "progress",
                            "line", "control", "decision", "quiet", "context"] as const;
type BlockType = typeof BLOCK_TYPES[number];

const MONEY_COL = /(eur|usd|gbp|gmv|revenue|sales|amount|value|price|cost|refund|spend)/i;
const RULE = "1px solid var(--b1)";

interface Ctx {
  sources: Record<string, EditionSource>;
  figures: Record<string, EditionFigure>;
  drillColumns?: Record<string, string[]>;
  controls: Record<string, string>;
  controlBlocks: Record<string, EditionBlock>;
  setControl: (id: string, v: string) => void;
  sourceOrder?: string[];
  period?: string;
  currency: string;
  connectionId: string;
  schema?: string;
  keyTypes: Map<string, string>;
  onCite: (sourceId: string) => void;
  /** ``card`` is the written block's id; ``block`` is what the card draws now, the next drill's starting point. */
  onDrill: (card: string, block: EditionBlock, column: string, segment?: unknown) => void;
  onDrillBack: (card: string, keep: number) => void;
  onDecide: (action: string, block: EditionBlock) => void;
  drilling: string;
  /** The drills a reader has taken, per card. */
  trails: Record<string, DrillStep[]>;
  /** The function groups a decision can be given to. */
  teams: { id: string; name: string }[];
  given: EditionGiven[];
  onGive?: (block: EditionBlock, groupId: string) => void;
  giving: string;
  /** Point the edition's one ask at a part, by its written block's id (§6 item 46). Absent: no part is askable. */
  onAsk?: (card: string) => void;
  /** The part the ask is pointed at now, by its written block's id. */
  asking: string;
}

// Some writers repeat a measurement in a citation at the end of a sentence.
// Shorten only supporting references, never the sole mention of a figure.
function repeatedReference(runs: ReturnType<typeof parseCited>, index: number) {
  const label = runs[index].text;
  if (label.length < 12) return false;
  const tail = runs.slice(index + 1).find(r => !r.source && r.text.trim());
  if (tail && !/^[.!?]/.test(tail.text.trim())) return false;
  const prose = runs.slice(0, index).findLast(r => !r.source && r.text.trim())?.text ?? "";
  const sentence = prose.trim().split(/[.!?]\s+/).at(-1) ?? "";
  if (sentence.length < 35) return false;
  const figures = (value: string) => value.match(/[+−-]?[€£$]?\d+(?:,\d+)*(?:\.\d+)?%?/g) ?? [];
  const measurements = figures(label);
  const stated = new Set(figures(sentence));
  if (!measurements.every(value=>stated.has(value))) return false;
  const words = label.toLowerCase().match(/[\p{L}_]{4,}/gu) ?? [];
  const prior = new Set(sentence.toLowerCase().match(/[\p{L}_]{4,}/gu) ?? []);
  return measurements.length >= 2 || words.filter(word=>prior.has(word)).length >= 2;
}

export function CitedText({ text, onCite, sources, sourceOrder }: {
  text?: string; sources?: Ctx["sources"]; sourceOrder?: string[]; onCite: (s: string) => void;
}) {
  const order = sourceOrder ?? Object.keys(sources ?? {});
  const runs = parseCited(text);
  // Some editions put several source titles after the final sentence. A title
  // in the sentence itself is part of the prose and must remain readable.
  const end = runs.findLastIndex(r => !r.source && !!r.text.trim());
  const complete = end >= 0 && /[.!?]$/.test(runs[end].text.trim());
  return <>{withUniqueKeys(runs, r => r.text).map(([key, r], i) => {
    const id = r.source;
    if (!id) return <span key={key}>{r.text}</span>;
    const label = sources?.[id]?.label || id;
    const index = order.indexOf(id);
    // A bare source reference is a footnote. Preserve actual cited figures inline.
    const trailingLabel = complete && i > end && (r.text === label || !/[0-9.!?%]/.test(r.text));
    const repeated = repeatedReference(runs, i);
    if (index >= 0 && (r.text === id || trailingLabel || repeated)) return (
      <Button key={key} type="button" variant="link" data-source={id} className={styles.reference}
        title={repeated ? r.text : label} aria-label={`Source ${index + 1}, ${label}`} onClick={() => onCite(id)}>
        [{index + 1}]
      </Button>
    );
    return <Button key={key} type="button" variant="link" data-source={id}
      style={{ display:"inline", textAlign:"inherit", whiteSpace:"normal", height:"auto", padding:0,
        margin:0, font:"inherit", color:"var(--blue4)", borderBottom:"1px dotted var(--blue4)" }}
      onClick={() => onCite(id)}>{r.text === id ? label : r.text}</Button>;
  })}</>;
}

const col = (src: EditionSource, name?: string) => (name ? src.columns.indexOf(name) : -1);
const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : null);

const SHARE_COL = /(rate|share|ratio|pct|percent)/i;

function fmtFor(src: EditionSource, column: string | undefined, currency: string) {
  // a written query carries no unit: a rate or share column of values within 0..1 reads as a percentage
  const share = !src.unit && !!column && SHARE_COL.test(column);
  const unit = src.unit || (share ? "ratio 0..1" : column && MONEY_COL.test(column) ? currency : "");
  return (v: unknown) => fmtValue(v, unit);
}

/** The value a listening block's row holds for a control's column, to fade it when another value is chosen. */
function fadeOf(block: EditionBlock, src: EditionSource, ctx: Ctx): ((row: unknown[]) => boolean) | undefined {
  const ctrl = block.listens ? ctx.controlBlocks[block.listens] : undefined;
  const chosen = block.listens ? ctx.controls[block.listens] : undefined;
  if (!ctrl || !chosen || chosen === "All") return undefined;
  const i = col(src, ctrl.column);
  return i < 0 ? undefined : row => word(row[i]) !== chosen;
}

/** A comparison's rows: a breakdown's segments against their usual, or any label/value/compare columns. */
function pairRows(block: EditionBlock, src: EditionSource) {
  const breakdown = src.kind === "breakdown" || src.kind === "drill";
  const li = col(src, block.label || (breakdown ? "segment" : undefined));
  const vi = col(src, block.value || (breakdown ? "this_range" : undefined));
  const ci = col(src, block.compare || (breakdown ? "usual" : undefined));
  const ti = col(src, breakdown ? "too_few" : undefined);
  return src.rows.map(r => ({ row: r, label: word(r[li]), now: num(r[vi]), base: ci >= 0 ? num(r[ci]) : null,
                              thin: ti >= 0 ? r[ti] === true : false }));
}

type BodyProps = { block: EditionBlock; src?: EditionSource; ctx: Ctx };

/** What the platform already knew, drawn as the work it is — a deep analysis (or one this edition started, still
 *  being looked into), an explorer finding, a decision in the record — with a way to open it. */
function ContextBody({ block, src, ctx }: BodyProps) {
  const { ready, allows } = useExperience();
  if (!src) return <Missing what="This block's source is not in the edition." />;
  const f = src.facts as Record<string, unknown>;
  const s = (k: string): string => (typeof f[k] === "string" ? (f[k] as string) : "");
  const running = src.kind === "analysis" && src.status === "running";
  const kicker = src.kind === "analysis"
    ? (running ? "Being looked into — a deep analysis this edition started"
       : ["Deep analysis", s("completed"), s("confidence") && `${s("confidence").toLowerCase()} confidence`].filter(Boolean).join(" · "))
    : src.kind === "finding" ? ["Explorer finding", s("domain")].filter(Boolean).join(" · ")
    : src.kind === "discussion" ? [s("where") || "Said", s("who"), s("when")].filter(Boolean).join(" · ")
    : ["Decision", s("state")].filter(Boolean).join(" · ");
  const head = src.kind === "analysis" ? (running ? s("question") : s("headline")) : src.kind === "finding" ? s("finding")
    : src.kind === "discussion" ? `“${s("said")}”` : s("question");
  const more = src.kind === "analysis" && !running ? (s("closing") || s("summary"))
    : src.kind === "decision" && s("chosen") ? `Chosen: ${s("chosen")}` : "";
  const open = src.kind === "analysis" && s("inv_id") ? () => requestTab("chat", { run: s("inv_id") })
    : (src.kind === "decision" || src.kind === "discussion") && s("decision_id") ? () => requestTab("decisions", { id: s("decision_id") })
    : undefined;
  return (
    <div data-testid="edition-context" data-kind={src.kind}>
      <div className="aug-label" style={{ marginBottom: 6, color: running ? "var(--amb4)" : undefined }}>{kicker}</div>
      <p className="aug-fs-h2" style={{ color: "var(--t1)", margin: 0 }}>{head}</p>
      {/* the work's own summary only when the edition wrote nothing of its own about it: both said the same thing twice */}
      {more && (src.kind !== "analysis" || !block.text) && <p className="aug-fs-ui" style={{ color: "var(--t2)", margin: "6px 0 0" }}>{more}</p>}
      {block.text && <p className="aug-fs-ui" style={{ margin: "8px 0 0" }}><CitedText text={block.text} onCite={ctx.onCite} sources={ctx.sources} sourceOrder={ctx.sourceOrder} /></p>}
      {measuredBeforeWords(src) && (
        <p data-testid="edition-measured-before" className="aug-fs-sm" style={{ color: "var(--amb4)", margin: "8px 0 0" }}>{measuredBeforeWords(src)}</p>
      )}
      {open && ready && allows(src.kind === "analysis" ? "chat" : "record") && (
        <Button size="xs" variant="secondary" style={{ marginTop: 10 }} onClick={open}>
          {src.kind === "analysis" ? "Open the deep analysis" : src.kind === "discussion" ? "Open the decision it is about" : "Open the decision"}
        </Button>
      )}
    </div>
  );
}

const NO_TEAMS: { id: string; name: string }[] = [];
const NONE_GIVEN: EditionGiven[] = [];
const GIVEN_WORDS: Record<string, string> = { sent: "sent to its channel", held: "held at departure", not_sent: "not sent" };

/** A decision, and what a reader may do with it — offered by code on every decision: take it into deep analysis,
 *  give it to a team (posted to the channel its function group binds), or put it away. */
function DecisionBody({ block, ctx }: BodyProps) {
  const { ready, allows } = useExperience();
  const [picking, setPicking] = useState(false);
  const given = ctx.given.filter(g => g.block === block.id);
  return (
    <>
      <p className="aug-fs-h2" style={{ color: "var(--t1)", margin: 0 }}><CitedText text={block.text} onCite={ctx.onCite} sources={ctx.sources} sourceOrder={ctx.sourceOrder} /></p>
      <div style={{ display: "flex", gap: 8, marginTop: 10, flexWrap: "wrap" }}>
        {ready && allows("chat") && <Button size="sm" onClick={() => ctx.onDecide("deep_analysis", block)}>Deep analysis</Button>}
        {ctx.onGive && (
          <Button size="sm" variant="secondary" aria-expanded={picking} onClick={() => setPicking(!picking)}>Give it to a team</Button>
        )}
        <AskAbout card={block.id} ctx={ctx} size="sm" />
        <Button size="sm" variant="ghost" onClick={() => ctx.onDecide("not_now", block)}>Not now</Button>
      </div>
      {picking && ctx.onGive && (
        <div data-testid="edition-give" style={{ display: "flex", gap: 6, alignItems: "center", marginTop: 10, flexWrap: "wrap" }}>
          <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>Give it to</span>
          {ctx.teams.length === 0
            ? <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>— there are no function groups yet</span>
            : ctx.teams.map(team => (
              <Button key={team.id} size="xs" variant="secondary" disabled={!!ctx.giving} onClick={() => ctx.onGive?.(block, team.id)}>
                {ctx.giving === `${block.id}:${team.id}` ? "Giving…" : team.name}
              </Button>
            ))}
        </div>
      )}
      {given.map(g => (
        <div key={`${g.group_id}:${g.at}`} data-testid="edition-given" className="aug-fs-xs"
          style={{ color: g.status === "sent" ? "var(--t2)" : "var(--amb4)", marginTop: 8 }}>
          Given to {g.name} by {g.by.replace(/^user:/, "")} · {GIVEN_WORDS[g.status] ?? g.status}{g.note ? ` — ${g.note}` : ""}
        </div>
      ))}
    </>
  );
}

/** §6 item 46 — "Ask about this": points the edition's one ask, under the page, at this part. A button with its edge at
 *  rest; pressed while the ask is pointed here. */
function AskAbout({ card, ctx, size = "xs" }: { card: string; ctx: Ctx; size?: "xs" | "sm" }) {
  if (!ctx.onAsk) return null;
  const here = ctx.asking === card;
  return (
    <Button size={size} variant="outline" aria-pressed={here} data-testid="edition-ask-about"
      title="Point the question box under the page at this" onClick={() => ctx.onAsk?.(card)}>
      {here ? "Asking about this" : "Ask about this"}
    </Button>
  );
}

function Missing({ what }: { what: string }) {
  return <p className="aug-fs-sm" style={{ color: "var(--t3)", margin: 0 }}>{what}</p>;
}

const BODY: Record<BlockType, (p: BodyProps) => React.ReactNode> = {
  lead: ({ block, ctx }) => (
    <>
      <p data-testid="edition-lead" className={block.title ? "aug-fs-h2" : "aug-fs-display"}
        style={{ color: "var(--t1)", fontWeight: block.title ? 400 : 600, lineHeight: block.title ? 1.55 : 1.28,
                                                                        margin: "4px 0 10px" }}>
        <CitedText text={block.text} onCite={ctx.onCite} sources={ctx.sources} sourceOrder={ctx.sourceOrder} />
      </p>
      {block.sub && <p className="aug-fs-h2" style={{ margin: 0, lineHeight: 1.55 }}>
        <CitedText text={block.sub} onCite={ctx.onCite} sources={ctx.sources} sourceOrder={ctx.sourceOrder} /></p>}
    </>
  ),
  figure: ({ block, src, ctx }) => {
    const fig = src ? ctx.figures[src.id] : undefined;
    if (!src || !fig) return <Missing what="This figure's measurement is not in the edition." />;
    const u = fig.usual;
    return (
      <div className={styles.figure}>
        <div>
          <div className="aug-fs-display" style={{ color: "var(--t1)", fontWeight: 600 }}>{fig.current_text}</div>
          {u && <div className="aug-fs-sm" style={{ color: "var(--t3)" }}>usual {u.low_text}–{u.high_text}</div>}
          {fig.previous_text && <div className="aug-fs-sm" style={{ color: "var(--t3)" }}>the range before {fig.previous_text}</div>}
          {block.text && <p className="aug-fs-ui" style={{ margin: "8px 0 0" }}><CitedText text={block.text} onCite={ctx.onCite} sources={ctx.sources} sourceOrder={ctx.sourceOrder} /></p>}
        </div>
        <RangeBars figure={fig} period={ctx.period ?? "range"} />
      </div>
    );
  },
  bridge: ({ block, src, ctx }) => {
    const steps = bridgeSteps(block, ctx.sources);
    if (!steps.length) return <Missing what="This bridge's steps could not be read from its source." />;
    const unit = src?.unit || (block.chain?.[0] ? ctx.sources[block.chain[0]]?.unit : "") || ctx.currency;
    return <Bridge steps={steps} fmt={v => fmtValue(v, unit)} />;
  },
  compare: ({ block, src, ctx }) => {
    if (!src) return null;
    const rows = pairRows(block, src);
    const fade = fadeOf(block, src, ctx);
    const fmt = fmtFor(src, block.value, ctx.currency);
    return <PairRows rows={rows} better={src.better} fmt={v => fmt(v)}
      change={(a, b) => fmtChange(a, b, src.unit)} dim={fade ? label => fade(rows.find(r => r.label === label)?.row ?? []) : undefined} />;
  },
  table: ({ block, src, ctx }) => {
    if (!src) return null;
    const shown = (block.columns?.length ? block.columns : src.columns).filter(c => src.columns.includes(c));
    const idx = block.columns?.length ? shown.map(c => src.columns.indexOf(c)) : shown.map((_, i) => i);
    const fade = fadeOf(block, src, ctx);
    const linkType = block.link ? ctx.keyTypes.get(block.link.toLowerCase()) : undefined;
    return <SqlResultTable name={block.title || src.label} columns={shown} rows={block.columns?.length ? src.rows.map(r => idx.map(i => r[i])) : src.rows}
      header={c => c.replace(/_/g, " ")} faded={fade && (i => fade(src.rows[i]))}
      renderCell={src.facts.appTable === true && !linkType ? undefined : (v, j) => linkType && shown[j] === block.link && v != null
        ? <a href={objectHref(linkType, String(v), ctx.connectionId, ctx.schema)} style={{ color: "var(--blue4)" }}>{String(v)}</a>
        : typeof v === "number" ? fmtFor(src, shown[j], ctx.currency)(v) : word(v)} />;
  },
  map: ({ block, src, ctx }) => {
    if (!src) return null;
    const rows = pairRows(block, src).filter(r => r.now !== null);
    // Countries or US states, whichever the places name, by name, spelling or code — as every map reads them.
    const match = matchPlaces(rows.map(r => r.label));
    const values = rows.map(r => ({ place: match?.shapes.get(String(r.label ?? "").trim()) ?? r.label, now: r.now,
                                    change: r.base ? (r.now as number) / r.base - 1 : null }));
    const ranked = [...rows].sort((a, b) => ((b.base ? (b.now as number) / b.base : 0) - (a.base ? (a.now as number) / a.base : 0)));
    const fmt = fmtFor(src, block.value, ctx.currency);
    const spec = {
      data: { url: SHAPES[match?.set ?? "countries"].url, format: { property: "features" } },
      projection: { type: match?.set === "us_states" ? "albersUsa" : "equalEarth" },
      transform: [{ lookup: "properties.name", from: { data: { values }, key: "place", fields: ["change", "now"] } }],
      mark: { type: "geoshape", tooltip: true },
      encoding: { color: { field: "change", type: "quantitative", scale: { range: "diverging", domainMid: 0 },
                           legend: { title: "change against usual", format: "+.0%" } } },
    };
    return (
      <div style={{ display: "grid", gridTemplateColumns: "minmax(0,1.6fr) minmax(0,1fr)", gap: 20, alignItems: "center" }}>
        <div data-testid="edition-map"><VegaChart spec={spec} height={300} /></div>
        <PairRows rows={[...ranked.slice(0, 5), ...ranked.slice(-2)].filter((r, i, a) => a.indexOf(r) === i)} better={src.better || "up"}
          fmt={v => fmt(v)} change={(a, b) => fmtChange(a, b, "")} />
      </div>
    );
  },
  multiples: ({ block, src, ctx }) => {
    if (!src) return null;
    const [xi, si, vi] = [col(src, block.x), col(src, block.series), col(src, block.value)];
    const by = new Map<string, { x: string; v: number }[]>();
    src.rows.forEach(r => { const v = num(r[vi]); if (v === null) return; const k = word(r[si]); by.set(k, [...(by.get(k) ?? []), { x: String(r[xi]), v }]); });
    const series = [...by.entries()].map(([name, points]) => ({ name, points: points.sort((a, b) => a.x.localeCompare(b.x)) }));
    return <Multiples series={series} fmt={v => fmtFor(src, block.value, ctx.currency)(v)} />;
  },
  heat: ({ block, src, ctx }) => {
    if (!src) return null;
    const [li, si, vi, ci] = [col(src, block.label), col(src, block.series), col(src, block.value), col(src, block.compare)];
    const rowsOf = [...new Set(src.rows.map(r => word(r[li])))];
    const colsOf = [...new Set(src.rows.map(r => word(r[si])))];
    const cell = (a: string, b: string) => src.rows.find(r => word(r[li]) === a && word(r[si]) === b);
    return (
      <table className="aug-fs-sm" style={{ width: "100%", borderCollapse: "collapse" }} data-testid="edition-heat">
        <thead><tr><th />{colsOf.map(c => <th key={c} style={{ fontWeight: 500, color: "var(--t3)", padding: "6px 8px" }}>{c.replace(/_/g, " ")}</th>)}</tr></thead>
        <tbody>{rowsOf.map(a => (
          <tr key={a}><td style={{ color: "var(--t1)", padding: "8px 10px", borderTop: RULE }}>{a}</td>{colsOf.map(b => {
            const r = cell(a, b); if (!r) return <td key={b} style={{ textAlign: "center", color: "var(--t4)", borderTop: RULE }}>·</td>;
            const now = num(r[vi]), base = ci >= 0 ? num(r[ci]) : null;
            const ch = now !== null && base ? now / base - 1 : null, thin = now !== null && now < 30;
            const tint = thin || ch === null ? "transparent" : ch > 0 ? "var(--amb1)" : "var(--grn1)";
            return <td key={b} title={thin ? "under 30 — too few to call" : undefined}
              style={{ textAlign: "center", padding: "8px 10px", borderTop: RULE, background: tint, color: thin ? "var(--t3)" : "var(--t1)" }}>
              {fmtFor(src, block.value, ctx.currency)(now)} {ch !== null && <span style={{ color: "var(--t3)" }}>{fmtChange(now, base, "")}</span>}</td>;
          })}</tr>))}</tbody>
      </table>
    );
  },
  progress: ({ block, src, ctx }) => {
    if (!src) return null;
    const [li, vi] = [col(src, block.label), col(src, block.value)];
    const rows = src.rows.map(r => ({ label: word(r[li]), v: num(r[vi]) ?? 0 }));
    return <ProgressBars rows={rows} fmt={v => fmtFor(src, block.value, ctx.currency)(v)} />;
  },
  line: ({ block, src, ctx }) => {
    if (!src) return null;
    const [xi, vi] = src.kind === "check" ? [0, 1] : [col(src, block.x), col(src, block.value)];
    const points = src.rows.map(r => ({ x: String(r[xi]), v: num(r[vi]) as number })).filter(p => p.v !== null);
    return <LineMark points={points} mark={block.mark} fmt={v => fmtFor(src, block.value, ctx.currency)(v)} />;
  },
  control: ({ block, src, ctx }) => {
    if (!src) return null;
    const i = col(src, block.column);
    const values = [...new Set(src.rows.map(r => word(r[i])))].slice(0, 8);
    return (
      <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
        <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>{block.title || `Look at one ${block.column?.replace(/_/g, " ")}`}</span>
        <Segmented label={block.title || "Choose one"} value={ctx.controls[block.id] ?? "All"} onChange={v => ctx.setControl(block.id, v)}
          options={["All", ...values].map(v => ({ value: v, label: v }))} />
      </div>
    );
  },
  decision: p => <DecisionBody {...p} />,
  context: p => <ContextBody {...p} />,
  quiet: ({ block, ctx }) => <p className="aug-fs-ui" style={{ color: "var(--t3)", margin: 0 }}><CitedText text={block.text} onCite={ctx.onCite} sources={ctx.sources} sourceOrder={ctx.sourceOrder} /></p>,
};

/** The way back on a card a reader has drilled: each earlier version a button, back to the one the model wrote. */
function DrillTrail({ card, trail, ctx }: { card: string; trail: DrillStep[]; ctx: Ctx }) {
  return (
    <nav aria-label="Versions of this card" data-testid="edition-drill-trail" className="aug-fs-xs"
      style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap", marginBottom: 8 }}>
      <Button size="xs" variant="ghost" disabled={!!ctx.drilling} title="This card as the model wrote it, for this period and reader"
        onClick={() => ctx.onDrillBack(card, 0)}>Original</Button>
      {trail.map((step, i) => (
        <Fragment key={step.block.id}>
          <span aria-hidden style={{ color: "var(--t3)" }}>›</span>
          {i < trail.length - 1
            ? <Button size="xs" variant="ghost" disabled={!!ctx.drilling} onClick={() => ctx.onDrillBack(card, i + 1)}>{step.label}</Button>
            : <span aria-current="step" style={{ color: "var(--t1)" }}>{step.label}</span>}
        </Fragment>
      ))}
    </nav>
  );
}

const NO_STEPS: DrillStep[] = [];

function BlockCard({ block: written, ctx, actions }: { block: EditionBlock; ctx: Ctx; actions?: React.ReactNode }) {
  const trail = ctx.trails[written.id] ?? NO_STEPS;
  const block = trail.at(-1)?.block ?? written;
  // A version can be far shorter than the one it replaced: the reader who clicked stays on this card.
  const card = useRef<HTMLElement>(null);
  const version = block.id;
  useEffect(() => {
    if (version !== written.id) card.current?.scrollIntoView?.({ block: "nearest" });
  }, [version, written.id]);
  const src = block.source ? ctx.sources[block.source] : undefined;
  const known = (BLOCK_TYPES as readonly string[]).includes(block.type);
  const bare = block.type === "lead" || block.type === "quiet";
  const drills = drillOptions(block, ctx.sources, ctx.drillColumns);
  const decision = block.type === "decision";
  // asked about by the card the model wrote; the server reads the drill it draws now from the edition (§6 item 46)
  const askable = known && isAskable(written.type) && !!ctx.onAsk;
  // A block the model left untitled still says what it shows: its source's own label.
  const title = block.title || (src && !bare && !decision && block.type !== "control" && block.type !== "context" ? src.label : "");
  return (
    <section className={styles.module} ref={card} data-testid="edition-block" data-type={block.type}
      style={{ margin: decision ? "12px 0" : "6px 0", padding: bare ? "4px 0" : "16px 18px", borderRadius: "var(--r3)",
               // a block is its surface on the ground; a drill keeps one mark, the accent's stripe (2026-11-20, borders are
               // the exception)
               background: bare ? "transparent" : decision ? "var(--amb1)" : "var(--bg-2)",
               borderLeft: !bare && block.kicker === "Drill" ? "3px solid var(--blue4)" : undefined }}>
      {(block.kicker || title) && block.type !== "control" && (
        <>
          {trail.length > 0 ? <DrillTrail card={written.id} trail={trail} ctx={ctx} />
            : block.kicker && <div className="aug-label" style={{ color: decision ? "var(--amb4)" : undefined, marginBottom: 6 }}>{block.kicker}</div>}
          {title && <h3 className={block.type === "lead" ? "aug-fs-display" : "aug-fs-h1"} style={{ color: "var(--t1)", fontWeight: 600, margin: "0 0 8px", lineHeight: 1.3 }}><CitedText text={title} onCite={ctx.onCite} sources={ctx.sources} sourceOrder={ctx.sourceOrder} /></h3>}
        </>
      )}
      {known && block.text && !["lead", "figure", "decision", "quiet", "context"].includes(block.type) &&
        <p className="aug-fs-ui" style={{ margin: "0 0 12px", lineHeight: 1.55 }}>
          <CitedText text={block.text} onCite={ctx.onCite} sources={ctx.sources} sourceOrder={ctx.sourceOrder} />
        </p>}
      {known ? BODY[block.type as BlockType]({ block, src, ctx })
        : <Missing what={`This edition has a block of type “${block.type}”, which this page cannot draw.`} />}
      {known && block.type !== "lead" && block.sub && <p className="aug-fs-sm" style={{ margin: "10px 0 0", color: "var(--t2)" }}>
        <CitedText text={block.sub} onCite={ctx.onCite} sources={ctx.sources} sourceOrder={ctx.sourceOrder} />
      </p>}
      {(src || drills.length > 0 || askable || actions) && !bare && !decision && (
        <div style={{ display: "flex", alignItems: "center", gap: 6, marginTop: 10, flexWrap: "wrap" }}>
          {drills.map(d => (
            <Button key={d.column} size="xs" variant="secondary" disabled={!!ctx.drilling}
              onClick={() => ctx.onDrill(written.id, block, d.column, d.segment)}>
              {ctx.drilling === `${block.id}:${d.column}` ? "Drilling…" : drillLabel(d.column, d.segment)}
            </Button>
          ))}
          {actions}
          <span style={{ marginLeft: "auto", display: "flex", alignItems: "center", gap: 10 }}>
            {askable && <AskAbout card={written.id} ctx={ctx} />}
            {src && <span role="button" tabIndex={0} className="aug-fs-xs" style={{ color: "var(--t3)", cursor: "pointer", borderBottom: "1px dotted var(--t3)" }}
              onClick={() => ctx.onCite(src.id)} onKeyDown={e => { if (e.key === "Enter") ctx.onCite(src.id); }}>
              source{src.status !== "final" ? ` · ${src.status}` : ""}</span>}
          </span>
        </div>
      )}
      {bare && (askable || actions) && <div className="flex flex-wrap gap-2 mt-2">
        {actions}
        {askable && <AskAbout card={written.id} ctx={ctx} />}
      </div>}
    </section>
  );
}

export function ReportModules({ blocks, actions, sources, figures, drillColumns, sourceOrder, period, currency, connectionId, schema, onCite, onDrill, onDrillBack,
                                onDecide, drilling, trails, teams = NO_TEAMS, given = NONE_GIVEN, onGive, giving = "", onAsk,
                                asking = "", shared }: {
  actions?: React.ReactNode;
  blocks: EditionBlock[];
  sources: Record<string, EditionSource>;
  figures: EditionFigure[];
  drillColumns?: Record<string, string[]>;
  sourceOrder?: string[];
  period?: string;
  currency: string;
  connectionId: string;
  schema?: string;
  onCite: (sourceId: string) => void;
  onDrill: (card: string, block: EditionBlock, column: string, segment?: unknown) => void;
  onDrillBack: (card: string, keep: number) => void;
  onDecide: (action: string, block: EditionBlock) => void;
  drilling: string;
  trails: Record<string, DrillStep[]>;
  teams?: { id: string; name: string }[];
  given?: EditionGiven[];
  onGive?: (block: EditionBlock, groupId: string) => void;
  giving?: string;
  /** Point the edition's one ask at a part, by its written block's id (§6 item 46). */
  onAsk?: (card: string) => void;
  /** The part the ask is pointed at now. */
  asking?: string;
  /** When one edition is drawn in several places (its storylines, then the rest): the control blocks' choices and
   *  every block of the edition, held by the page — so a control in one place still fades the rows of a block that
   *  listens to it in another. */
  shared?: { controls: Record<string, string>; setControl: (id: string, v: string) => void; all: EditionBlock[] };
}) {
  const [own, setOwn] = useState<Record<string, string>>({});
  const controls = shared?.controls ?? own;
  const setControls = shared ? undefined : setOwn;
  const every = shared?.all ?? blocks;
  const [keyTypes, setKeyTypes] = useState<Map<string, string>>(new Map());
  const { ready, allows } = useExperience();
  const wantsLinks = ready && allows("ontology") && blocks.some(b => b.type === "table" && b.link);
  useEffect(() => {
    if (!wantsLinks) return;
    let alive = true;
    getObjectCatalog(connectionId, schema).then(c => { if (alive) setKeyTypes(objectKeyColumns(c)); })
      .catch(() => { /* rows stay plain text when the catalog cannot be read */ });
    return () => { alive = false; };
  }, [wantsLinks, connectionId, schema]);
  const ctx: Ctx = useMemo(() => ({
    sources, sourceOrder, period, figures: Object.fromEntries(figures.map(f => [f.id, f])), drillColumns, controls,
    controlBlocks: Object.fromEntries(every.filter(b => b.type === "control").map(b => [b.id, b])),
    setControl: (id, v) => (shared ? shared.setControl(id, v) : setControls?.(c => ({ ...c, [id]: v }))), currency, connectionId, schema, keyTypes: wantsLinks ? keyTypes : new Map(),
    onCite, onDrill, onDrillBack, onDecide, drilling, trails, teams, given, onGive, giving, onAsk, asking,
  }), [sources, sourceOrder, period, figures, drillColumns, controls, every, shared, setControls, currency, connectionId, schema, keyTypes, wantsLinks, onCite, onDrill, onDrillBack, onDecide,
       drilling, trails, teams, given, onGive, giving, onAsk, asking]);
  return <>{withUniqueKeys(blocks, b => b.id).map(([key, b]) => <BlockCard key={key} block={b} ctx={ctx} actions={actions} />)}</>;
}
