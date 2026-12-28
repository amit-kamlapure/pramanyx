"use client";

/**
 * Arc OC-2 — the release, on the ontology's own screen (ROADMAP §3.56).
 *
 * A change to the ontology — a person's, the explorer's or a pack's — waits in a draft. These
 * screens read the draft; the agent, the Briefing, metrics and automations keep reading what was published. This strip
 * says which release they read, and lists each waiting change the way `GET /ontology/release` classes it: whether it
 * breaks something (ERR), changes what a definition means (MEANING), is worth a look (WARN) or is safe — with the
 * claims, automations and dashboard cards it touches. Publishing is the person's act, refused while anything breaks; a
 * change of meaning restates the claims computed under the old one.
 */
import React, { useCallback, useEffect, useState } from "react";

import { ImpactResults } from "./ImpactResults";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { withUniqueKeys } from "@/lib/listKeys";
import { countNoun, formatCount, formatTimestamp } from "@/lib/format";
import { dayMonth } from "@/lib/home";
import {
  assignReleaseOwner,
  discardDraft,
  getRelease,
  prepareRelease,
  publishRelease,
  type ChangeClass,
  type JoinPreview,
  type LinkImpact,
  type ReleaseChange,
  type ReleaseOwnership,
  type ReleaseState,
} from "@/lib/objectTypes";

/** The hairline between the changes in the list (a list's row rule, --b0); the strip itself has none (2026-11-20). */
const RULE = "1px solid var(--b0)";

/** The class as a person reads it, and its tag colour. */
export const CLASS_LOOK: Record<ChangeClass, { label: string; tag: string }> = {
  ERR: { label: "breaks something", tag: "aug-tag-red" },
  MEANING: { label: "changes a meaning", tag: "aug-tag-amber" },
  WARN: { label: "worth a look", tag: "aug-tag-violet" },
  SAFE: { label: "safe", tag: "aug-tag-gray" },
};

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

function touchesLine(c: ReleaseChange): string {
  const parts: string[] = [];
  if (c.touches.claims.length) parts.push(countNoun(c.touches.claims.length, "claim"));
  if (c.touches.automations.length) parts.push(countNoun(c.touches.automations.length, "automation"));
  if (c.touches.cards.length) parts.push(countNoun(c.touches.cards.length, "dashboard card"));
  if (c.touches.metrics?.length) parts.push(countNoun(c.touches.metrics.length, "approved metric"));
  if (c.touches.cockpits?.length) parts.push(countNoun(c.touches.cockpits.length, "dashboard"));
  return parts.join(" · ");
}

function JoinEvidence({ check }: { check: JoinPreview }) {
  return <div className="aug-fs-sm" style={{ fontVariantNumeric: "tabular-nums", color: "var(--t2)" }}>
    {check.cardinality} · {formatCount(check.rows)} source rows → {formatCount(check.joined)} inner join rows
    {" · "}{formatCount(check.extra)} extra · {formatCount(check.orphans)} unmatched · {formatCount(check.nulls)} null keys
  </div>;
}

function ChangeRow({ change, busy, onDiscard }: {
  change: ReleaseChange; busy: boolean; onDiscard: () => void;
}) {
  const look = CLASS_LOOK[change.class];
  const touched = touchesLine(change);
  return (
    <li style={{ padding: "8px 0", borderTop: RULE, listStyle: "none" }} data-testid="release-change">
      <div style={{ display: "flex", alignItems: "baseline", gap: 8, flexWrap: "wrap" }}>
        <span className={`aug-tag ${look.tag}`}>{look.label}</span>
        <span className="aug-fs-chrome" style={{ color: "var(--t1)" }}>
          {change.kind} <span style={{ fontFamily: "var(--font-mono)" }}>{change.target_id}</span> — {change.change}
        </span>
        {change.by && <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>by {change.by}</span>}
        <span style={{ flex: 1 }} />
        <Button variant="ghost" size="xs" disabled={busy} onClick={onDiscard}>Discard</Button>
      </div>
      <ul style={{ margin: "4px 0 0", padding: 0 }}>
        {change.reasons.filter(r => r.class !== "SAFE" || (change.class === "SAFE" && r.why !== `it is ${change.change}`)).map((r, i) => (
          <li key={`${change.element}-reason-${i}`} className="aug-fs-sm"
            style={{ listStyle: "none", color: r.class === "ERR" ? "var(--red5)" : "var(--t2)" }}>
            {r.why}
          </li>
        ))}
      </ul>
      {change.join_check && <JoinEvidence check={change.join_check} />}
      {touched && (
        <p className="aug-fs-sm" style={{ margin: "4px 0 0", color: "var(--t2)" }}>
          Touches {touched}
          {change.touches.automations.length > 0 && <>: {change.touches.automations.map(a => a.name).join(", ")}</>}
          {(change.touches.cockpits?.length ?? 0) > 0 && <> — {change.touches.cockpits!.map(c => `“${c.title || c.cockpit}”`).join(", ")}</>}
          {change.class === "MEANING" && change.touches.claims.length > 0 && " — publishing restates the claims"}
        </p>
      )}
    </li>
  );
}

function ReleaseOwner({ owner, busy, assign, refresh }: {
  owner: ReleaseOwnership;
  busy: boolean;
  assign: (account: string) => Promise<void>;
  refresh: () => void;
}) {
  const [account, setAccount] = useState<string | null>(null);
  const [problem, setProblem] = useState("");
  const target = account?.trim();
  return <div className="aug-fs-sm" data-testid="release-ownership" style={{ margin: "8px 0", overflowWrap: "anywhere" }}>
    <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
      <span>Current owner · <strong>{owner.current_owner || "Unassigned"}</strong></span>
      {owner.may_assign && account === null &&
        <Button size="xs" variant="outline" disabled={busy} onClick={() => setAccount("")}>
          {owner.current_owner ? "Change owner" : "Assign owner"}
        </Button>}
    </div>
    {owner.owner_needs_review && <div role="status" style={{ color: "var(--t2)" }}>
      The recorded owner no longer meets this workspace’s access requirements. Review the assignment.
    </div>}
    {owner.may_assign && account !== null && <>
      <form style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap", margin: "8px 0" }}
        onSubmit={async e => {
          e.preventDefault();
          if (busy || !target || target === owner.current_owner) return;
          setProblem("");
          try { await assign(target); setAccount(null); }
          catch (err) { setProblem(errorText(err)); }
        }}>
        <Input aria-label="New owner account" value={account} placeholder="Workspace member ID or email"
          disabled={busy} maxLength={254} onChange={e => setAccount(e.target.value)} />
        <Button size="xs" type="submit" disabled={busy || !target || target === owner.current_owner}>Confirm assignment</Button>
        <Button size="xs" type="button" variant="ghost" disabled={busy}
          onClick={() => { setAccount(null); setProblem(""); }}>Cancel</Button>
      </form>
      <span style={{ color: "var(--t2)" }}>The owner must already have access. This handoff is recorded for this release.</span>
      {problem && <div role="alert">{problem} <Button size="xs" variant="outline" onClick={refresh}>Refresh release</Button></div>}
    </>}
    {withUniqueKeys(owner.handoffs, h => JSON.stringify([h.at, h.by, h.to_owner])).map(([key, h]) =>
      <div key={key} className="aug-fs-xs" style={{ color: "var(--t2)" }}>
        {formatTimestamp(h.at, "short")} · {h.by} assigned {h.to_owner}{h.from_owner && ` (previously ${h.from_owner})`}
      </div>)}
  </div>;
}

export function ReleaseStrip({ connectionId, schema, onChanged, version = 0 }: {
  connectionId: string;
  schema?: string;
  /** Called after a publish or a discard, so the screens re-read what they show. */
  onChanged: () => void;
  /** Bumped when something below declares or publishes (the process designer), so the strip re-reads the release. */
  version?: number;
}) {
  const [state, setState] = useState<ReleaseState | null>(null);
  /** The changes, opened from the chip. */
  const [shown, setShown] = useState(false);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [said, setSaid] = useState<string | null>(null);

  const [simulation, setSimulation] = useState<{ review: string; token?: string; answers?: number; impacts: Record<string, LinkImpact> }>();
  const [accepted, setAccepted] = useState(false);
  const request = React.useRef(0);
  const read = useCallback(() => {
    const id = ++request.current;
    getRelease(connectionId, schema).then(next => {
      if (request.current === id) { setState(next); setError(null); }
    }).catch(e => { if (request.current === id) setError(errorText(e)); });
  }, [connectionId, schema, version]);

  useEffect(() => { setState(null); setShown(false); setOpen(false); setSaid(null); setError(null); }, [connectionId, schema]);
  useEffect(() => { setOpen(false); setSimulation(undefined); setAccepted(false); read(); return () => { request.current++; }; }, [read]);

  if (!state) return error ? <Button size="xs" variant="outline" onClick={read}>Retry loading release</Button> : null;

  const changes = state.draft;
  const breaking = changes.filter(c => c.class === "ERR").length;
  const published = state.published;
  const owner = state.ownership;
  const checkpoint = state.checkpoint;
  const recovering = checkpoint?.phase === "applying";
  const integrity = published?.integrity;
  const needsCheck = !recovering && changes.some(c => c.kind === "link" && c.join_check);
  const checked = !!simulation?.token && simulation.review === state.review_id;
  const needsReview = checked && simulation && (changes.some(c => c.join_check?.extra) ||
    Object.values(simulation.impacts).some(i => i.notes.length > 0 ||
      i.items.some(m => m.reason || m.delta !== "0")));
  const canProceed = !busy && !breaking && open && !error && integrity?.matched !== false;
  const reads = published ? `release ${published.number}` : "what was declared before releases";

  const act = async (run: () => Promise<string>) => {
    setBusy(true); setError(null); setSaid(null);
    try {
      setSaid(await run());
      read();
      onChanged();
    } catch (e) {
      setSimulation(undefined);
      setAccepted(false);
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const prepare = async () => {
    if (!state.review_id) return;
    setBusy(true); setSaid(null); setSimulation(undefined); setAccepted(false);
    const id = request.current;
    try {
      const checked = await prepareRelease(connectionId, schema, state.review_id);
      if (id !== request.current) return;
      setSimulation({ review: state.review_id, token: checked?.impact_review, answers: checked?.answers_checked, impacts: checked?.impacts || {} });
      read();
    } catch (e) {
      setSimulation(undefined);
      setAccepted(false);
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  const publish = () => act(async () => {
    const made = await publishRelease(connectionId, schema, state.review_id, checked ? simulation?.token : undefined);
    const restated = made.restated_claims.length;
    return `Published release ${made.number}` + (restated ? ` — ${countNoun(restated, "claim")} restated` : "");
  });
  const discardAll = () => act(async () => `Discarded ${countNoun(await discardDraft(connectionId, schema, undefined, state.review_id), "change")}`);
  const discardOne = (c: ReleaseChange) => act(async () => {
    await discardDraft(connectionId, schema, { kind: c.kind, target_id: c.target_id }, state.review_id);
    return `Discarded the change to ${c.target_id}`;
  });

  // The release as a chip in the ontology's bar (the approved mockup, 2026-10-10): which one everyone reads, and — in
  // amber, because a person publishes — how many changes wait. The chip opens the changes, with Publish and Discard.
  const readsWords = changes.length === 0
    ? `Live · ${reads}${published?.at && published.number > 1 ? `, published ${formatTimestamp(published.at, "short")}` : ""}.`
    : `${countNoun(changes.length, "change")} pending · ${reads} is live.`;
  const name = published ? `Release ${published.number}${published.at ? ` · ${dayMonth(published.at)}` : ""}` : "No release yet";
  return (
    <>
      {changes.length === 0 && !published ? (
        <span className="aug-tag aug-tag-gray" data-testid="release-chip" title={readsWords}>{name}</span>
      ) : (
        <Button variant="ghost" size="xs" data-testid="release-chip" aria-expanded={shown} onClick={() => setShown(v => !v)}
          style={changes.length ? { background: "var(--amb1)", color: "var(--amb4)" } : undefined} title={readsWords}>
          {name}{recovering ? " · Resume publication" : integrity?.matched === false ? " · Review differences" :
            changes.length ? ` · ${changes.length} to publish` : " · History"}
        </Button>
      )}
      {said && !shown && <span className="aug-fs-xs" role="status" style={{ color: "var(--t2)" }}>{said}</span>}
      {shown && (
        // Its own line under the bar's row: the changes are read, not squeezed between chips.
        <section style={{ flexBasis: "100%", padding: "8px 0 4px" }} aria-label="Ontology release"
          data-testid="release-strip">
          <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
            <span className="aug-fs-sm" style={{ color: "var(--t2)" }}>
              {recovering ? checkpoint?.committed ? "Release recorded. Resume to finish cleanup." :
                "Publication interrupted. Readers still see the prior release." : readsWords}
            </span>
            <span style={{ flex: 1 }} />
            {changes.length > 0 && (
              <>
                <Button variant="ghost" size="xs" onClick={() => setOpen(v => !v)} aria-expanded={open}>
                  {open ? "Hide the changes" : "Review the changes"}
                </Button>
                {!recovering && <Button variant="outline" size="xs" disabled={busy || !open || !!error} onClick={discardAll}>Discard all</Button>}
                {!recovering && state.review_id && <Button variant="outline" size="xs" disabled={!canProceed} onClick={prepare}>
                  {checkpoint ? "Recheck release" : "Check release"}
                </Button>}
                <Button size="xs" disabled={!canProceed || (needsCheck && (!checked || (needsReview && !accepted)))} onClick={publish}
                  title={breaking ? `${countNoun(breaking, "change")} would break something — discard or fix first` : undefined}>
                  {recovering ? "Resume publication" : "Publish"}
                </Button>
              </>
            )}
            {changes.length === 0 && (
              <Button variant="ghost" size="xs" onClick={() => setShown(false)}>Close</Button>
            )}
          </div>
          {owner?.version && published && owner.release_id === published.id && state.connection_id === connectionId &&
            <ReleaseOwner key={owner.version} owner={owner} busy={busy || recovering} refresh={read}
              assign={async account => {
                setBusy(true);
                try {
                  const next = await assignReleaseOwner(state.connection_id, state.schema_name, owner, account);
                  setState(current => current?.ownership?.version === owner.version ? { ...current, ownership: next } : current);
                } finally { setBusy(false); }
              }} />}
          {integrity && (integrity.matched ? <p className="aug-fs-xs">
            {countNoun(integrity.count, "declaration")} verified against release {published?.number}
          </p> : <div role="alert" style={{color:"var(--red5)"}}>
            Publication paused. The published declarations differ from the release record.
            {integrity.differences.map(d => <div key={d.element}>{d.element} · {d.reason}</div>)}
            <Button size="xs" variant="outline" onClick={() => { setOpen(false); read(); }}>Verify again</Button>
          </div>)}
          {!error && integrity?.matched !== false && checkpoint?.phase === "prepared" && <p role="status" className="aug-fs-xs">
            Checks passed {formatTimestamp(checkpoint.at, "short")}{checkpoint.by && ` · ${checkpoint.by}`}. {simulation && simulation.review === state.review_id && !!simulation.answers && <>{formatCount(simulation.answers)} protected answers passed. </>}Publishing checks again.
          </p>}
          {open && simulation && simulation.review === state.review_id &&
            Object.entries(simulation.impacts).map(([name, impact]) =>
              <ImpactResults key={name} impact={impact} linkName={name} />)}
          {open && needsCheck && !checked && <p className="aug-fs-sm">Check the release to preview metric impact before publishing.</p>}
          {open && needsCheck && needsReview && <Button size="xs" variant="outline" aria-pressed={accepted}
            onClick={() => setAccepted(!accepted)}>{accepted ? "Impact reviewed ✓" : "Acknowledge changes and gaps"}</Button>}
          {said && <p className="aug-fs-xs" role="status" style={{ margin: "4px 0 0", color: "var(--t2)" }}>{said}</p>}
          {error && <div role="alert" style={{ color: "var(--red5)" }}>{error}
            <Button size="xs" variant="outline" onClick={() => { setOpen(false); read(); }}>Refresh draft</Button>
          </div>}
          {open && changes.length > 0 && (
            <ul style={{ margin: "8px 0 0", padding: 0 }}>
              {changes.map(c => (
                <ChangeRow key={c.element} change={c} busy={busy || !!error || recovering} onDiscard={() => discardOne(c)} />
              ))}
            </ul>
          )}
          {state.releases.length > 0 && <details open={!changes.length} style={{ marginTop: 8 }}>
            <summary>Release history</summary>
            {state.releases.map((r, i) => <details key={r.id} open={i === 0} style={{ borderTop: RULE, padding: "7px 0", overflowWrap: "anywhere" }}>
              <summary style={{ cursor: "pointer", color: "var(--t2)" }}>
                <strong>Release {r.number}</strong> · {formatTimestamp(r.at, "short")} {r.by && ` · ${r.by}`}
                {r.changes?.length ? ` · ${countNoun(r.changes.length, "change")}` : ""}
              </summary>
              {r.changes?.length ? r.changes.map(c => <div key={c.element} className="aug-fs-sm">
                {c.target_id || c.element} · {c.change}
                {c.join_check && <JoinEvidence check={c.join_check} />}
              </div>) : <div>{r.note}</div>}
            </details>)}
          </details>}
        </section>
      )}
      {error && !shown && <span className="aug-fs-xs" role="alert" style={{ color: "var(--red5)" }}>{error}</span>}
    </>
  );
}
