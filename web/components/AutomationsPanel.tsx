"use client";
import { LocalChannel } from "./automations/LocalChannel";
import { ReliabilityCheck } from "./automations/ReliabilityCheck";
import { ScheduledAnswer, previousReceipt, DeliveryStatus } from "./automations/ScheduledAnswer";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { AutomationGraph } from "@/components/AutomationGraph";
import { Loading, ReadFailed } from "@/components/ui/states";
import {
  Automation,
  AutomationRun,
  AutoCondition,
  AutoEffect,
  importForeignFlow,
  type ImportFlowResult,
  proposeAutomation,
  StagedProposal,
  StandingGrant,
  getAutomationList,
  getAutomations,
  getConnections,
  deleteAutomation,
  setAutomationEnabled,
  pauseAutomation,
  runAutomation,
  getAutomationRuns,
  getAutomationVersions,
  type AutomationVersion,
  type AutomationVersions,
  getProposals,
  supersedeProposal,
  getGrants,
  revokeGrant,
} from "@/lib/api";
import { type DraftKeeps } from "@/components/automations/AutomationAuthor";
import { DropdownMenu } from "@radix-ui/themes";
import { EFFECT_KINDS } from "@/components/automations/AutomationRows";
import { cronWords } from "@/components/automations/ScheduleEditor";
import { ghostBtn, useIntegrationGrants } from "@/components/automations/AutomationRows";
import { ProposalCard } from "@/components/ProposalCard";
import { bindingRefs } from "@/lib/automationFlow";
import { formatTimestamp, sentenceCase } from "@/lib/format";
import { NOTHING_SENT, type AutomationState } from "@/lib/monitorActions";
import { approverName } from "@/lib/auth";
import styles from "./agentops/Ops.module.css";
import { SelectField } from "@/components/ui/select";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { TabStrip } from "@/components/ui/tab-strip";
import { EmptyState as SharedEmptyState } from "@/components/ui/empty-state";
import { Textarea } from "@/components/ui/textarea";
import { askConfirm } from "@/components/ui/confirm";

// ── Vocabulary (mirrors the backend Literals) ────────────────────────────────────

type View = "list" | "runs" | "inbox" | "canvas" | "local";

const OUTCOME_COLOR: Record<string, string> = {
  fired:     "var(--grn3)",
  not_fired: "var(--t3)",
  gated:     "var(--amb3)",
  error:     "var(--red3)",
  failed:    "var(--red3)",
};
/** The same outcomes as a badge: the hue names the state (INSTRUMENT.md §2). */
const OUTCOME_BADGE: Record<string, "green" | "secondary" | "amber" | "destructive"> = {
  fired: "green", not_fired: "secondary", gated: "amber", error: "destructive", failed: "destructive",
};

const STATUS_COLOR: Record<string, string> = {
  executed:          "var(--grn3)",
  failed:            "var(--red3)",
  dispatch_error:    "var(--red3)",
  criterion_failed:  "var(--chart-threshold-warn, #f59e0b)",
  approval_required: "var(--chart-threshold-warn, #f59e0b)",
  skipped:           "var(--t3)",
};

// Time helpers kept at module scope: `Date.now()` / argless `new Date()` are impure and the
// React-purity lint forbids them inside a component/hook body (they belong outside render).
function isFuture(iso: string | null | undefined): boolean {
  return !!iso && new Date(iso).getTime() > Date.now();
}
function muteUntilISO(hours = 24): string {
  return new Date(Date.now() + hours * 3600 * 1000).toISOString();
}

// ── Panel ─────────────────────────────────────────────────────────────────────

type Props = {
  connId?: string; workspaceId?: string;
  /** Words to start the sentence box with — a question from the coworker, to set on a schedule (2026-11-17). */
  sentence?: string;
  /** AO-4 — an automation to open on arrival (an "Open automation" that carries its id,
   *  from an agent's Doors or Map, Attention, Departures or the Hub). */
  focusId?: string | null;
  /** Opened beside a conversation, on one schedule (2026-11-18): no Automations · Runs · Inbox strip, nor the list's
   *  toolbar — the schedule, and the way back to the list, only. */
  beside?: boolean;
};

export function AutomationsPanel({ connId, focusId, sentence = "", beside = false }: Props) {
  const conn = connId || "";
  const [view, setView] = useState<View>("list");
  const [automations, setAutomations] = useState<Automation[]>([]);
  const [loading, setLoading] = useState(true);
  const [banner, setBanner] = useState<{ tone: "ok" | "err"; text: string } | null>(null);

  // runs view
  const [runsFor, setRunsFor] = useState<Automation | null>(null);
  const [runs, setRuns] = useState<AutomationRun[]>([]);
  /** TC-3 — the chosen automation's kept versions: null when there are none to read (404), "failed"
   *  when they could not be read (said, never shown as an empty history). */
  const [versions, setVersions] = useState<AutomationVersions | null | "failed">(null);

  // inbox view
  const [proposals, setProposals] = useState<StagedProposal[]>([]);
  const [grants, setGrants] = useState<StandingGrant[]>([]);

  // DS-1R — canvas-first creation ("while creating the automation itself, the workflow
  // screen should be the starting point… a blank canvas with only the trigger node
  // placed by default" — the user, 2026-09-02). `creating` holds the seed a new canvas
  // starts from: a DS-15 proposal's chain, or nothing for the blank canvas.
  const [creating, setCreating] =
    useState<{ seed?: { conditions: AutoCondition[]; effects: AutoEffect[] };
               /** SP-11 — the staged draft this canvas is finishing; saving resolves it. */
               proposalId?: string;
               /** The draft's clock and run-as agent, which the canvas does not draw but the
                *  saved chain must keep. */
               keeps?: DraftKeeps } | null>(null);
  const [createName, setCreateName] = useState("");
  const [outcome, setOutcome] = useState(sentence);
  const [proposing, setProposing] = useState(false);
  /** The automation whose CANVAS fills the panel. The flow used to render as a 420px
   *  strip inside its list row — a workflow in a drawer. The flow gets the whole room
   *  instead: a canvas competing with a list for height is a canvas at 55%% zoom forever. */
  const [canvasFor, setCanvasFor] = useState<Automation | null>(null);
  /** DS-3 — the run the canvas is watching. Set BEFORE the request, cleared when it
   *  resolves; the canvas reads its spans in between. */
  const [liveRun, setLiveRun] = useState<string | null>(null);

  const runLive = async (a: Automation) => {
    const id = (globalThis.crypto?.randomUUID?.() ?? `run-${Date.now()}`);
    setLiveRun(id);
    try {
      const run = await runAutomation(a.id, id);
      // Outcomes that emit no span at all — gated, not due — would otherwise leave the
      // canvas waiting for a step that is never going to start.
      //
      // DS-8 — `paused` is neither "ran" nor "did not run": the chain ran, did real work,
      // and stopped in the middle for a person. Flashing it red as "Did not run" would tell
      // the author their automation is broken at the exact moment it behaved correctly.
      flash(run.outcome === "error" || run.outcome === "failed" ? "err" : "ok",
            run.outcome === "fired" ? "Ran"
              // the chain ran and what it was meant to deliver did not arrive: said, never "Ran"
              : run.outcome === "failed" ? `Run failed — ${run.reason}`
              : run.outcome === "paused" ? `Waiting on approval — ${run.reason}`
              : `Did not run — ${run.reason || run.outcome}`);
    } catch (e) {
      flash("err", String((e as Error)?.message || e));
    } finally {
      setLiveRun(null);
      await load();
    }
  };

  const flash = useCallback((tone: "ok" | "err", text: string) => {
    setBanner({ tone, text });
    setTimeout(() => setBanner(b => (b?.text === text ? null : b)), 4000);
  }, []);

  /** W2 follow-up — automations that exist, but not on THIS connection.
   *
   *  The empty state used to say "No automations yet · Create first automation" — the
   *  message for *nothing exists* — while three sat on another connection. This panel is
   *  connection-scoped (`getAutomations(conn)`) and the scope is chosen on a different
   *  screen, so "yet" was the one word a reader could not check. Found by a user losing
   *  time to it. Since audit R11 (2026-12-10) asked on every load, not only when the list is empty: a list of 2 of 20
   *  read as all there were. `otherWorkspaces` counts those on connections of other workspaces, which this one
   *  cannot list (the server says how many). */
  const [elsewhere, setElsewhere] = useState<{ count: number; where: string[]; otherWorkspaces: number } | null>(null);

  // AO-3 — a list whose read REJECTED is said with a Retry; it used to become `[]` and
  // render "No automations yet" over automations that exist.
  const [loadError, setLoadError] = useState<string | null>(null);
  // AO-4 — arrive ON the automation that was clicked, not on the list it is somewhere in.
  // Once per focus id: a later list reload must not yank the reader back onto it.
  const openedFocus = useRef<string | null>(null);
  useEffect(() => {
    if (!focusId) { openedFocus.current = null; return; }   // let go, so the same one asked for again opens again
    if (openedFocus.current === focusId) return;
    const hit = automations.find(a => a.id === focusId);
    if (!hit) return;
    openedFocus.current = focusId;
    setCreating(null); setCanvasFor(hit); setView("canvas");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusId, automations]);
  const load = useCallback(async () => {
    setLoading(true);
    try {
      setAutomations(await getAutomations(conn || undefined));
      setLoadError(null);
    } catch (e) {
      setAutomations([]);
      setLoadError(String((e as Error)?.message || e));
    } finally {
      setLoading(false);
    }
  }, [conn]);

  useEffect(() => {
    if (loading || !conn) { setElsewhere(null); return; }
    let live = true;
    void (async () => {
      try {
        const [all, conns] = await Promise.all([getAutomationList(), getConnections()]);
        if (!live) return;
        const others = all.automations.filter(a => a.conn_id !== conn);
        const name = new Map(conns.map(c => [c.id, c.name]));
        setElsewhere({
          count: others.length,
          // Named, deduped, in the words the connection picker uses — an id like
          // `8233e4fd` tells a reader nothing about where to go next.
          where: [...new Set(others.map(a => name.get(a.conn_id) ?? a.conn_id))],
          otherWorkspaces: all.elsewhere,
        });
      } catch { /* the empty state degrades to its plain form; it must never fail a panel */ }
    })();
    return () => { live = false; };
  }, [loading, conn]);

  useEffect(() => { load(); }, [load]);

  /** Show the spinner only when there is nothing on screen yet.
   *
   *  `load()` is also the REFRESH after a canvas save, and gating the list on bare
   *  `loading` unmounted every card while it ran — which destroyed each card's own
   *  "is the flow open" state, so saving a design from the canvas closed the canvas you
   *  had just saved from. Replacing content a reader is already looking at with the word
   *  "Loading…" is the wrong trade even when nothing depends on the state. */
  const showSpinner = loading && automations.length === 0;

  const loadInbox = useCallback(async () => {
    if (!conn) return;
    try {
      const [p, g] = await Promise.all([getProposals(conn), getGrants(conn)]);
      setProposals(p); setGrants(g);
    } catch { /* inbox off → empty */ }
  }, [conn]);

  useEffect(() => { if (view === "inbox") loadInbox(); }, [view, loadInbox]);

  const historyRequest = useRef(0);
  const [historyStatus, setHistoryStatus] = useState("");
  useEffect(() => {
    historyRequest.current++;
    setRunsFor(null); setRuns([]); setVersions(null); setHistoryStatus("");
  }, [conn]);
  const openRuns = useCallback(async (a: Automation) => {
    const request = ++historyRequest.current;
    setRunsFor(a); setView("runs"); setVersions(null); setRuns([]); setHistoryStatus("Loading runs…");
    try {
      const rows = await getAutomationRuns(a.id);
      if (request !== historyRequest.current) return;
      setRuns(rows); setHistoryStatus("");
    } catch {
      if (request === historyRequest.current) setHistoryStatus("Could not load history. Select the schedule to retry.");
      return;
    }
    const revisions = await getAutomationVersions(a.id).catch(() => "failed" as const);
    if (request === historyRequest.current) setVersions(revisions);
  }, []);

  /** DS-15 — ask the agent for a chain, then draw the draft on a fresh canvas.
   *
   * A REFUSAL is rendered as a message, not an error: "nothing on this deployment can do
   * that" is a considered answer, and the reason (which bot is missing, which kind is
   * unavailable) is the useful half. Only a proposal opens the canvas — where a person
   * sees the chain as it will run, edits it in place, and presses the same Create.
   */
  const onPropose = async () => {
    if (!outcome.trim() || !conn) return;
    setProposing(true);
    try {
      const p = await proposeAutomation(outcome.trim(), conn);
      if (p.verdict !== "proposed" || !p.draft) {
        flash("err", p.reason || "nothing here can do that yet");
        return;
      }
      setCanvasFor(null);
      setCreateName(p.draft.name || "Proposed automation");
      setCreating({ seed: { conditions: p.draft.conditions, effects: p.draft.effects },
                    keeps: { timezone: p.draft.timezone || undefined } });
      setView("canvas");
      // The receipt in one line: the dry run walked the chain without dispatching.
      const steps = (p.draft.effects || []).length;
      flash("ok", `Proposed ${steps} step${steps === 1 ? "" : "s"} — dry-run checked, nothing saved yet.`
        + (p.notes ? ` Note: ${p.notes}` : ""));
      setOutcome("");
    } catch (e) {
      flash("err", (e as Error).message);
    } finally {
      setProposing(false);
    }
  };

  /** DS-16 — the migration funnel: a Langflow/Flowise export, translated. The report
   *  is shown BEFORE the canvas — the refusals and their alternatives are half the
   *  receipt, and a reader deciding whether the translation is faithful needs them in
   *  front of the chain, not behind a toast. */
  const [importReport, setImportReport] = useState<ImportFlowResult | null>(null);
  const importFileRef = useRef<HTMLInputElement>(null);

  const onImportFile = async (file: File) => {
    let doc: unknown;
    try { doc = JSON.parse(await file.text()); }
    catch { flash("err", `${file.name} is not JSON — export the flow from the editor`); return; }
    try { setImportReport(await importForeignFlow(doc)); }
    catch (e) { flash("err", (e as Error).message); }
  };

  const openImportedDraft = () => {
    const r = importReport;
    if (!r?.draft) return;
    setImportReport(null);
    setCanvasFor(null);
    setCreateName(r.name || "Imported flow");
    setCreating({ seed: { conditions: r.draft.conditions, effects: r.draft.effects } });
    setView("canvas");
    const holes = r.to_fill?.length ? ` — still to fill: ${r.to_fill.join(", ")}` : "";
    flash("ok", `Imported from ${r.source} — nothing saved yet${holes}.`);
  };

  const onToggle = async (a: Automation) => {
    try { await setAutomationEnabled(a.id, !a.enabled); await load(); }
    catch { flash("err", "Could not toggle"); }
  };
  const onPause = async (a: Automation) => {
    // Mute for 24h, or clear an existing mute.
    const until = isFuture(a.paused_until) ? null : muteUntilISO();
    try { await pauseAutomation(a.id, until); await load(); }
    catch { flash("err", "Could not pause"); }
  };
  const onRun = async (a: Automation) => {
    const request = historyRequest.current;
    try {
      const run = await runAutomation(a.id);
      flash(run.outcome === "error" || run.outcome === "failed" ? "err" : "ok",
        `${a.name}: ${run.outcome}${run.reason ? ` — ${run.reason}` : ""}`);
      if (request === historyRequest.current && run.effects.some(e => e.kind === "metric_value")) {
        void openRuns(a);
      }
      await load();
    } catch { flash("err", "Run failed"); }
  };
  const onDelete = async (a: Automation) => {
    if (!(await askConfirm({ title: `Delete automation “${a.name}”?`, body: "It stops running. Its run history stays in the record.",
      confirm: "Delete", destructive: true }))) return;
    try { await deleteAutomation(a.id); await load(); }
    catch { flash("err", "Could not delete"); }
  };

  const stats = useMemo(() => {
    const enabled = automations.filter(a => a.enabled).length;
    const paused = automations.filter(a => a.enabled && isFuture(a.paused_until)).length;
    return { total: automations.length, enabled, paused };
  }, [automations]);

  const pendingCount = proposals.filter(p => p.status === "pending").length;

  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%", background: "var(--bg-0)", color: "var(--t1)" }}>
      {/* Header: the views as a tab strip, the list's toolbar at its end — not beside a conversation. */}
      {!beside && <TabStrip className={styles.innerTabs} label="Automation views" value={view} onChange={setView} style={{ padding: "12px 20px 0", flexShrink: 0 }}
        tabs={[{ id: "list", label: "Automations" }, { id: "runs", label: "Runs" }, { id: "inbox", label: "Inbox", badge: pendingCount }, { id: "local", label: "Test channel" }]}
        trailing={<>
        {view === "list" && (
          <>
            <input ref={importFileRef} type="file" accept=".json,application/json"
              style={{ display: "none" }}
              onChange={e => {
                const f = e.target.files?.[0];
                e.target.value = "";
                if (f) void onImportFile(f);
              }} />
            <Button variant="ghost" className="h-auto aug-fs-sm"
              title="Translate a Langflow or Flowise flow export into a governed chain"
              onClick={() => importFileRef.current?.click()}
              style={{ padding: "5px 12px" }}>
              Import flow…
            </Button>
            <Button variant="ghost" className="h-auto aug-fs-sm"
              onClick={() => { setCanvasFor(null); setCreateName("Untitled automation");
                               setCreating({}); setView("canvas"); }}
              style={{ padding: "5px 12px" }}>
              + New automation
            </Button>
          </>
        )}
        </>} />}

      {banner && (
        <div className="aug-fs-sm" style={{
          margin: "10px 20px 0", padding: "8px 12px", borderRadius: "var(--r3)",
          background: banner.tone === "ok" ? "var(--grn1)" : "var(--red1)",
          color: banner.tone === "ok" ? "var(--grn5)" : "var(--red5)",
        }}>{banner.text}</div>
      )}

      {/* Body */}
      <div className={view === "canvas" ? undefined : styles.automationList} style={{ flex: 1, overflowY: "auto", padding: 20, position: "relative" }}>
        {/* DS-16 — the translation report, shown BEFORE the canvas: the refusals and
            their alternatives are half the receipt. */}
        {importReport && (
          <div data-testid="import-report" style={{ position: "absolute", inset: 0,
            zIndex: 10, background: "var(--bg-0)", padding: "10px 16px",
            display: "flex", flexDirection: "column", gap: 10 }}>
            <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
              <span className="aug-fs-ui" style={{ fontWeight: 600 }}>
                {importReport.verdict === "imported"
                  ? `Translated “${importReport.name}” from ${importReport.source}`
                  : importReport.verdict === "nothing_mapped"
                    ? "Nothing in this flow mapped onto a governed step"
                    : "Could not read this file"}
              </span>
              <span style={{ flex: 1 }} />
              <Button variant="ghost" size="sm" className="aug-fs-sm"
                onClick={() => setImportReport(null)}>Cancel</Button>
              {importReport.verdict === "imported" && (
                <Button variant="default" size="sm" className="aug-fs-sm"
                  onClick={openImportedDraft}>
                  Open on canvas — nothing saved yet
                </Button>
              )}
            </div>
            {importReport.reason && (
              <div className="aug-fs-sm" style={{ color: "var(--t3)" }}>{importReport.reason}</div>
            )}
            {!!importReport.to_fill?.length && (
              <div className="aug-fs-sm" style={{ color: "var(--amb4)" }}>
                Still to fill on the canvas: {importReport.to_fill.join(" · ")}
              </div>
            )}
            {importReport.suggested_agent && (
              <div className="aug-fs-sm" style={{ padding: "8px 10px",
                background: "var(--bg-2)", borderRadius: "var(--r2)",
                color: "var(--t2)" }}>
                The flow&rsquo;s agent proposes a NEW agent record (nothing created):{" "}
                <b>{importReport.suggested_agent.name}</b> —{" "}
                <span style={{ color: "var(--t3)" }}>
                  {importReport.suggested_agent.instructions.slice(0, 160)}
                  {importReport.suggested_agent.instructions.length > 160 ? "…" : ""}
                </span>{" "}
                Create it from Agent Ops → Roster, then bind the step to it.
              </div>
            )}
            <div style={{ flex: 1, overflowY: "auto", display: "flex",
              flexDirection: "column", gap: 4 }}>
              {importReport.report.map(row => (
                <div key={row.node_id} className="aug-fs-chrome" style={{ display: "flex",
                  gap: 8, padding: "6px 9px", background: "var(--bg-2)",
                  borderRadius: "var(--r2)", alignItems: "baseline" }}>
                  <span style={{ flexShrink: 0, fontWeight: 600, color:
                    row.disposition === "mapped" ? "var(--grn4)"
                    : row.disposition === "refused" ? "var(--red4)"
                    : "var(--t3)" }}>
                    {row.disposition}
                  </span>
                  <span style={{ flexShrink: 0, fontFamily: "var(--font-mono)",
                    color: "var(--t2)" }}>{row.component}</span>
                  <span className="aug-fs-sm" style={{ color: "var(--t3)" }}>{row.detail}</span>
                </div>
              ))}
            </div>
          </div>
        )}
        {view === "local" ? <LocalChannel key={connId} /> : showSpinner && <Loading what="automations" />}

        {/* A SENTENCE IS THE WAY IN (the user, 2026-11-16: "this should be the de-facto way of scheduling literally
            anything"). Say what should happen and when; the designer drafts the whole chain from what this
            deployment has (DS-15, `automations/propose.py`) and it opens on the canvas with a dry-run receipt —
            nothing is saved until the person presses Create there. Designing by hand stays: "+ Design it yourself". */}
        {view === "list" && !showSpinner && (
          <div data-testid="say-it" className={styles.draft}>
            <label htmlFor="say-it" className={styles.heading}>What should happen, and when?</label>
            <div style={{ display: "flex", gap: 8, alignItems: "flex-start" }}>
              <Textarea id="say-it" rows={2} value={outcome} style={{ flex: "1 1 auto", resize: "vertical" }}
                placeholder="Every Monday at 9 am, email me last week’s orders"
                onChange={e => setOutcome(e.target.value)}
                onKeyDown={e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); void onPropose(); } }} />
              <Button variant="default" className="h-auto aug-fs-sm" disabled={!outcome.trim() || proposing || !conn}
                onClick={() => void onPropose()} style={{ padding: "7px 14px", flexShrink: 0 }}>
                {proposing ? "Drafting…" : "Draft it"}
              </Button>
            </div>
            <span className="aug-fs-sm" style={{ color: "var(--t2)" }}>
              Review the draft before saving.
            </span>
          </div>
        )}
        {view === "list" && !showSpinner && loadError && (
          <ReadFailed what="the automations" error={loadError} onRetry={() => { void load(); }} />
        )}
        {view === "list" && !showSpinner && !loadError && (
          automations.length === 0
            ? <EmptyState onAdd={() => { setCanvasFor(null); setCreateName("Untitled automation");
                                         setCreating({}); setView("canvas"); }}
                elsewhere={elsewhere} />
            : <>
                <div className={styles.tools}>
                  <h2 className={styles.heading}>Saved automations</h2>
                  <span>{stats.total} {stats.total === 1 ? "automation" : "automations"} · {stats.enabled} enabled · {stats.total - stats.enabled} disabled
                  {stats.paused > 0 && ` · ${stats.paused} temporarily muted`}</span>
                </div>
                <div>
                  {automations.map(a => (
                    <AutomationCard key={a.id} a={a}
                      onToggle={() => onToggle(a)} onPause={() => onPause(a)} onRun={() => onRun(a)}
                      onEdit={() => { setCreating(null); setCanvasFor(a); setView("canvas"); }} onDelete={() => onDelete(a)}
                      onRuns={() => openRuns(a)}
                      onCanvas={() => { setCanvasFor(a); setView("canvas"); }} />
                  ))}
                </div>
                {elsewhere && (elsewhere.count > 0 || elsewhere.otherWorkspaces > 0) && (
                  <div data-testid="automations-elsewhere" className="aug-fs-sm" style={{ color: "var(--t3)", marginTop: 10 }}>
                    {elsewhereSaid(automations.length, elsewhere)}
                  </div>
                )}
              </>
        )}

        {view === "runs" && !showSpinner && (
          <RunsView historyStatus={historyStatus} automations={automations} runsFor={runsFor} runs={runs} versions={versions} onPick={openRuns} />
        )}

        {view === "inbox" && !showSpinner && (
          <InboxView
            conn={conn} proposals={proposals} grants={grants}
            onReload={loadInbox} flash={flash}
            onOpenInEditor={p => {
              // SP-9's editor door — the draft on the real canvas, seeded the same way
              // a DS-15 proposal is. For a bundle, the chain half is what the canvas
              // can draw; the agent half stays on the card.
              const chain = (p.kind === "agent_bundle"
                ? (p.params.automation as Record<string, unknown> | undefined)
                : p.params) ?? {};
              setCanvasFor(null);
              setCreateName(String(chain.name || "Proposed automation"));
              setCreating({ seed: {
                conditions: (chain.conditions ?? []) as AutoCondition[],
                effects: (chain.effects ?? []) as AutoEffect[],
              },
              // SP-11 — only a plain automation draft: saving the canvas creates the
              // CHAIN alone, and superseding a bundle would silently drop its agent
              // half, so a bundle's proposal stays pending for the card to resolve.
              proposalId: p.kind === "automation_draft" ? p.id : undefined,
              // Its clock, and — for a plain draft, whose agent already exists — the agent
              // it runs as. Both were dropped here: the saved chain read its cron in UTC and
              // ran as nobody in particular.
              keeps: {
                timezone: String(chain.timezone ?? "") || undefined,
                agent_id: p.kind === "automation_draft"
                  ? String(chain.agent_id ?? "") || undefined : undefined,
              } });
              setView("canvas");
            }} />
        )}

        {view === "canvas" && (canvasFor || creating) && (
          // The canvas gets the ROOM — full-bleed, one header strip (the graph's own),
          // no rail. `canvasFor` is re-read from the loaded list after a save so the
          // header chip and the next open reflect what is now stored; `creating` is the
          // canvas-first birth of a record that does not exist yet.
          <div style={{ position: "absolute", inset: 0, display: "flex",
            flexDirection: "column", background: "var(--bg-0)", padding: "10px 16px" }}>
            {canvasFor ? (
              <AutomationGraph
                automationId={canvasFor.id}
                automation={automations.find(x => x.id === canvasFor.id) ?? canvasFor}
                header={{
                  name: canvasFor.name, enabled: canvasFor.enabled,
                  onBack: () => setView("list"),
                  // DS-3 — the canvas's own Run now NAMES the run before starting it.
                  // The request does not return until the chain is over, so a run the
                  // client cannot name is a run it can only be told about.
                  onHistory: () => void openRuns(canvasFor),
                  muted: isFuture(canvasFor.paused_until),
                  onRunNow: canvasFor.enabled && !isFuture(canvasFor.paused_until) ? () => void runLive(canvasFor) : undefined, running: !!liveRun,
                }}
                onSaved={load}
                liveRunId={liveRun}
              />
            ) : (
              <AutomationGraph
                create={{ connId: conn, seed: creating?.seed, keeps: creating?.keeps }}
                header={{
                  name: createName, onName: setCreateName,
                  onBack: () => { setCreating(null); setView("list"); },
                }}
                onCreated={async (a) => {
                  // SP-11 — finishing a staged draft in the form RESOLVES the
                  // proposal: the saved chain is the ask's one record, and a pending
                  // draft beside it would read as separate work still waiting.
                  const pid = creating?.proposalId;
                  if (pid) {
                    try {
                      await supersedeProposal(pid, approverName("editor"),
                        `finished in the editor as ${a.id}`);
                      void loadInbox();
                    } catch { /* the save stands; the draft expires on its own */ }
                  }
                  setCreating(null); setCanvasFor(a);
                  await load(); flash("ok", `Created "${a.name}"`);
                }}
              />
            )}
          </div>
        )}
      </div>
    </div>
  );
}

// ── List card ─────────────────────────────────────────────────────────────────

export function AutomationCard({ a, onToggle, onPause, onRun, onEdit, onDelete, onRuns, onCanvas }: {
  a: Automation;
  onToggle: () => void; onPause: () => void; onRun: () => void;
  onEdit: () => void; onDelete: () => void; onRuns: () => void;
  /** Open this automation's canvas as the panel's full view. */
  onCanvas: () => void;
}) {
  const [rehearsal, rehearse] = useState(0);
  const muted = isFuture(a.paused_until);
  // 2026-12-08 — a Post to Slack step naming a bot that does not exist: the chain looks live and its post fails.
  const broken = (a.problems ?? []).length > 0;
  // Audit R6 — a monitor it waits on is off, so it cannot fire: paused, and the card says which monitor.
  const st = a as AutomationState;
  const pausedBy = a.enabled ? st.paused_by ?? "" : "";
  // VA-4b — collapsed by default. The one-line summary is the right density for a list;
  // the graph is what you open when you want to see what feeds what. Mounted only when
  // open, so a page of automations does not fetch a graph per row.
  return (
    <div className={styles.automation}>
      <div className={styles.automationRow}>
        <Switch checked={a.enabled} onChange={onToggle} title={a.enabled ? "Disable" : "Enable"} aria-label={a.enabled ? "Disable" : "Enable"} />
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ display: "flex", alignItems: "center", gap: "4px 8px", flexWrap: "wrap" }}>
            <span className="aug-fs-chrome" style={{ fontWeight: 600 }}>{a.name}</span>
            {!a.enabled && <Badge variant="secondary">Disabled</Badge>}
            {a.enabled && muted && <Badge variant="amber">Muted</Badge>}
            {broken && <Badge variant="destructive">broken</Badge>}
            {pausedBy && <Badge variant="amber">paused</Badge>}
            {a.last_status && <span className="aug-fs-xs" title="How its last run ended"
              style={{ color: st.last_said ? "var(--t3)" : OUTCOME_COLOR[a.last_status] || "var(--t3)" }}>
              ● {st.last_said || a.last_status.replace("_", " ")}</span>}
            {st.last_check && <span className="aug-fs-xs" style={{ color: "var(--t3)" }} title={st.last_check.reason}>
              {`checked ${relTime(st.last_check.checked_at)}`}</span>}
          </div>
          <div className="aug-fs-sm" style={{ color: "var(--t3)", marginTop: 2 }}>
            {a.conditions.map(c => describeCondition(c, a.timezone)).join(a.condition_logic === "all" ? " AND " : " OR ")}
            {" → "}
            {a.effects.map(describeEffect).join(", ")}
            {muted && a.paused_until && <div>Muted until {formatTimestamp(a.paused_until)}</div>}
          </div>
          {pausedBy && (
            <div data-testid="automation-paused-by" className="aug-fs-sm" style={{ marginTop: 4, color: "var(--amb4)" }}>
              {sentenceCase(pausedBy)}
            </div>
          )}
          {(a.problems ?? []).map(p => (
            <div key={`${p.step}:${p.bot_id}`} data-testid="automation-problem" className="aug-fs-sm"
              style={{ display: "flex", alignItems: "center", gap: 8, marginTop: 4, color: "var(--red3)" }}>
              <span style={{ minWidth: 0 }}>{p.why}</span>
              <Button variant="outline" size="xs" onClick={onEdit}>Choose a bot</Button>
            </div>
          ))}
        </div>
        <div className={styles.automationActions}>
          <Button variant="ghost" onClick={onCanvas} className="font-normal"
                  style={ghostBtn}>Design</Button>
          <Button variant="ghost" onClick={onRuns} className="font-normal" style={ghostBtn}>History</Button>
          <DropdownMenu.Root>
            <DropdownMenu.Trigger>
              <Button size="xs" variant="ghost" aria-label={`Actions for ${a.name}`}>More ▾</Button>
            </DropdownMenu.Trigger>
            <DropdownMenu.Content align="end" size="2">
              <DropdownMenu.Item onSelect={onEdit}>Edit</DropdownMenu.Item>
              <DropdownMenu.Item onSelect={onRun} disabled={!a.enabled || muted}>Run now</DropdownMenu.Item>
              <DropdownMenu.Item onSelect={()=>rehearse(n=>n+1)}>Check reliability</DropdownMenu.Item>
              <DropdownMenu.Item onSelect={onPause}>{muted ? "Unmute" : "Mute"}</DropdownMenu.Item>
              <DropdownMenu.Separator />
              <DropdownMenu.Item onSelect={onDelete} color="red">Delete</DropdownMenu.Item>
            </DropdownMenu.Content>
          </DropdownMenu.Root>
        </div>
      </div>

      {rehearsal>0 && <ReliabilityCheck key={[a.id,rehearsal,a.max_retries,a.retry_backoff_seconds].join(":")} id={a.id} close={()=>rehearse(0)} />}
    </div>
  );
}

// ── Runs view (the reason a tick did NOTHING) ─────────────────────────────────

/** One row of the runs rail: a real run, or a run of consecutive quiet ticks. */
export type RunRow =
  | { kind: "run"; run: AutomationRun }
  | { kind: "quiet"; count: number; newest: string; oldest: string; reason: string };

/** Collapse ADJACENT scheduler ticks that did nothing, so the run that DID something is
 *  visible without scrolling.
 *
 * Measured on this deployment 2026-09-03: **99 of the last 100 runs were `not_fired`** —
 * pure scheduler ticks reading "schedule(0 9 * * *): next due …", carrying no effects and
 * no error. One fired run was buried under ninety-nine identical cards.
 *
 * **Adjacent only, and the front row keeps the count** — the stacking rule this project
 * already applies on every canvas, brought to a list.
 *
 * **This must not HIDE anything, or it becomes the catalogue that lies.** So a tick is only
 * collapsible when it did nothing at all: `not_fired`, no effects, no error. A `not_fired`
 * run that somehow carried an effect stays a full card, because "the schedule was not due"
 * and "something happened and was not recorded as firing" are different sentences and only
 * one of them is boring. The group states the exact count, the span it covers, and the
 * shared reason when every tick in it gives the same one.
 */
export function collapseQuietTicks(runs: AutomationRun[]): RunRow[] {
  const out: RunRow[] = [];
  for (const run of runs) {
    const quiet = run.outcome === "not_fired"
      && (run.effects?.length ?? 0) === 0
      && !run.error;
    const last = out[out.length - 1];
    if (!quiet) {
      out.push({ kind: "run", run });
      continue;
    }
    if (last && last.kind === "quiet") {
      last.count += 1;
      // `runs` arrives newest-first, so each further tick extends the OLDER end.
      last.oldest = run.started_at;
      // A shared reason is only shared while every tick agrees; the moment one differs the
      // group stops claiming one rather than quietly showing the first.
      if (last.reason && last.reason !== run.reason) last.reason = "";
    } else {
      out.push({ kind: "quiet", count: 1, newest: run.started_at,
                 oldest: run.started_at, reason: run.reason ?? "" });
    }
  }
  return out;
}


/** TC-3 — one kept version in words: who saved it, when, and how it came to be kept when that
 *  was not a save. Nobody is named for a version no save recorded. */
export function versionLine(v: AutomationVersion): string {
  const who = v.saved_by ? `saved by ${v.saved_by.replace(/^user:/, "")}` : "who saved it was not recorded";
  const how = v.source && v.source !== "saved" ? ` · ${v.source}` : "";
  return `${who} · ${relTime(v.saved_at)}${how}`;
}

/** TC-3 — what a run card says about its version: nothing from a server before versions (the key
 *  is absent), "no version kept" when the run kept none, else the number. */
export function runVersionLabel(run: AutomationRun): string {
  if (run.version === undefined) return "";
  return run.version === null ? "no version kept" : `v${run.version}`;
}

/** TC-3 — the definitions this automation has had, newest first. Nothing when none could be found. */
export function VersionsList({ versions }: { versions: AutomationVersions | null | "failed" }) {
  if (versions === null) return null;
  if (versions === "failed") {
    return <div className="aug-fs-sm" style={{ color: "var(--t3)", marginBottom: 14 }}>Its versions could not be read.</div>;
  }
  return (
    <div style={{ marginBottom: 14 }}>
      <div className="aug-fs-sm" style={{ color: "var(--t2)", fontWeight: 600, marginBottom: 4 }}>
        Versions{versions.current_version != null ? ` · runs as v${versions.current_version}` : ""}
      </div>
      {!versions.current_kept && versions.why_not && (
        <div className="aug-fs-xs" style={{ color: "var(--t3)", marginBottom: 4 }}>{versions.why_not}</div>
      )}
      {versions.versions.length === 0
        ? <div className="aug-fs-xs" style={{ color: "var(--t3)" }}>None kept yet.</div>
        : versions.versions.map(v => (
          <div key={v.version_id} className="aug-fs-chrome" style={{ display: "flex", gap: 6, color: "var(--t3)", alignItems: "baseline" }}>
            <span className="aug-fs-xs" style={{ color: "var(--t2)", fontWeight: 600 }}>v{v.version}</span>
            <span>{versionLine(v)}</span>
          </div>
        ))}
    </div>
  );
}

function RunsView({ automations, runsFor, runs, versions, onPick, historyStatus }: {
  historyStatus: string;
  automations: Automation[]; runsFor: Automation | null; runs: AutomationRun[];
  versions: AutomationVersions | null | "failed";
  onPick: (a: Automation) => void;
}) {
  const names = new Map<string, number>();
  for (const a of automations) names.set(a.name, (names.get(a.name) ?? 0) + 1);
  return (
    <div>
      <div className={styles.tools}>
        <h2 className={styles.heading}>Run history</h2>
        <SelectField aria-label="Automation history" value={runsFor?.id ?? ""} onChange={event => {
          const automation = automations.find(item => item.id === event.target.value);
          if (automation) onPick(automation);
        }}>
          <option value="" disabled>Choose an automation</option>
          {automations.map(a => <option key={a.id} value={a.id}>
            {names.get(a.name) === 1 ? a.name : `${a.name} · ${a.enabled ? "enabled" : "disabled"} · ${a.id}`}
          </option>)}
        </SelectField>
        {runsFor && <Button variant="outline" size="xs" onClick={() => onPick(runsFor)}>Refresh</Button>}
      </div>
      {!runsFor && <div className="aug-fs-chrome" style={{ color: "var(--t2)" }}>Choose an automation to see its run history and scheduled checks.</div>}
      {runsFor && <VersionsList versions={versions} />}
      {historyStatus && <div role="status">{historyStatus}</div>}
      {runsFor && !historyStatus && runs.length === 0 && <div className="aug-fs-chrome" style={{ color: "var(--t3)" }}>No runs yet — hit “Run now”. A check that found nothing to do is not a run.</div>}
      <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
        {collapseQuietTicks(runs).map(row => row.kind === "quiet" ? (
          // A run of ticks that did nothing, as ONE row. The count and the span are exact:
          // this collapses, it does not hide. No surface and no edge: the quiet row is the ground (2026-11-20).
          <div key={`quiet:${row.newest}`} style={{
            display: "flex", alignItems: "center", gap: 8, padding: "6px 14px",
            borderRadius: 6, color: "var(--t3)",
          }}>
            <span className="aug-fs-xs" style={{ fontWeight: 700, padding: "2px 7px",
              borderRadius: 4, background: "var(--bg-2)",
              color: "var(--t3)" }}>
              Not fired ×{row.count}
            </span>
            <span className="aug-fs-chrome">
              {row.reason || "the schedule was not due"}
            </span>
            <div style={{ flex: 1 }} />
            <span className="aug-fs-xs">
              {row.count > 1 ? `${relTime(row.oldest)} → ${relTime(row.newest)}` : relTime(row.newest)}
            </span>
          </div>
        ) : (() => { const r = row.run; return (
          <div key={r.id} style={{ background: "var(--bg-2)", borderRadius: 6, padding: "10px 14px" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
              {/* Audit R6 — a run that fired and sent nothing says so as its outcome */}
              {r.outcome === "fired" && (r.reason ?? "").startsWith(NOTHING_SENT)
                ? <Badge variant="secondary">Nothing to post</Badge>
                : <Badge variant={OUTCOME_BADGE[r.outcome] ?? "secondary"}>{sentenceCase(r.outcome.replace("_", " "))}</Badge>}
              <div className="aug-fs-chrome" style={{ color: "var(--t2)" }}>
                {r.outcome === "fired" && r.effects.some(e => e.kind === "metric_value") &&
                  (r.trigger_via === "tick" || r.trigger_via === "hand")
                  ? <details><summary style={{cursor: "pointer"}}>
                      {r.trigger_via === "tick" ? "Scheduled run" : "Manual run"}
                    </summary>{r.reason}</details>
                  : r.reason}
              </div>
              <div style={{ flex: 1 }} />
              <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>
                {relTime(r.started_at)} · {r.duration_ms}ms{runVersionLabel(r) ? ` · ${runVersionLabel(r)}` : ""}
              </span>
            </div>
            <DeliveryStatus run={r} />
            {r.effects.length > 0 && (
              <div style={{ marginTop: 6, display: "flex", flexDirection: "column", gap: 3, paddingLeft: 4 }}>
                {r.effects.map((e, i) => (
                  e.kind === "metric_value" ? <ScheduledAnswer key={i} step={e} run={r}
                    previousId={previousReceipt(runs, r, e)} /> :
                  <div key={i} className="aug-fs-sm" style={{ color: "var(--t3)" }}>
                    <span style={{ color: STATUS_COLOR[e.status] || "var(--t3)", fontWeight: 600 }}>{e.status}</span>
                    {" · "}{e.kind}{e.target ? ` (${e.target})` : ""}{e.attempts > 1 ? ` ×${e.attempts}` : ""}
                    {e.message ? <span style={{ color: "var(--t3)" }}> — {e.message}</span> : null}
                  </div>
                ))}
              </div>
            )}
            {r.error && <div className="aug-fs-sm" style={{ marginTop: 4, color: "var(--red3)" }}>{r.error}</div>}
          </div>
        ); })())}
      </div>
    </div>
  );
}

// ── Inbox view (proposal queue + grants) ──────────────────────────────────────

function InboxView({ conn, proposals, grants, onReload, flash, onOpenInEditor }: {
  conn: string; proposals: StagedProposal[]; grants: StandingGrant[];
  onReload: () => void; flash: (t: "ok" | "err", s: string) => void;
  onOpenInEditor: (p: StagedProposal) => void;
}) {
  // DS-11's completion — the accounts, so an integration proposal can say WHOSE consent
  // it spends in the words a person picked it by ("slack · Pramanyx HQ"), not as the id the
  // step happens to store. A grant that is gone falls back to the id: unlovely, and still
  // the honest answer to "which account was this?".
  const accounts = useIntegrationGrants();
  const accountLabel = (id: string) => {
    const g = accounts.find(a => a.id === id);
    return g ? `${g.provider}${g.account ? ` · ${g.account}` : ""}` : id;
  };
  const pending = proposals.filter(p => p.status === "pending");
  const resolved = proposals.filter(p => p.status !== "pending");

  const revoke = async (g: StandingGrant) => {
    if (!await askConfirm({ title: "Revoke standing grant?", body: `Remove approval for ${g.action_id} where ${g.target_arg} is ${g.target_value}.`,
      confirm: "Revoke grant", destructive: true })) return;
    try { await revokeGrant(g.id); flash("ok", "Grant revoked"); onReload(); }
    catch (e) { flash("err", (e as Error).message); }
  };

  if (!conn) return <div className="aug-fs-chrome" style={{ color: "var(--t3)" }}>Select a connection to see its proposal queue.</div>;

  return (
    <div>
      <h2 className={styles.heading}>Pending proposals · {pending.length}</h2>
      {grants.length === 0 && <p className="aug-fs-sm" style={{ color: "var(--t2)", marginTop: 8 }}>No standing grants</p>}

      {pending.length === 0 && grants.length === 0 && (
        <div className="aug-fs-chrome" style={{ color: "var(--t3)", paddingTop: 12 }}>
          No staged proposals. When the agent proposes a declared action, it lands here for you to accept or reject.
          <div className="aug-fs-xs" style={{ marginTop: 6 }}>(Requires the <code>automations.proposals</code> flag.)</div>
        </div>
      )}

      <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
        {/* SP-9 — the ONE approval card per kind; what either click creates, never raw
            params. The same component renders in Attention, the Actions rail and chat. */}
        {pending.map(p => (
          <ProposalCard key={p.id} proposal={p} actor={approverName("operator")}
            accountLabel={accountLabel}
            onOpenInEditor={onOpenInEditor}
            onResolved={(t, m) => { flash(t, m); onReload(); }} />
        ))}
      </div>

      {grants.length > 0 && (
        <>
          <h2 className={styles.heading} style={{ margin: "24px 0 8px" }}>Standing grants · {grants.length}</h2>
          {grants.map(g => (
            <div key={g.id} style={{ display: "flex", alignItems: "center", gap: 10, background: "var(--bg-2)", borderRadius: 6, padding: "8px 12px", marginBottom: 6 }}>
              <span className="aug-fs-chrome"><b>{g.action_id}</b> → {g.target_arg}=<code>{g.target_value}</code></span>
              <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>used {g.use_count}× · by {g.created_by || g.owner_kind}</span>
              <div style={{ flex: 1 }} />
              <Button variant="ghost" className="font-normal" onClick={() => revoke(g)} style={{ ...ghostBtn, color: "var(--red3)" }}>Revoke</Button>
            </div>
          ))}
        </>
      )}

      {resolved.length > 0 && (
        <>
          <h2 className={styles.heading} style={{ margin: "24px 0 8px" }}>Recently resolved</h2>
          {resolved.slice(0, 8).map(p => (
            <div key={p.id} className="aug-fs-chrome" style={{ color: "var(--t3)", padding: "4px 0" }}>
              <span style={{ color: STATUS_COLOR[p.status] || "var(--t3)", fontWeight: 600 }}>{p.status}</span>
              {" · "}{p.action_id} · {p.resolved_by || "—"}{p.status_message ? ` — ${p.status_message}` : ""}
            </div>
          ))}
        </>
      )}
    </div>
  );
}

// ── helpers ───────────────────────────────────────────────────────────────────

function describeCondition(c: AutoCondition, timezone = ""): string {
  if (c.kind === "schedule") {
    // A cron as written; a recurrence (once, every N from a start) in words — its two lines are not a summary.
    const cron = String(c.config.cron ?? "");
    return cronWords(cron, timezone);
  }
  if (c.kind === "metric") return `metric(${c.config.monitor_id ?? ""})`;
  return `${c.kind}(${c.config.table ?? ""})`;
}
function describeEffect(e: AutoEffect): string {
  // `channel` joins the list: a slack_post step described with no target read as a bare
  // "slack_post" on the card, which is the one thing a reader scanning the list wants.
  const t = e.config.action_id || e.config.subscription_id || e.config.trigger_id
    || e.config.question || e.config.channel || "";
  // B1 made these fields BINDABLE, and `String({$from: …})` is "[object Object]" —
  // found by driving a step whose channel is bound. DS-6's join hit the identical
  // hole one form over ("slack_post([object Object])", found the same way), so both
  // shapes now go through the one helper that reads references — a third binding
  // form would land in `bindingRefs`, not here.
  const refs = bindingRefs(t);
  const target = refs.length ? refs.join(" or ") : String(t);
  // W2 — a step that runs per item says so here too, or the list claims one send where
  // N happen.
  const fan = e.for_each ? " · per item" : "";
  const label = EFFECT_KINDS.find(item => item.value === e.kind)?.label ?? e.kind.replaceAll("_", " ");
  return `${label}${target ? ` · ${target.slice(0, 24)}${target.length > 24 ? "…" : ""}` : ""}${fan}`;
}

function relTime(iso: string): string {
  try {
    const diff = Date.now() - new Date(iso).getTime();
    const m = Math.floor(diff / 60000);
    if (m < 2) return "just now";
    if (m < 60) return `${m}m ago`;
    const h = Math.floor(m / 60);
    if (h < 24) return `${h}h ago`;
    return `${Math.floor(h / 24)}d ago`;
  } catch { return iso; }
}

/** What the scoped list leaves out, said (audit R11): "Showing the 2 on this connection. 10 more on other connections of
 *  this workspace (theLook, Sheets) — choose one to see them. 8 more in other workspaces." */
export function elsewhereSaid(shown: number, e: { count: number; where: string[]; otherWorkspaces: number }): string {
  const parts = [`Showing the ${shown} on this connection.`];
  if (e.count > 0) {
    parts.push(`${e.count} more on other connections of this workspace (${e.where.join(", ")}) — choose one to see them.`);
  }
  if (e.otherWorkspaces > 0) {
    parts.push(`${e.otherWorkspaces} more in other workspaces — switch workspace to see ${e.otherWorkspaces === 1 ? "it" : "them"}.`);
  }
  return parts.join(" ");
}

function EmptyState({ onAdd, elsewhere }: {
  onAdd: () => void;
  /** Automations on OTHER connections, when this one has none. `null` while unknown or
   *  when there genuinely are none anywhere — the two read differently on purpose. */
  elsewhere?: { count: number; where: string[]; otherWorkspaces: number } | null;
}) {
  const hidden = elsewhere && (elsewhere.count > 0 || elsewhere.otherWorkspaces > 0);
  return (
    <SharedEmptyState icon="flow"
      title={hidden ? "No automations on this connection" : "No automations yet"}
      action={
        <Button variant="ghost" className="" onClick={onAdd}>
          {hidden ? "Create one here" : "Create first automation"}
        </Button>
      }>
      {hidden ? (
        /* The scope, named, and where the rest of them are. "Yet" would be a lie a
           reader has no way to check from this screen. */
        <>
          {elsewhere.count > 0 && <>
            {elsewhere.count} automation{elsewhere.count === 1 ? "" : "s"} exist on{" "}
            {elsewhere.where.join(", ")}. This list shows only the connection you have
            selected — switch to it to see them.{" "}
          </>}
          {elsewhere.otherWorkspaces > 0 && `${elsewhere.otherWorkspaces} more in other workspaces — switch workspace to see ${elsewhere.otherWorkspaces === 1 ? "it" : "them"}.`}
        </>
      ) : (
        <>
          Start with a schedule, a metric threshold or a data change.
        </>
      )}
    </SharedEmptyState>
  );
}
