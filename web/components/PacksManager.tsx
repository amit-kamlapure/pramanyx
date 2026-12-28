"use client";

import { useEffect, useState } from "react";
import { Card } from "./clarity/kit";
import { countNoun } from "@/lib/format";
import {
  getPacks, proposePackBindings, bindPack, evaluatePack, setPackStatus, getPackDeltas, setPackDeltaStatus,
  getConnections, getCatalogTree,
  type PackSummary, type BindingCandidateDTO, type PackDeltaDTO,
} from "@/lib/api";
import { PackInstalls } from "@/components/PackInstalls";
import { SelectField } from "@/components/ui/select";
import styles from "./settings/Settings.module.css";
import { Input } from "./ui/input";
import { Icon } from "./ui/icon";
import { ReadFailed } from "./ui/states";
import { Button } from "@/components/ui/button";

// Deploy console for Specialist Packs: propose → bind/verify → evaluate → activate, plus the
// flywheel "expert changelog" (accept/dismiss proposed learnings). Self-contained.
export function PacksManager() {
  const [enabled, setEnabled] = useState(false);
  const [packs, setPacks] = useState<PackSummary[]>([]);
  const [sel, setSel] = useState<string | null>(null);

  const [query, setQuery] = useState("");
  const [showAll, setShowAll] = useState(false);
  const [failed, setFailed] = useState("");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let current = true;
    getPacks().then(r => {
      if (current) { setEnabled(r.enabled); setPacks(r.packs); }
    }).catch(e => { if (current) setFailed(e instanceof Error ? e.message : String(e)); });
    return () => { current = false; };
  }, [attempt]);

  if (failed) return <ReadFailed what="packs" error={failed} onRetry={() => { setFailed(""); setAttempt(n => n + 1); }} />;
  if (!packs.length) return null;
  const term = query.trim().toLowerCase();
  const matches = (p: PackSummary) => !term || [p.id, p.name, p.status || "draft", scopeLabel(p.scope), layerLabel(p)]
    .some(value => value?.toLowerCase().includes(term));

  const results = packs.filter(matches);
  const count = results.length;
  const limit = 6;
  const shown = new Set((term || showAll ? results : results.slice(0, limit)).map(p => p.id));
  return (
    <Card label="Packs" right={<span role="status">{countNoun(count, "pack")}</span>}>
      <div className={styles.packSearch}>
        {!enabled && <span style={{ color: "var(--amb4)" }}>Feature flag off</span>}
        <Input aria-label="Search packs" type="search" leading={<Icon name="search" size={14} />}
          placeholder="Search by name, status or scope" value={query} onChange={e => setQuery(e.target.value)}
          onKeyDown={e => { if (e.key === "Escape") setQuery(""); }} style={{ flex: "1 1 220px", maxWidth: 340 }} />
        {!term && count > limit && (
          <Button variant="outline" aria-expanded={showAll} onClick={() => setShowAll(v => !v)}>
            {showAll ? "Show fewer" : `Show all ${countNoun(count, "pack")}`}
            <Icon name={showAll ? "chevu" : "chevd"} size={12} />
          </Button>
        )}
      </div>
      <div>
        {count === 0 && <p role="status">No matching packs. Try a different name, status or scope.</p>}
        {count > 0 && <div className={styles.packHeader} aria-hidden="true">
          <span>Pack</span><span>Status</span><span>Checks</span><span>Scope or contents</span>
        </div>}
        {packs.map(p => (
          <div key={p.id} hidden={!shown.has(p.id)} className={styles.pack}>
            <Button variant="plain" size="xs" onClick={() => setSel(sel === p.id ? null : p.id)}
              aria-expanded={sel === p.id} className={styles.packRow}>
              <span className={styles.packName}>{p.name || p.id}</span>
              <span style={{ color: p.status === "active" ? "var(--grn4)" : p.status === "deprecated" ? "var(--t3)" : "var(--amb4)" }}>
                {p.status || "draft"}
              </span>
              <span style={{ color: p.ok ? "var(--t2)" : "var(--red4)" }}>{p.ok ? "valid" : "invalid"}</span>
              <span style={{ color: "var(--t2)" }}>
                {[scopeLabel(p.scope), layerLabel(p) ||
                  [countNoun(p.metrics ?? 0, "metric"), countNoun(p.roles ?? 0, "role"), countNoun(p.evals ?? 0, "eval")].join(" · ")]
                  .filter(Boolean).join(" · ")}
              </span>
              <Icon name={sel === p.id ? "chevd" : "chevr"} size={14} />
            </Button>
            {sel === p.id && (p.layer
              // IP-1 — a knowledge package is reference every connection reads: there is
              // nothing to bind or evaluate, so it says what it carries instead.
              ? <p className="aug-fs-sm text-zinc-400 mt-2">{p.description || "Reference knowledge every connection reads."}</p>
              : <PackDeploy packId={p.id} onStatus={status => setPacks(ps => ps.map(x => x.id === p.id ? { ...x, status } : x))} />)}
            {/* Arc FA, FA-6 — where the pack is installed and what upgrading it brings */}
            {sel === p.id && <PackInstalls packId={p.id} />}
          </div>
        ))}
      </div>
    </Card>
  );
}

/** IP-1 — the knowledge layer a package carries, as the roster badges it. */
function layerLabel(p: PackSummary): string {
  if (!p.layer) return "";
  return p.layer === "industry" && p.industry ? `industry · ${p.industry}` : p.layer;
}

/** An engine-scoped pack reads and steers only on connections of that engine, so the
 *  roster has to say so. A pack scoped to every connection says nothing extra — that is
 *  the default, and badging it would put a label on all of them. */
function scopeLabel(scope?: string[]): string {
  const stated = (scope ?? []).filter(s => s !== "*");
  if (stated.length === 0) return "";
  return stated.map(s => s.replace(/^engine:/, "")).join(", ");
}

function PackDeploy({ packId, onStatus }: { packId: string; onStatus: (status: string) => void }) {
  const [conns, setConns] = useState<{ id: string; name: string }[]>([]);
  const [conn, setConn] = useState("");
  const [schemas, setSchemas] = useState<string[]>([]);
  const [schema, setSchema] = useState("");
  const [proposals, setProposals] = useState<Record<string, BindingCandidateDTO> | null>(null);
  const [fullyGroundable, setFullyGroundable] = useState(false);
  const [verified, setVerified] = useState<boolean | null>(null);
  const [evalRes, setEvalRes] = useState<Awaited<ReturnType<typeof evaluatePack>> | null>(null);
  const [deltas, setDeltas] = useState<PackDeltaDTO[]>([]);
  const [activated, setActivated] = useState(false);
  const [busy, setBusy] = useState("");
  const [err, setErr] = useState("");

  useEffect(() => {
    getConnections().then(cs => {
      const list = cs.map(c => ({ id: c.id, name: c.name }));
      setConns(list);
      if (list[0]) setConn(list[0].id);
    }).catch(() => {});
    getPackDeltas(packId).then(setDeltas).catch(() => {});
  }, [packId]);

  useEffect(() => {
    if (!conn) return;
    getCatalogTree().then(tree => {
      const entry = tree.sections.flatMap(s => s.entries).find(e => e.conn_id === conn);
      const names = entry?.schemas.map(s => s.name) ?? [];
      setSchemas(names);
      setSchema(names[0] ?? "");
    }).catch(() => setSchemas([]));
  }, [conn]);

  const run = async (label: string, fn: () => Promise<void>) => {
    setBusy(label); setErr("");
    try { await fn(); } catch (e) { setErr(e instanceof Error ? e.message : "failed"); }
    setBusy("");
  };

  const propose = () => run("propose", async () => {
    setVerified(null); setEvalRes(null);
    const r = await proposePackBindings(packId, conn, schema || undefined, "");
    setProposals(r.proposals); setFullyGroundable(r.fully_groundable);
  });

  const deploy = () => run("deploy", async () => {
    const bindings: Record<string, unknown> = {};
    for (const [role, c] of Object.entries(proposals || {})) {
      bindings[role] = { table: c.table, column: c.column, value: c.value, confidence: c.confidence };
    }
    const r = await bindPack(packId, conn, bindings, schema || undefined);
    setVerified(r.verified);
  });

  const evaluate = () => run("evaluate", async () => {
    setEvalRes(await evaluatePack(packId, conn, schema || undefined));
  });

  const activate = () => run("activate", async () => {
    const r = await setPackStatus(packId, "active", conn, schema || undefined);
    setActivated(r.status === "active");
    onStatus(r.status);
  });

  const judgeDelta = async (id: number, status: "accepted" | "dismissed") => {
    await setPackDeltaStatus(id, status);
    setDeltas(ds => ds.filter(d => d.id !== id));
  };

  const inp = "aug-fs-xs bg-[var(--bg-2)] border border-[var(--b1)] rounded px-2 py-1 text-zinc-300";
  const btn = "aug-fs-xs px-2 py-1 rounded text-zinc-300 hover:bg-white/5 disabled:opacity-40";

  return (
    <div className="mt-2 pl-1 space-y-3">
      {/* Deploy controls */}
      <div className="flex flex-wrap items-center gap-2">
        <SelectField value={conn} onChange={e => setConn(e.target.value)} className={inp} aria-label="Connection">
          {conns.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
        </SelectField>
        <SelectField value={schema} onChange={e => setSchema(e.target.value)} className={inp} aria-label="Schema">
          {schemas.length === 0 && <option value="">(schema)</option>}
          {schemas.map(s => <option key={s} value={s}>{s}</option>)}
        </SelectField>
        <Button variant="ghost" size="xs" className={btn} disabled={!conn || busy !== ""} onClick={propose}>
          {busy === "propose" ? "Proposing…" : "1 · Propose bindings"}
        </Button>
        <Button variant="ghost" size="xs" className={btn} disabled={!proposals || busy !== ""} onClick={deploy}>
          {busy === "deploy" ? "Binding…" : "2 · Bind + verify"}
        </Button>
        <Button variant="ghost" size="xs" className={btn} disabled={verified !== true || busy !== ""} onClick={evaluate}
          title={verified !== true ? "Deploy first: run Bind + verify" : ""}>
          {busy === "evaluate" ? "Evaluating…" : "3 · Evaluate"}
        </Button>
        <Button variant="ghost" size="xs" className={btn} disabled={!evalRes?.can_activate || activated || busy !== ""} onClick={activate}
          title={evalRes?.can_activate ? "Make this package active" : "Evaluate first: activation is decided on a connection"}>
          {busy === "activate" ? "Activating…" : activated ? "Active ✓" : "4 · Activate"}
        </Button>
      </div>
      <p className="aug-fs-sm text-zinc-600">Propose bindings, verify them, then evaluate the pack before activation. Entity-only packs are evaluated against the connection directly.</p>
      {err && <p className="aug-fs-sm text-rose-400">{err}</p>}

      {/* Step 1 — groundability (a PROPOSAL, not a deployment) */}
      {proposals && (() => {
        const total = Object.keys(proposals).length;
        const groundable = Object.values(proposals).filter(c => c.bound).length;
        return (
          <div className="aug-fs-sm">
            <div className="text-zinc-500 mb-1">
              Proposed bindings — {fullyGroundable
                ? <span className="text-emerald-400">all {total} roles groundable</span>
                : <span className="text-amber-400">{groundable}/{total} roles groundable</span>}
              {verified !== null && (verified
                ? <span className="text-emerald-400"> · deployed ✓ verified</span>
                : <span className="text-rose-400"> · pinned but not verified</span>)}
            </div>
            <div className="aug-fs-chrome font-mono space-y-0.5">
              {Object.entries(proposals).map(([role, c]) => (
                <div key={role} className="flex justify-between gap-3">
                  <span className="text-zinc-300">{role}</span>
                  <span className={c.bound ? "text-zinc-400" : "text-rose-400"}>
                    {c.value || `${c.table ?? "?"}.${c.column ?? "?"}`} <span className="text-zinc-600">({Math.round(c.confidence * 100)}%)</span>
                  </span>
                </div>
              ))}
            </div>
          </div>
        );
      })()}

      {/* Step 3 — evals (pass/fail) shown SEPARATELY from activation readiness */}
      {evalRes && (
        <div className="aug-fs-sm space-y-1">
          <div className="text-zinc-500">
            {evalRes.measured === "claims" ? "Claims measured" : "Evals"} — {evalRes.pass_rate != null
              ? <span className={evalRes.pass_rate === 1 ? "text-emerald-400" : "text-amber-400"}>{Math.round(evalRes.pass_rate * 100)}% {evalRes.measured === "claims" ? "held" : "pass"}</span>
              : evalRes.measured === "claims" ? "none could be measured" : "not run"}
            {evalRes.measured === "claims" && evalRes.by_tier?.expected
              ? <span className="text-zinc-600"> · {evalRes.by_tier.expected} could not be measured here</span> : null}
          </div>
          {evalRes.results.map((r, i) => (
            <div key={i} className="aug-fs-chrome flex gap-2">
              <span className={r.passed ? "text-emerald-400" : "text-rose-400"}>{r.passed ? "✓" : "✗"}</span>
              <span className="text-zinc-400">{r.question}</span>
            </div>
          ))}
          <div className="text-zinc-500 pt-0.5">
            Activation — {evalRes.can_activate
              ? <span className="text-emerald-400">ready ✓</span>
              : <span className="text-amber-400">blocked</span>}
          </div>
          {evalRes.reasons.map((r, i) => <p key={i} className="text-amber-400/80 pl-3">· {r}</p>)}
        </div>
      )}

      {/* Flywheel changelog */}
      {deltas.length > 0 && (
        <div className="aug-fs-sm">
          <div className="text-zinc-500 mb-1">Pack changelog — {deltas.length} proposed learning(s)</div>
          {deltas.map(d => (
            <div key={d.id} className="aug-fs-chrome flex items-start justify-between gap-2 py-1 border-b border-white/5 last:border-0">
              <span className="text-zinc-400">
                <span className="text-zinc-500">[{d.kind}{d.target ? ` ${d.target}` : ""}]</span> {d.content}
              </span>
              <span className="shrink-0 flex gap-1">
                <Button variant="ghost" size="xs" className={btn} onClick={() => judgeDelta(d.id, "accepted")}>Accept</Button>
                <Button variant="ghost" size="xs" className={btn} onClick={() => judgeDelta(d.id, "dismissed")}>Dismiss</Button>
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
