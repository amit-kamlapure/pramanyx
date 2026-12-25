"use client";

// Decision details for the selected report and evidence for the Sources panel.
import { useExperience } from "@/lib/profiles";
import { useState, type ReactNode } from "react";

import { VegaChart } from "@/components/charts/vega/VegaChart";
import { Chip, type Tone } from "@/components/clarity/kit";
import { openDeskAction } from "@/components/brief/BriefPaper";
import type { FrontReads } from "@/components/brief/BriefFront";
import { Button } from "@/components/ui/button";
import { Freshness } from "@/components/ui/freshness";
import { Icon } from "@/components/ui/icon";
import type { BriefingEdition, DeskItem, EditionFigure, EditionStoryline, StorylineTrail } from "@/lib/api";
import {
  figureSpec, scoreOf, usualWords,
} from "@/lib/briefingAccount";
import { countNoun, formatCount, utcDayWords } from "@/lib/format";
import { withUniqueKeys } from "@/lib/listKeys";
import { requestTab } from "@/lib/navigate";

// Lines kept on purpose (2026-11-20, borders are the exception): a list's row rule in --b0, and the rule between
// columns or cells worked side by side in --divide. A panel is its surface on the ground, no edge.
const RULE = "1px solid var(--b0)";
const DIVIDE = "1px solid var(--divide)";
const NUM: React.CSSProperties = { fontVariantNumeric: "tabular-nums" };
const PANEL: React.CSSProperties = { background: "var(--bg-2)", borderRadius: "var(--r3)" };
const STATE: Record<EditionStoryline["state"], { label: string; tone: Tone }> = {
  new: { label: "New", tone: "accent" }, developing: { label: "Developing", tone: "amber" }, decided: { label: "Decided", tone: "up" },
};
const day = (iso?: string): string => (iso ? utcDayWords(iso) : "");
const same = (a: string, b: string) => a.trim().toLowerCase() === b.trim().toLowerCase();

/** An explanation, as an icon to hover or focus (the user, 2026-11-12: "Remove what is just FYI or explanation.. it
 *  can be a simple info icon or just be removed"). What a reader must know to act stays in words on the page. */
export function Info({ children }: { children: string }) {
  return (
    <span role="img" aria-label={children} title={children} tabIndex={0} data-testid="info"
      style={{ display: "inline-flex", verticalAlign: "-2px", color: "var(--t3)", cursor: "help" }}>
      <Icon name="info" size={13} />
    </span>
  );
}

function Cell({ label, info, big, tone, children }: { label: string; info?: string; big: ReactNode; tone?: "none" | "done"; children?: ReactNode }) {
  return (
    <div style={{ padding: "10px 14px", borderRight: DIVIDE, marginRight: -1, minWidth: 0 }}>
      <div className="aug-label" style={{ display: "flex", gap: 6, alignItems: "center" }}>{label}{info && <Info>{info}</Info>}</div>
      <div className="aug-fs-ui" style={{ ...NUM, fontWeight: 600, margin: "3px 0 0",
        color: tone === "none" ? "var(--amb4)" : tone === "done" ? "var(--grn4)" : "var(--t1)" }}>{big}</div>
      {children}
    </div>
  );
}

function Trail({ trail, onCite }: { trail: StorylineTrail[]; onCite: (source: string) => void }) {
  return (
    <ol data-testid="storyline-trail" style={{ listStyle: "none", margin: 0, padding: 0, marginLeft: 4, borderLeft: "2px solid var(--b1)" }}>
      {trail.map((t, i) => (
        <li key={i} className="aug-fs-chrome" style={{ position: "relative", padding: "0 0 10px 14px", color: "var(--t2)" }}>
          <span aria-hidden style={{ position: "absolute", left: -6, top: 5, width: 8, height: 8, boxSizing: "content-box",
            background: t.now ? "var(--blue4)" : "var(--bg-1)",
            border: `2px ${t.open ? "dashed var(--amb4)" : `solid ${t.now ? "var(--blue4)" : "var(--t3)"}`}` }} />
          <time className="aug-fs-xs" style={{ display: "block", color: "var(--t3)" }}>{t.when ? day(t.when) : "Open"}</time>
          {t.says}
          {t.source && <>{" "}<Button size="xs" variant="link" onClick={() => onCite(t.source!)}>source</Button></>}
        </li>
      ))}
    </ol>
  );
}

export function StoryDecision({ story:s, figures, period, readerName, teams, onCite, onOwner, onDecide, busy }: {
  story: EditionStoryline;
  figures: EditionFigure[];
  /** "week" · "month" · … — the edition's range, in the chart's caption. */
  period: string;
  /** The team the page is read as, or "" for the organisation: a storyline that team owns is "yours". */
  readerName: string;
  teams: { id: string; name: string }[];
  onCite: (source: string) => void;
  /** Say who owns the metric a storyline stands on ("" = nobody). */
  onOwner: (story: EditionStoryline, owner: string) => void;
  /** Open the form that takes a decision on a storyline. */
  onDecide: (story: EditionStoryline) => void;
  /** The storyline whose owner is being written. */
  busy: string;
}) {
  const { ready, allows } = useExperience();
  const record = ready && allows("record");
  const [giving, setGiving] = useState("");
  const byId = Object.fromEntries(figures.map(f => [f.id, f]));
  const mine = !!readerName && !!s.owner && same(s.owner, readerName);
  const anchor = byId[s.anchor];
  const worth = s.worth.value != null ? `${s.worth.unit ? `${s.worth.unit} ` : ""}${s.worth.text}` : "Not sized";
  return (
    <div data-testid="storyline" data-state={s.state} style={{overflowWrap:"anywhere"}}>
      <div className="flex items-baseline flex-wrap gap-2 mb-3">
        <Chip tone={STATE[s.state].tone}>{STATE[s.state].label}</Chip>
        <strong>{s.head}</strong>
        {s.status !== "final" && <Chip tone="amber">{s.status.replace("_", " ")}</Chip>}
        {!s.called && <Chip title="The measure is outside its usual range but the change is unconfirmed">Unconfirmed</Chip>}
      </div>
      <div data-testid="storyline-four" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(min(100%,180px),1fr))", background: "var(--bg-0, transparent)",
                                                 borderRadius: "var(--r3)", marginBottom: 16, overflow: "hidden" }}>
        <Cell label="Owner" big={s.owner || "No owner"} tone={s.owner ? undefined : "none"}
          info={s.owner_from === "decision" ? "The Record names them owner of its decision."
            : s.owner_from === "metric" ? `Owns ${anchor?.label ?? s.metric}, the metric this storyline stands on.`
            : s.kind === "figures" ? `Nobody owns ${anchor?.label ?? s.metric}. An owner is set on the metric, so it carries to every edition.`
            : "The Record names no owner for this decision."}>
          {s.kind === "figures" && record && (
            <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 8 }}>
              {readerName && !mine && <Button size="xs" disabled={busy === s.id} onClick={() => onOwner(s, readerName)}>Take it for {readerName}</Button>}
              <Button size="xs" variant="outline" aria-expanded={giving === s.id} onClick={() => setGiving(giving === s.id ? "" : s.id)}>
                {s.owner ? "Hand it on" : "Give it to a team"}</Button>
              {giving === s.id && (teams.length ? teams.filter(t => !same(t.name, s.owner)).map(t => (
                <Button key={t.id} size="xs" variant="outline" disabled={busy === s.id} data-testid="storyline-give"
                  onClick={() => { onOwner(s, t.name); setGiving(""); }}>{t.name}</Button>
              )) : <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>no function groups yet</span>)}
              {giving === s.id && s.owner && <Button size="xs" variant="outline" disabled={busy === s.id} onClick={() => { onOwner(s, ""); setGiving(""); }}>Nobody</Button>}
            </div>
          )}
        </Cell>
        <Cell label="Worth" big={worth} tone={s.worth.value == null ? "none" : undefined}
          info={(s.worth.value != null ? s.worth.says : s.worth.why) || undefined} />
        <Cell label={s.decision?.taken ? `Decided${s.decision.decided ? ` ${day(s.decision.decided)}` : ""}${s.decision.by ? ` · ${s.decision.by}` : ""}`
                      : s.decision ? "Proposed · not taken" : "No decision"}
          info={s.decision?.taken ? s.decision.where || undefined
            : "Taking a decision books it in the Record with what it is expected to change, before the fact."}
          big={s.decision?.text || "—"}>
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 8 }}>
            {record && (s.decision?.taken
              ? s.decision.id && <Button size="xs" variant="outline" onClick={() => requestTab("decisions", { id: String(s.decision!.id) })}>Open the decision</Button>
              : s.kind === "figures" && <Button size="xs" data-testid="storyline-decide" onClick={() => onDecide(s)}>{s.decision ? "Decide it" : "Propose a decision"}</Button>)}
          </div>
        </Cell>
        <Cell label="Checked" tone={s.check.state === "booked" || s.check.state === "reviewed" ? "done" : "none"} info={s.check.says}
          big={<span data-testid="storyline-check" data-state={s.check.state}>{s.check.state === "none" ? "Nothing to check" : s.check.state === "reviewed" ? "Reviewed"
            : `Review ${s.check.on ? day(s.check.on) : "date not set"}${s.check.state === "unscored" ? " · nothing to score" : ""}`}</span>} />
      </div>
      <div style={{ display: "grid", gridTemplateColumns: anchor ? "repeat(auto-fit,minmax(min(100%,300px),1fr))" : "minmax(0,1fr)", gap: 28, alignItems: "start" }}>
        {anchor && (
          <figure style={{ margin: 0, minWidth: 0 }}>
            <figcaption className="aug-fs-xs" style={{ color: "var(--t3)", display: "flex", gap: 10, marginBottom: 4 }}>
              <span>{anchor.label}, last {countNoun(anchor.series.length, period)}</span>
              <span style={{ marginLeft: "auto" }}><Button size="xs" variant="link" onClick={() => onCite(anchor.id)}>source</Button></span>
            </figcaption>
            <VegaChart spec={figureSpec(anchor)} tier={2} height={190} />
            {s.figures.length > 1 && (
              <p className="aug-fs-xs" data-testid="storyline-with" style={{ ...NUM, color: "var(--t3)", margin: "8px 0 0" }}>
                Also outside usual: {s.figures.slice(1).map(id => byId[id]).filter(Boolean).map(f => `${f.label} ${f.current_text}`).join(" · ")}
              </p>
            )}
          </figure>
        )}
        <div>
          <div className="aug-label" style={{ marginBottom: 8 }}>The trail</div>
          <Trail trail={s.trail} onCite={onCite} />
        </div>
      </div>
    </div>
  );
}

const KIND: Record<string, string> = {
  answer: "Answer", inquiry: "Question", disagree: "Dispute", lag: "Data lag", metric: "Metric", unmeasured: "Not measured",
  undated: "No date", waiting: "Waiting for data", proposed_run: "Proposed deep analysis", proposed_metric: "Proposed metric", trend: "Finding",
};
const CLAMP: React.CSSProperties = { display: "-webkit-box", WebkitLineClamp: 2, WebkitBoxOrient: "vertical", overflow: "hidden" };

function Ledger({ title, info, testid, children }: { title: string; info: string; testid: string; children: ReactNode }) {
  return (
    <section data-testid={testid} style={{ ...PANEL, padding: "12px 14px", minWidth: 0 }}>
      <h3 className="aug-label" style={{ margin: "0 0 2px", display: "flex", gap: 6, alignItems: "center" }}>{title}<Info>{info}</Info></h3>
      {children}
    </section>
  );
}

/** One line of a ledger: what it is, one quiet line under it, and its next step when it has one. Long words are held
 *  to two lines, whole on hover — a ledger is scanned, not read. */
function Entry({ title, sub, action }: { title: string; sub?: string; action?: ReactNode }) {
  return (
    <div data-testid="ledger-entry" style={{ display: "grid", gridTemplateColumns: "minmax(0,1fr) auto", gap: "2px 10px", padding: "7px 0", borderTop: RULE }}>
      <span className="aug-fs-chrome" title={title} style={{ ...CLAMP, color: "var(--t1)" }}>{title}</span>
      {action && <span style={{ gridRow: "1 / 3", gridColumn: 2 }}>{action}</span>}
      {sub && <span className="aug-fs-sm" title={sub} style={{ ...CLAMP, ...NUM, gridColumn: 1, color: "var(--t3)" }}>{sub}</span>}
    </div>
  );
}

const quiet = (words: string) => <p className="aug-fs-sm" style={{ color: "var(--t3)", margin: "6px 0 0" }}>{words}</p>;
const more = (n: number, words: string) => n > 0 && (
  <div className="aug-fs-xs" style={{ color: "var(--t3)", padding: "7px 0 0", borderTop: RULE }}>{formatCount(n)} more {words}</div>
);

function deskEntries(items: DeskItem[] | null | undefined, connectionId: string, withKind: boolean, allows: (id: string) => boolean): ReactNode {
  if (items == null) return quiet("Its store could not be read.");
  return withUniqueKeys(items, it => `${it.kind}:${it.source.ref}:${it.title}`).map(([k, it]) => (
    <Entry key={k} title={it.title}
      sub={[withKind ? KIND[it.kind] ?? it.kind.replace(/_/g, " ") : "", it.text, it.as_of ? day(it.as_of) : "", it.status === "Provisional" ? "provisional" : ""]
        .filter(Boolean).join(" · ")}
      action={it.action && allows(it.action.kind === "inquiry" ? "record" : "semantic") && <Button size="xs" variant="outline" onClick={() => openDeskAction(it.action!, connectionId)}>{it.action.verb}</Button>} />
  ));
}

/**
 * The record under the storylines — four ledgers side by side: how the range read against its usual ranges, what was
 * recorded lately, what the edition cannot say yet (the desk's gaps and everything the edition held back, left out or
 * did not read), and what waits on a person. The desk's are read by the page's one desk read (`useBriefFront`) and
 * each keeps its next step; a store that could not be read says so in its ledger.
 */
export function RecordLedgers({ figures, edition, desk, connectionId, notRead }: {
  figures: EditionFigure[];
  edition: BriefingEdition;
  /** The page's desk read; absent in a Data Canvas, whose edition reads only its own tables. */
  desk?: FrontReads["desk"];
  connectionId: string;
  /** What the edition did not read, each with why. */
  notRead: { label: string; reason: string }[];
}) {
  const s = scoreOf(figures);
  const out = [...s.above, ...s.below];
  const held = [
    ...(edition.withheld ?? []).map(w => ({ title: `Held back${w.sentence ? `: “${w.sentence}”` : " a block"}`, sub: w.why })),
    ...(edition.left_out ?? []).map(l => ({ title: "Left out", sub: l })),
    ...notRead.map(n => ({ title: `Not read: ${n.label}`, sub: n.reason })),
  ];
  const { allows } = useExperience();
  const d = desk?.data;
  const reading = desk === null ? quiet("Reading the desk…") : desk?.error ? quiet(`The desk could not be read — ${desk.error}.`) : null;
  return (
    <>
      <div data-testid="record-ledgers" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: 12, alignItems: "stretch" }}>
        <Ledger title="Kept score" testid="account-score" info="Each figure read against its own usual range — counted from the measurement, never written.">
          {s.read === 0 ? quiet("No figure was read against a usual range.") : (
            <>
              {out.slice(0, 4).map(f => (
                <Entry key={f.id} title={f.label} sub={`usual ${usualWords(f)} · read ${f.current_text}${f.outside ? "" : " · not called"}`} />
              ))}
              <Entry title={`${s.inside} of ${s.read} read inside their usual range`} sub={`${s.above.length} above · ${s.below.length} below`} />
            </>
          )}
        </Ledger>
        {desk !== undefined && (
          <Ledger title="Closed lately" testid="brief-trends" info="Answers and findings recorded in the last 30 days, newest first.">
            {reading ?? (d?.trends?.items?.length === 0 ? quiet("Nothing was recorded in the last 30 days.") : deskEntries(d?.trends?.items, connectionId, false, allows))}
            {more(d?.trends?.more ?? 0, "recorded")}
          </Ledger>
        )}
        <Ledger title="Cannot say yet" testid="edition-withheld" info="What this edition holds back, and why: disputed answers, unmeasured metrics, and every sentence or block it kept off the page.">
          {desk !== undefined && (reading ?? deskEntries(d?.gaps?.items, connectionId, true, allows))}
          {held.map((h, i) => <Entry key={`h-${i}`} title={h.title} sub={h.sub} />)}
          {desk === undefined && held.length === 0 && quiet("Nothing was held back.")}
          {desk !== undefined && !reading && (d?.gaps?.items?.length ?? 0) === 0 && held.length === 0 && quiet("Nothing is held back.")}
          {more(d?.gaps?.more ?? 0, "on the desk")}
        </Ledger>
        {desk !== undefined && (
          <Ledger title="Waits on a person" testid="brief-waiting" info="Proposals nothing moves on until someone acts.">
            {reading ?? (d?.decide?.items?.length === 0 ? quiet("Nothing waits on a person.") : deskEntries(d?.decide?.items, connectionId, true, allows))}
            {more(d?.decide?.more ?? 0, "on the desk")}
          </Ledger>
        )}
      </div>
      {d && (
        <div style={{ display: "flex", gap: 14, alignItems: "center", flexWrap: "wrap", margin: "6px 0 0" }}>
          <Freshness state="live" at={d.as_of} verb="desk read" />
          {Object.entries(d.unread ?? {}).map(([store, why]) => (
            <span key={store} className="aug-fs-xs" data-testid="brief-unread" style={{ color: "var(--t3)" }}>Not read: {store} — {why}</span>
          ))}
        </div>
      )}
    </>
  );
}
