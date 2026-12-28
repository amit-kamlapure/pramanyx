"use client";

/**
 * Learned — what the platform picked up from its own work on a connection, on a page (2026-11-25, the Atlas-by-Area
 * plan's A3). Until now only the coworker could read it (`read_learned`). A ledger leads with its list (CLARITY): one
 * line of what there is, an Area to narrow it to — or what sits in none — and words to search it by; then each item in
 * the one standing's order (A2), saying what it is, why it stands where it does, what it read, its Area.
 *
 * Promote drafts a Definition from an item, in the person's own name: the word (guessed, theirs to change), its Area,
 * what it means, and a line saying where it came from — a draft until its owner publishes it, or a suggested edit when
 * someone already defines the word. The form opens under its own row, never over the page.
 */
import { useEffect, useState } from "react";

import { Card, Empty, MUTED, ROW } from "@/components/clarity/kit";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { Loading, ReadFailed } from "@/components/ui/states";
import { Textarea } from "@/components/ui/textarea";
import { ListSearch } from "./ListSearch";
import styles from "./Workspace.module.css";
import { countNoun, formatCount } from "@/lib/format";
import {
  KIND_WORDS, NO_AREA, promoteLearned, readLearned, whereFrom, wordOf, type Learned, type LearnedItem, type Promoted,
} from "@/lib/learned";

/** Promote a learned item to a draft Definition — here under its row, and on the Atlas in an opened item's tab (A4b). */
export function PromoteForm({ connId, item, areas, onDone, onCancel }: {
  connId: string; item: LearnedItem; areas: { id: string; name: string }[];
  onDone: (p: Promoted) => void; onCancel: () => void;
}) {
  const [term, setTerm] = useState(wordOf(item.text));
  const [area, setArea] = useState(item.area);
  const [text, setText] = useState(item.text.replace(/^Restated:\s*/i, ""));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const save = () => {
    setBusy(true); setError("");
    promoteLearned(connId, item, { term, text, area }).then(onDone)
      .catch((e: Error) => setError(e.message)).finally(() => setBusy(false));
  };
  return (
    <div data-testid="learned-promote" className={styles.promote}>
      <label className="aug-fs-chrome" htmlFor={`promote-term-${item.ref}`} style={MUTED}>The word</label>
      <Input id={`promote-term-${item.ref}`} value={term} onChange={(e) => setTerm(e.target.value)} maxLength={120} />
      <label className="aug-fs-chrome" htmlFor={`promote-area-${item.ref}`} style={MUTED}>Its Area</label>
      <SelectField id={`promote-area-${item.ref}`} value={area} onChange={(e) => setArea(e.target.value)}>
        <option value="">Every Area</option>
        {areas.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
      </SelectField>
      <label className="aug-fs-chrome" htmlFor={`promote-text-${item.ref}`} style={{ ...MUTED, alignSelf: "start", paddingTop: 6 }}>What it means</label>
      <Textarea id={`promote-text-${item.ref}`} value={text} rows={4} onChange={(e) => setText(e.target.value)} />
      <span className="aug-fs-chrome" style={MUTED}>{whereFrom(item)} A draft until its owner publishes it.</span>
      <span style={{ ...ROW, gap: 6 }}>
        <Button size="sm" disabled={busy || !term.trim() || !text.trim()} onClick={save}>Save the draft</Button>
        <Button size="sm" variant="ghost" disabled={busy} onClick={onCancel}>Cancel</Button>
        {error && <span role="alert" className="aug-fs-chrome" style={{ color: "var(--red4)" }}>{error}</span>}
      </span>
    </div>
  );
}

function Row({ connId, item, areaName, areas }: {
  connId: string; item: LearnedItem; areaName: (id: string) => string; areas: { id: string; name: string }[];
}) {
  const [promoting, setPromoting] = useState(false);
  const [promoted, setPromoted] = useState<Promoted | null>(null);
  const meta = [KIND_WORDS[item.kind] ?? item.kind, item.tables.length ? item.tables.join(", ") : "No table",
    item.area ? areaName(item.area) : "No area", item.times > 1 ? `Recorded ${formatCount(item.times)} times` : ""];
  return (
    <div data-testid="learned-row" className={styles.entry}>
      <div className={styles.row}>
        <div className={styles.content}>
          <div className={styles.title}>{item.text}</div>
          <div className={styles.detail} data-testid="learned-why">{item.why}</div>
          <div className={styles.meta}>{meta.filter(Boolean).join(" · ")}</div>
          {promoted && (
            <span className="aug-fs-chrome" data-testid="learned-promoted" style={{ color: "var(--t2)" }}>
              {promoted.suggested ? `“${promoted.term}” is already defined — filed as a suggested edit for its owner. `
                : `Drafted as “${promoted.term}”. `}
              <a href={promoted.href}>Open it</a>
            </span>
          )}
        </div>
        {item.kind !== "trusted_query" && !promoted && (
          <Button size="sm" variant="secondary" style={{ flexShrink: 0 }} aria-expanded={promoting}
            onClick={() => setPromoting((p) => !p)}>Promote</Button>
        )}
      </div>
      {promoting && (
        <PromoteForm connId={connId} item={item} areas={areas}
            onDone={(p) => { setPromoted(p); setPromoting(false); }} onCancel={() => setPromoting(false)} />
      )}
    </div>
  );
}

export function LearnedPanel({ connId }: { connId: string }) {
  const [area, setArea] = useState("");
  const [typed, setTyped] = useState("");
  const [about, setAbout] = useState("");
  const [learned, setLearned] = useState<Learned | null>(null);
  const [failed, setFailed] = useState("");

  const [refresh, setRefresh] = useState(0);
  const [pending, setPending] = useState(true);
  function beginSearch() {
    setPending(true);
    setFailed("");
  }

  useEffect(() => {
    if (typed === about) return;
    const t = window.setTimeout(() => { beginSearch(); setAbout(typed); }, 250);
    return () => window.clearTimeout(t);
  }, [typed, about]);

  useEffect(() => {
    let current = true;
    readLearned(connId, { area, about }).then(data => { if (current) setLearned(data); })
      .catch(e => { if (current) setFailed(e instanceof Error ? e.message : String(e)); })
      .finally(() => { if (current) setPending(false); });
    return () => { current = false; };
  }, [connId, area, about, refresh]);

  const failure = failed && <ReadFailed what="learned items" error={failed} onRetry={() => { beginSearch(); setRefresh(n => n + 1); }} />;
  if (!learned) return failure || <Loading what="learned items" />;

  const names = new Map(learned.areas.map(a => [a.id, a.name]));
  const areaName = (id: string) => names.get(id) ?? id;
  const searching = pending || typed !== about;
  const limited = learned.matched > learned.items.length;
  return (
    <Card testId="learned-panel" label="Learned" right={
      <span className={styles.meta} data-testid="learned-summary">
        {countNoun(learned.total, "item")} · {formatCount(learned.total - learned.unplaced)} assigned · {formatCount(learned.unplaced)} without an area
        {learned.folded > 0 && ` · ${countNoun(learned.folded, "repeat")} combined`}
      </span>
    }>
      <div className={styles.toolbar}>
        <ListSearch label="Search what was learned" placeholder="Search by text or table" value={typed} onChange={setTyped} />
        <SelectField value={area} aria-label="Area" className={styles.area} onChange={e => { beginSearch(); setArea(e.target.value); }}>
          <option value="">All areas</option>
          <option value={NO_AREA}>{`No area (${formatCount(learned.unplaced)})`}</option>
          {learned.areas.filter(a => a.count > 0 || a.id === area).map(a =>
            <option key={a.id} value={a.id}>{`${a.name} (${formatCount(a.count)})`}</option>)}
        </SelectField>
        <span role="status" className={styles.meta}>
          {searching ? "Searching…" : failed ? "" : limited ? `First ${learned.items.length} of ${formatCount(learned.matched)}` :
            (about || area) && countNoun(learned.matched, "match", "matches")}
        </span>
      </div>
      {failure}
      {learned.withheld && (
        <div className="aug-fs-chrome" data-testid="learned-withheld" style={{ color: "var(--amb4)" }}>{learned.withheld.notice}</div>
      )}
      {/* Keep matching rows mounted through a refresh so a draft in progress survives. */}
      <div hidden={!!failed || searching}>
        {learned.items.length === 0 ? (
          <Empty>{about || area ? "No matching items." : "No learned items for this connection yet."}</Empty>
        ) : learned.items.map(i => (
          <Row key={i.ref} connId={connId} item={i} areaName={areaName} areas={learned.areas} />
        ))}
        {limited && <p className={styles.note}>Search or select an area to find items beyond the first {learned.items.length}.</p>}
      </div>
    </Card>
  );
}
