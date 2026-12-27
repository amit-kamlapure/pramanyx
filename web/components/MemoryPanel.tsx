"use client";
/* ── Memory — what the closed loop has learned ─────────────────────────────────────────────────────────────────────
   Laid out to CLARITY (`pramanyx-v2/CLARITY.md`) as a page that reads like a document, not a board: one line of what it
   holds, the trusted queries waiting on a person (in the one Needs you list too), then one sheet of headed sections in short lines —
   the readings it remembers, the queries it trusts, and side by side what reviewers said and the training corpus their
   verdicts become.

   "Yours" (2026-12-09) is what the person reading told the platform — the answers they corrected or said were right,
   what they asked to be remembered, the meanings they picked — each with Withdraw. A withdrawal supersedes: the row is
   kept with when and why, and is read by nothing. Revoke on a shared reading supersedes too, and asks first.

   Drawn only from what the loop stores. Left out: "Add lesson" (no route writes a reading; they come from settled
   clarify questions, probes and verdicts), a
   reading's "because", an export of memory itself (the export here is the training corpus, and it writes), and any
   "effect on behaviour" figure (nothing measures one). Each source loads on its own and says when it could not be
   read. Org-wide; reads /learning/*. */
import { connectionLabel, keyToWords } from "@/lib/names";
import React, { useCallback, useEffect, useMemo, useState } from "react";
import { compactNumber, countNoun, formatCount, formatTimestamp, pct } from "@/lib/format";
import { PreferenceSummary } from "./PreferenceSummary";
import { expirePreference, savePreference, searchPreferences } from "@/lib/record";
import { dayWords } from "@/lib/home";
import {
  askForgetEverything, createTrustedQuery, deleteTrustedQuery, editTrustedQuery, forgetEverything, getConnections,
  getLearningSummary, getMyFeedback, listRememberedReadings,
  listTrustedQueries, revokeRememberedReading, transitionTrustedQuery, withdrawMyMemory, withdrawMyVerdict,
  type Connection, type ForgetEverythingAsk, type LearningSummary, type MyFeedback, type RememberedReading,
  type TrustedQueryRow,
} from "@/lib/api";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { signedInEmail } from "@/lib/auth";
import {
  CARD, Chip, Columns, Dot, Empty, HBars, MUTED, NUM, NeedsRow, ONE_LINE, Page, ROW, RULE, ToActOn,
} from "@/components/clarity/kit";
import { Button } from "@/components/ui/button";
import { Loading, ReadFailed } from "@/components/ui/states";
import { SelectField } from "@/components/ui/select";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { openInApp, showWhenDrawn, useFromAddress } from "@/lib/addressOnce";
import { LearnedPanel } from "@/components/semantic/LearnedPanel";

/** The acting identity for governance writes — the signed-in email, else the
 *  same word the actions inbox uses. The server owns identity; this is provenance. */
const actorName = () => signedInEmail() || "human";

const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** Who settled a reading, as a reader says it. */
const SETTLED_BY: Record<string, string> = { probe: "a probe", user: "a person", verdict: "a reviewer" };
const settledBy = (src: string) => SETTLED_BY[src] ?? keyToWords(src);

/** A verdict's word. */
const VERDICT_WORD: Record<string, string> = { accept: "accepted", correct: "corrected", reject: "rejected" };

/** Readings shown before "Show all" — a long list stays scannable, and the cut is never silent. */
const READINGS_SHOWN = 30;

/** A section of the page: a heading, what it counts, its one tool at the right, then its lines. */
function Section({ title, meta, right, children, testId, style }: {
  title: string; meta?: React.ReactNode; right?: React.ReactNode; children: React.ReactNode; testId?: string;
  style?: React.CSSProperties;
}) {
  return (
    <section aria-label={title} data-testid={testId} style={{ minWidth: 0, ...style }}>
      <div style={{ display: "flex", alignItems: "baseline", gap: 10, flexWrap: "wrap", marginBottom: 6 }}>
        <h2 className="aug-fs-h2" style={{ margin: 0, color: "var(--t1)", fontWeight: 600 }}>{title}</h2>
        {meta != null && meta !== "" && <span className="aug-fs-sm" style={{ ...MUTED, ...NUM }}>{meta}</span>}
        {right && <span style={{ ...ROW, marginLeft: "auto" }}>{right}</span>}
      </div>
      {children}
    </section>
  );
}

/** One line of a section: what it is, one muted line, and its figure and buttons at the right. */
function Line({ first, children, figure, figureTitle, actions, below }: {
  first: boolean; children: React.ReactNode; figure?: React.ReactNode; figureTitle?: string; actions?: React.ReactNode;
  below?: React.ReactNode;
}) {
  return (
    <div style={{ padding: "8px 0", ...(first ? {} : RULE) }}>
      <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr) auto", gap: 12, alignItems: "center" }}>
        <div style={{ minWidth: 0 }}>{children}</div>
        {(figure != null || actions) && (
          <div style={{ ...ROW, flexWrap: "nowrap" }}>
            {figure != null && <span className="aug-fs-chrome" title={figureTitle} style={{ color: "var(--t2)", ...NUM }}>{figure}</span>}
            {actions}
          </div>
        )}
      </div>
      {below}
    </div>
  );
}

/** What a confirm asks: its title, what will happen in a sentence, the word on its button, and what it does. */
type Ask = { title: string; body: React.ReactNode; action: string; run: () => Promise<void> };

/** The page's one confirm — in the app, never the browser's own: it says what happens and what is kept, and the action
 *  is taken only on its button. A failure is said in the dialog and the dialog stays. */
function ConfirmAsk({ ask, onClose }: { ask: Ask | null; onClose: () => void }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const go = async () => {
    if (!ask) return;
    setBusy(true); setErr("");
    try { await ask.run(); onClose(); }
    catch (e) { setErr(errText(e)); }
    finally { setBusy(false); }
  };
  return (
    <Dialog open={ask !== null} onOpenChange={o => { if (!o && !busy) { setErr(""); onClose(); } }}>
      <DialogContent maxWidth="440px" data-testid="memory-confirm" closeDisabled={busy}>
        <DialogHeader>
          <DialogTitle>{ask?.title}</DialogTitle>
          <DialogDescription>{ask?.body}</DialogDescription>
        </DialogHeader>
        {err && <p role="alert" className="aug-fs-xs" style={{ color: "var(--red4)", margin: 0 }}>{err}</p>}
        <div style={{ ...ROW, justifyContent: "flex-end" }}>
          <Button size="sm" variant="outline" disabled={busy} onClick={() => { setErr(""); onClose(); }}>Cancel</Button>
          <Button size="sm" variant="destructive" disabled={busy} data-testid="memory-confirm-go" onClick={() => { void go(); }}>
            {busy ? "Working…" : ask?.action}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

const SUBHEAD: React.CSSProperties = { margin: "12px 0 0", color: "var(--t2)", fontWeight: 600 };

/** Yours — what the person reading told the platform, and taking each back. Reads `/me/feedback`. */
import { CorrectionReview } from "./CorrectionReview";
import { useExperience } from "@/lib/profiles";

export function YoursSection({ conns, onChanged, inSettings }: { conns: Connection[]; onChanged: () => void; inSettings?: boolean }) {
  const access = useExperience();
  const [mine, setMine] = useState<MyFeedback | null>(null);
  const [err, setErr] = useState("");
  const [ask, setAsk] = useState<Ask | null>(null);
  const [draft, setDraft] = useState("");
  const [replaces, replace] = useState("");
  const [query, search] = useState("");
  const [index, matches] = useState<string>();
  const [pending, setPending] = useState(false);
  const [problem, setProblem] = useState("");
  const [review, setReview] = useState(false);
  const [showGone, setShowGone] = useState(false);
  const [said, setSaid] = useState("");
  const fetchMine = useCallback(() => getMyFeedback()
    .then(m => { setMine(m); setErr(""); })
    .catch(e => setErr(errText(e))), []);
  useEffect(() => { void fetchMine(); }, [fetchMine]);
  const load = () => { setMine(null); setErr(""); void fetchMine(); };
  const after = (what: string) => { matches(undefined); replace(""); setDraft(""); setSaid(what); void fetchMine(); onChanged(); };

  async function update(check: boolean) {
    setPending(true); setProblem(""); matches(undefined);
    try {
      if (check) {
        const result = await searchPreferences(query);
        matches(result.matches.map(m => m.text).join(" · ") || "No active matches.");
      } else {
        await savePreference(draft, replaces);
        after(replaces ? "Correction saved. Show history below to inspect earlier versions." : "Preference saved.");
      }
    } catch (e) { setProblem(errText(e)); }
    finally { setPending(false); }
  }

  const live = <T extends { withdrawn_at: string }>(rows: T[] | undefined) => (rows ?? []).filter(r => !r.withdrawn_at);
  const corrections = live(mine?.corrections);
  const accepted = live(mine?.accepted);
  const memories = live(mine?.memories);
  const readings = live(mine?.readings);
  const gone = mine ? [
    ...mine.corrections.filter(r => r.withdrawn_at).map(r => ({ key: `v${r.id}`, what: "correction", text: r.note || r.headline, at: r.withdrawn_at, why: r.withdrawn_why })),
    ...mine.accepted.filter(r => r.withdrawn_at).map(r => ({ key: `v${r.id}`, what: "answer you said was right", text: r.headline, at: r.withdrawn_at, why: r.withdrawn_why })),
    ...[...mine.memories, ...mine.readings].filter(r => r.withdrawn_at).map(r => ({ key: `r${r.id}`, what: r.kind === "memory" ? "memory" : "meaning", text: r.text, at: r.withdrawn_at, why: r.withdrawn_why })),
  ].sort((a, b) => (a.at < b.at ? 1 : -1)) : [];
  const total = corrections.length + accepted.length + memories.length + readings.length;
  const meta = mine ? [
    countNoun(corrections.length, "correction"),
    `${formatCount(accepted.length)} said right`,
    countNoun(memories.length, "memory", "memories"),
    ...(readings.length ? [countNoun(readings.length, "meaning")] : []),
  ].join(" · ") : "";
  const where = (id: string) => connectionLabel(id, conns) || "every connection";

  const withdrawVerdict = (id: number, kind: "correction" | "right", text: string) => setAsk({
    title: kind === "correction" ? "Withdraw this correction?" : "Withdraw this 👍?",
    body: <>
      “{text}” {kind === "correction"
        ? "will no longer be given to later answers on its connection, and the answer it judged may be recalled again."
        : "— its query will no longer be an example later questions are shown, and it leaves the question → SQL pairs at the next export."}
      {" "}It is kept in your history with today’s date. What it did to the Record’s claims stays as it is.
    </>,
    action: "Withdraw",
    run: async () => { await withdrawMyVerdict(id); after("Withdrawn — kept in your history, and given to no later answer."); },
  });
  // Audit R10b — while the organisation keeps memories in Hindsight, a withdrawn one is erased there: it keeps no history.
  const inService = mine?.memories_kept_by === "hindsight";
  const withdrawMemory = (id: string, text: string, ofService = false) => setAsk({
    title: "Withdraw this?",
    body: ofService
      ? <>“{text}” will be erased from Hindsight, which keeps your memory for your organisation. It keeps no withdrawn memory as history.</>
      : <>“{text}” will no longer be read into your questions. It is kept in your history with today’s date.</>,
    action: "Withdraw",
    run: async () => {
      await withdrawMyMemory(id);
      after(ofService ? "Erased from Hindsight, and read into no question." : "Withdrawn — kept in your history, and read into no question.");
    },
  });
  const forgetAll = async () => {
    setErr("");
    let asked: ForgetEverythingAsk;
    try { asked = await askForgetEverything(); } catch (e) { setErr(errText(e)); return; }
    const w = asked.will_forget;
    setAsk({
      title: "Forget everything about you?",
      body: <>
        This ERASES {countNoun(w.memories, "memory", "memories")} and {countNoun(w.meanings + w.other, "meaning")} of
        yours — the withdrawn ones too — and cannot be undone. Not touched: {asked.not_touched}.
      </>,
      action: "Forget everything",
      run: async () => { await forgetEverything(asked.confirm); after("Forgotten — nothing of yours is remembered."); },
    });
  };

  const withdrawBtn = (testId: string, onClick: () => void) => (
    <Button variant="ghost" size="xs" data-testid={testId} onClick={onClick}
      title="Withdraw: it is kept in your history and read by nothing">Withdraw</Button>
  );

  return (
    <article aria-label="Yours" style={inSettings ? undefined : { ...CARD, padding: "16px 20px" }}>
      <Section title={inSettings ? "Personal preferences and feedback" : "Yours"} testId="memory-yours" meta={meta}
        right={mine && (mine.memories.length + mine.readings.length) > 0 ? (
          <Button variant="ghost" size="xs" data-testid="memory-forget-all" onClick={() => { void forgetAll(); }}
            title="Erase every memory and meaning of yours — asks first, cannot be undone">
            Forget everything about me
          </Button>
        ) : undefined}>
        <p className="aug-fs-sm" style={{ ...MUTED, margin: "0 0 4px" }}>
          What you told Pramanyx{mine?.person ? <> as <span style={{ color: "var(--t2)" }}>{mine.person}</span></> : null}: the
          answers you corrected or said were right, and what you asked to be remembered. Each changes later answers
          until you withdraw it; a withdrawn one is kept in your history and read by nothing.
        </p>
        {mine && !inService && <>
          <div style={{ ...ROW, flexWrap: "wrap" }}>
            <Input aria-label="Personal preference" placeholder="I prefer figures in EUR" maxLength={500}
              style={{ flex: 1 }} value={draft} onChange={e => setDraft(e.target.value)} />
            <Button size="xs" disabled={pending || !draft.trim()} onClick={() => update(false)}>
              {replaces ? "Save correction" : "Remember"}
            </Button>
            {replaces && <Button size="xs" variant="ghost" onClick={() => { replace(""); setDraft(""); }}>Cancel</Button>}
          </div>
          <div style={{ ...ROW, flexWrap: "wrap" }}>
            <Input aria-label="Search active memories" placeholder="Search active memories" maxLength={500}
              style={{ flex: 1 }} value={query} onChange={e => { search(e.target.value); matches(undefined); }} />
            <Button size="xs" variant="outline" disabled={pending || !query.trim()} onClick={() => update(true)}>
              Rebuild index and search
            </Button>
          </div>
          <div><Button size="xs" variant="outline" onClick={() => setReview(!review)}>
            {review ? "Close summary" : "Review preference summary"}
          </Button></div>
          {review && <PreferenceSummary key={mine.memories.map(m => m.id).join("/")} changed={after} />}
          {index && <div role="status" className="aug-fs-sm">Top active matches · {index}</div>}
          {problem && <div role="alert">{problem}</div>}
        </>}
        {said && <p className="aug-fs-xs" role="status" style={{ color: "var(--grn4)", margin: "0 0 4px" }}>{said}</p>}
        {mine === null && !err ? <Loading what="what you told Pramanyx" />
          : err ? <ReadFailed what="what you told Pramanyx" error={err} onRetry={load} />
          : total === 0 && gone.length === 0 ? (
            <Empty>Nothing yet — a 👎 with what was wrong, a 👍, or “remember this” in the coworker lands here.</Empty>
          ) : (
            <>
              {corrections.length > 0 && <h3 className="aug-fs-sm" style={SUBHEAD}>Corrections</h3>}
              {corrections.map((c, i) => (
                <Line key={c.id} first={i === 0}
                  actions={withdrawBtn(`yours-withdraw-v${c.id}`, () => withdrawVerdict(c.id, "correction", c.note || c.headline))}>
                  <div className="aug-fs-chrome" data-testid={`yours-correction-${c.id}`} style={{ ...ONE_LINE, color: "var(--t1)" }}
                    title={c.note || undefined}>{c.note || (c.corrected_sql ? "a corrected query" : "said wrong, with no note")}</div>
                  <div className="aug-fs-sm" style={{ ...MUTED, ...ONE_LINE }} title={`${c.headline} · ${formatTimestamp(c.at)}`}>
                    on “{c.headline || "an answer"}” · {where(c.connection_id)} · {dayWords(c.at)}
                    {c.note || c.corrected_sql ? " · applied to later answers to that question" : " · a bare 👎 changes no later answer"}
                  </div>
                  {c.corrected_sql && c.connection_id && access.canWrite && (access.allows("agentic-ops") || access.allows("evals")) &&
                    <CorrectionReview key={access.scope + c.id} correction={c} />}
                </Line>
              ))}
              {accepted.length > 0 && <h3 className="aug-fs-sm" style={SUBHEAD}>Answers you said were right</h3>}
              {accepted.map((c, i) => (
                <Line key={c.id} first={i === 0}
                  actions={withdrawBtn(`yours-withdraw-v${c.id}`, () => withdrawVerdict(c.id, "right", c.headline))}>
                  <div className="aug-fs-chrome" style={{ ...ONE_LINE, color: "var(--t1)" }} title={c.headline}>{c.headline || "an answer"}</div>
                  <div className="aug-fs-sm" style={{ ...MUTED, ...ONE_LINE }} title={formatTimestamp(c.at)}>
                    {where(c.connection_id)} · {dayWords(c.at)} · its query is an example later similar questions are shown
                  </div>
                </Line>
              ))}
              {memories.length > 0 && <h3 className="aug-fs-sm" style={SUBHEAD}>What you asked to be remembered</h3>}
              {memories.length > 0 && inService && (
                <div className="aug-fs-sm" data-testid="yours-memories-kept-by" style={MUTED}>
                  Kept by Hindsight, your organisation&apos;s choice — read into your questions as the preferences it keeps for you.
                </div>
              )}
              {memories.map((m, i) => (
                <Line key={m.id} first={i === 0}
                  actions={<>
                    {!inService && <>
                      <Button variant="ghost" size="xs" onClick={() => { replace(m.id); setDraft(m.text); }}>Correct</Button>
                      <Button variant="ghost" size="xs" onClick={() => setAsk({
                        title: "Expire this memory?", body: <>“{m.text}” will remain in history and leave active recall.</>,
                        action: "Expire", run: async () => { await expirePreference(m.id); after("Expired. Kept in history."); },
                      })}>Expire</Button>
                    </>}
                    {withdrawBtn(`yours-withdraw-r${m.id}`, () => withdrawMemory(m.id, m.text, inService))}
                  </>}>
                  <div className="aug-fs-chrome" style={{ ...ONE_LINE, color: "var(--t1)" }} title={m.text}>{m.text}</div>
                  <div className="aug-fs-sm" style={{ ...MUTED, ...ONE_LINE }} title={formatTimestamp(m.at)}>
                    {dayWords(m.at)} · {inService ? "kept by Hindsight" : m.read_in ? "read into each of your questions"
                      : `kept, not read — only your newest ${formatCount(mine?.read_into_each_question ?? 0)} are`}
                  </div>
                </Line>
              ))}
              {readings.length > 0 && <h3 className="aug-fs-sm" style={SUBHEAD}>Meanings you picked</h3>}
              {readings.map((m, i) => (
                <Line key={m.id} first={i === 0}
                  actions={withdrawBtn(`yours-withdraw-r${m.id}`, () => withdrawMemory(m.id, `${m.subject} → ${m.text}`))}>
                  <div className="aug-fs-chrome" style={{ ...ONE_LINE, color: "var(--t1)" }} title={`${m.subject} → ${m.text}`}>
                    <span style={{ color: "var(--t2)" }}>{m.subject}</span><span style={MUTED}> → </span>{m.text}
                  </div>
                  <div className="aug-fs-sm" style={{ ...MUTED, ...ONE_LINE }} title={formatTimestamp(m.at)}>
                    {where(m.connection_id)} · {dayWords(m.at)} · used for your questions alone
                  </div>
                </Line>
              ))}
              {gone.length > 0 && (
                <div className="aug-fs-xs" style={{ ...ROW, ...MUTED, ...RULE, paddingTop: 8, marginTop: 8 }}>
                  <span>{formatCount(gone.length)} withdrawn — kept, and read by nothing</span>
                  <Button variant="ghost" size="xs" data-testid="yours-show-withdrawn" onClick={() => setShowGone(g => !g)}>
                    {showGone ? "Hide" : "Show"}
                  </Button>
                </div>
              )}
              {showGone && gone.map(g => (
                <div key={g.key} className="aug-fs-sm" data-testid="yours-withdrawn-row" style={{ ...MUTED, padding: "4px 0" }}
                  title={g.why || undefined}>
                  <span style={{ textDecoration: "line-through" }}>{g.text}</span> — {g.what}, withdrawn {dayWords(g.at)}{g.why && <> · {g.why}</>}
                </div>
              ))}
            </>
          )}
      </Section>
      <ConfirmAsk ask={ask} onClose={() => setAsk(null)} />
    </article>
  );
}

const SQL_BOX: React.CSSProperties = {
  margin: "6px 0 0", whiteSpace: "pre-wrap", fontFamily: "var(--font-mono)", color: "var(--t2)", background: "var(--bg-1)",
  borderRadius: "var(--r2)", padding: 8, overflowWrap: "anywhere",
};

export function MemoryPanel({ connId, queriesOnly }: {
  queriesOnly?: boolean;
  /** The connection the page stands on: its one learned list leads the page (A3b). */
  connId?: string;
} = {}) {
  // Connections by name: a reading and a trusted query read `theLook`, never `8233e4fd` (lib/names.ts).
  const [conns, setConns] = useState<Connection[]>([]);
  useEffect(() => { getConnections().then(setConns).catch(() => {}); }, []);

  // Each source on its own: a failed one says so in its place and hides nothing else.
  const [summary, setSummary] = useState<LearningSummary | null>(null);
  const [summaryState, setSummaryState] = useState<"loading" | "ready" | "failed">("loading");
  const [readings, setReadings] = useState<RememberedReading[] | null>(null);
  const [readingsErr, setReadingsErr] = useState("");
  const [trusted, setTrusted] = useState<TrustedQueryRow[] | null>(null);
  // `?trusted=<id>` brings that trusted query into view (Discover links to each, 2026-11-23) — on arrival, and when a link
  // names one while this page is open (`lib/addressOnce.ts`)
  useFromAddress(["trusted"], ({ trusted: id }) => showWhenDrawn(`[data-testid="tq-${CSS.escape(id)}"]`, 40));
  const [trustedErr, setTrustedErr] = useState("");

  // Each read sets only what it answers, so the first reads can run straight from the effect; a Retry says it is
  // reading again before it reads.
  const fetchSummary = useCallback(() => getLearningSummary()
    .then(s => { setSummary(s); setSummaryState(s ? "ready" : "failed"); })
    .catch(() => setSummaryState("failed")), []);
  const fetchReadings = useCallback(() => listRememberedReadings()
    .then(rs => { setReadings(rs); setReadingsErr(""); })
    .catch(e => setReadingsErr(errText(e))), []);
  const fetchTrusted = useCallback(() => listTrustedQueries()
    .then(rs => { setTrusted(rs); setTrustedErr(""); })
    .catch(e => setTrustedErr(errText(e))), []);

  useEffect(() => { void fetchSummary(); void fetchReadings(); void fetchTrusted(); },
    [fetchSummary, fetchReadings, fetchTrusted]);

  const loadSummary = () => { setSummaryState("loading"); void fetchSummary(); };
  const loadReadings = () => { setReadings(null); setReadingsErr(""); void fetchReadings(); };
  const loadTrusted = () => { setTrusted(null); setTrustedErr(""); void fetchTrusted(); };

  // After a governance write: the queries, and what they feed — without blanking what is on screen.
  const afterTrustedWrite = useCallback(() => {
    void fetchTrusted();
    getLearningSummary().then(s => { if (s) setSummary(s); }).catch(() => {});
  }, [fetchTrusted]);

  // ── the readings ──
  const [showAll, setShowAll] = useState(false);
  const [revoking, setRevoking] = useState<string | null>(null);
  const [revokeErr, setRevokeErr] = useState<{ id: string; text: string } | null>(null);
  const [ask, setAsk] = useState<Ask | null>(null);
  const revoke = async (id: string) => {
    setRevoking(id);
    setRevokeErr(null);
    try {
      await revokeRememberedReading(id);
      setReadings(rs => (rs ?? []).filter(r => r.id !== id));
    } catch (e) { setRevokeErr({ id, text: errText(e) }); throw e; }   // the row stays; the dialog says why
    finally { setRevoking(null); }
  };
  /** Revoke asks first (2026-12-09): the reading is one the whole connection shares. It is superseded, not deleted. */
  const askRevoke = (r: RememberedReading) => setAsk({
    title: "Revoke this reading?",
    body: <>
      “{r.subject} → {r.resolved_reading}” will stop being given to answers on {connectionLabel(r.connection_id, conns) || "its connection"},
      for everyone, and the next matching question is asked again. It is kept in the history with today’s date — not deleted.
    </>,
    action: "Revoke",
    run: () => revoke(r.id),
  });

  // ── trusted-query governance (the write half) ──
  const [busy, setBusy] = useState<string | null>(null);
  const [actErr, setActErr] = useState<{ id: string; text: string } | null>(null);
  const [actNote, setActNote] = useState("");
  const [openSql, setOpenSql] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [showSeed, setShowSeed] = useState(false);
  const act = async (id: string, fn: () => Promise<unknown>, done: string) => {
    setBusy(id); setActErr(null); setActNote("");
    try { await fn(); setActNote(done); afterTrustedWrite(); }
    catch (e) { setActErr({ id, text: errText(e) }); }
    finally { setBusy(null); }
  };
  // the page's one confirm, in the app (the browser's own `confirm()` was answered Cancel by a pane that draws no
  // dialogs, and is never the platform's look)
  const remove = (q: TrustedQueryRow) => setAsk({
    title: "Remove this trusted query?",
    body: <>“{q.question}” stops being a trusted query on {connectionLabel(q.connection_id, conns) || "its connection"}. The
      removal is audited.</>,
    action: "Remove",
    run: async () => {
      await deleteTrustedQuery(q.id, actorName());
      setActNote("Removed — the removal is on the ledger.");
      afterTrustedWrite();
    },
  });

  const rows = trusted ?? [];
  // What needs a person: a proposal to approve, a draft to fix — proposals first.
  const waiting = rows.filter(q => q.status === "proposed" || q.status === "draft")
    .sort((a, b) => (a.status === "proposed" ? 0 : 1) - (b.status === "proposed" ? 0 : 1));
  const order: Record<string, number> = { approved: 0, deprecated: 1, rejected: 2 };
  const settled = rows.filter(q => q.status !== "proposed" && q.status !== "draft")
    .sort((a, b) => (order[a.status] ?? 3) - (order[b.status] ?? 3));
  const approved = settled.filter(q => q.status === "approved").length;

  const sqlBelow = (q: TrustedQueryRow) => (
    <>
      {openSql === q.id && <pre className="aug-fs-xs" style={SQL_BOX}>{q.sql}</pre>}
      {editing === q.id && <EditTrustedForm row={q} onDone={() => { setEditing(null); afterTrustedWrite(); }} />}
      {actErr?.id === q.id && <p role="alert" className="aug-fs-xs" style={{ color: "var(--red4)", margin: "4px 0 0" }}>{actErr.text}</p>}
    </>
  );
  const sqlButton = (q: TrustedQueryRow) => (
    <Button size="xs" variant="ghost" onClick={() => setOpenSql(o => (o === q.id ? null : q.id))}>
      {openSql === q.id ? "Hide" : "SQL"}
    </Button>
  );
  const removeButton = (q: TrustedQueryRow) => (
    <Button size="xs" variant="ghost" disabled={busy === q.id} data-testid={`tq-delete-${q.id}`} onClick={() => remove(q)}>
      Remove
    </Button>
  );
  const where = (q: TrustedQueryRow) => `${connectionLabel(q.connection_id, conns)} · v${q.version}`;

  // ── the readings, said once ──
  const list = readings ?? [];
  const visible = showAll ? list : list.slice(0, READINGS_SHOWN);
  const readingsMeta = useMemo(() => {
    if (!readings?.length) return "";
    const by = new Map<string, number>();
    for (const r of readings) by.set(r.resolution_source, (by.get(r.resolution_source) ?? 0) + 1);
    const sources = [...by].sort((a, b) => b[1] - a[1]).map(([s, n]) => `${formatCount(n)} by ${settledBy(s)}`).join(", ");
    const served = readings.reduce((n, r) => n + (r.use_count || 0), 0);
    return `${formatCount(readings.length)} · ${sources} · served ${compactNumber(served)}× in all`;
  }, [readings]);

  const verdicts = summary?.verdicts;
  const trend = verdicts?.trend ?? [];

  return (
    <Page testId="memory-page">
      {!queriesOnly && <>
      {connId ? (
        <section aria-label="The one learned list" data-testid="memory-learned" style={{ ...CARD, padding: "12px 16px" }}>
          <LearnedPanel connId={connId} />
        </section>
      ) : <Empty>Choose a connection in the bar above: its learned list leads this page.</Empty>}

      </>}
      {/* What waits here is in the one Needs you list too (audit R9): a section in the page's words, drawn only when a
          trusted query waits — loading and a failed read are said under "Queries it trusts", which reads the same rows */}
      <ToActOn title="Trusted queries to approve" testId="memory-needs">
        {waiting.map(q => {
            const failed = q.status === "draft" && (q.verification as { passed?: boolean } | null)?.passed === false;
            return (
              <div key={q.id} data-testid={`tq-${q.id}`}>
                <NeedsRow title={<span title={q.question} style={{ ...ONE_LINE, display: "block" }}>{q.question}</span>}
                  detail={q.status === "proposed"
                    ? `Proposed · ${where(q)} — approving lets it reach prompts, and is recorded.`
                    : failed ? `Verification failed — it stays a draft, out of every prompt. ${where(q)}`
                    : `Draft · ${where(q)} — re-verify to propose it.`}
                  actions={q.status === "proposed" ? (
                    <>
                      <Button size="xs" variant="default" disabled={busy === q.id} data-testid={`tq-approve-${q.id}`}
                        onClick={() => act(q.id, () => transitionTrustedQuery(q.id, "approve", actorName()),
                          "Approved — it now reaches prompts, and the approval is on the ledger.")}>
                        Approve
                      </Button>
                      <Button size="xs" variant="ghost" disabled={busy === q.id}
                        onClick={() => act(q.id, () => transitionTrustedQuery(q.id, "reject", actorName()), "Rejected.")}>
                        Reject
                      </Button>
                      <Button size="xs" variant="ghost" disabled={busy === q.id}
                        onClick={() => setEditing(e => (e === q.id ? null : q.id))}>Edit</Button>
                      {sqlButton(q)}
                      {removeButton(q)}
                    </>
                  ) : (
                    <>
                      <Button size="xs" variant="minimal" disabled={busy === q.id}
                        onClick={() => act(q.id, () => transitionTrustedQuery(q.id, "propose", actorName()),
                          "Re-verified and proposed.")}>
                        Re-verify &amp; propose
                      </Button>
                      <Button size="xs" variant="ghost" disabled={busy === q.id}
                        onClick={() => setEditing(e => (e === q.id ? null : q.id))}>Edit</Button>
                      {sqlButton(q)}
                      {removeButton(q)}
                    </>
                  )} />
                {sqlBelow(q)}
              </div>
            );
          })}
      </ToActOn>

      {!queriesOnly && <>
      <YoursSection conns={conns} onChanged={() => { void fetchReadings(); void fetchSummary(); }} />
      </>}
      <ConfirmAsk ask={ask} onClose={() => setAsk(null)} />

      <article aria-label="What the loop has learned" style={{ ...CARD, padding: "16px 20px" }}>
      {!queriesOnly && <>
        <Section title="Readings it remembers" testId="memory-readings" meta={readingsMeta}>
          {readings === null && !readingsErr ? <Loading what="the remembered readings" />
            : readingsErr ? <ReadFailed what="the remembered readings" error={readingsErr} onRetry={loadReadings} />
            : list.length === 0 ? (
              <Empty>Nothing remembered yet — a reading is kept when a probe, a person or a reviewer settles an ambiguous question.</Empty>
            ) : (
              <>
                {visible.map((r, i) => (
                  <Line key={r.id} first={i === 0}
                    figure={`${compactNumber(r.use_count)}×`}
                    figureTitle={r.last_used_at ? `served ${formatCount(r.use_count)} times · last ${formatTimestamp(r.last_used_at)}` : "not served yet"}
                    actions={
                      <Button variant="ghost" size="xs" disabled={revoking === r.id} data-testid={`reading-revoke-${r.id}`}
                        onClick={() => askRevoke(r)}
                        title="Revoke: asks first. The reading is kept in the history and given to no answer; the next matching question is asked again">
                        {revoking === r.id ? "Revoking" : "Revoke"}
                      </Button>
                    }
                    below={revokeErr?.id === r.id && (
                      <p role="alert" className="aug-fs-xs" style={{ color: "var(--red4)", margin: "4px 0 0" }}>Not revoked — {revokeErr.text}</p>
                    )}>
                    <div className="aug-fs-chrome" style={{ ...ONE_LINE, color: "var(--t1)" }}
                      title={`${r.subject} → ${r.resolved_reading}`}>
                      <span style={{ color: "var(--t2)" }}>{r.subject}</span>
                      <span style={MUTED}> → </span>{r.resolved_reading}
                    </div>
                    <div className="aug-fs-sm" style={{ ...MUTED, ...ONE_LINE }} title={formatTimestamp(r.created_at)}>
                      settled by {settledBy(r.resolution_source)} · {connectionLabel(r.connection_id, conns) || "no connection"} · {dayWords(r.created_at)}
                    </div>
                    {r.resolved_sql && (
                      <div className="aug-fs-sm" title={r.resolved_sql}
                        style={{ ...MUTED, ...ONE_LINE, fontFamily: "var(--font-mono)" }}>{r.resolved_sql}</div>
                    )}
                  </Line>
                ))}
                {list.length > READINGS_SHOWN && !showAll && (
                  <div className="aug-fs-xs" style={{ ...ROW, ...MUTED, ...RULE, paddingTop: 8 }}>
                    <span>{formatCount(READINGS_SHOWN)} of {formatCount(list.length)} shown</span>
                    <Button variant="ghost" size="xs" onClick={() => setShowAll(true)}>Show all {formatCount(list.length)}</Button>
                  </div>
                )}
              </>
            )}
        </Section>

      </>}
        <Section title="Queries it trusts" testId="memory-trusted"
          style={{ ...RULE, marginTop: 16, paddingTop: 14 }}
          meta={trusted ? `${formatCount(approved)} approved · only approved ones reach a prompt` : ""}
          right={
            <Button variant="ghost" size="xs" onClick={() => setShowSeed(s => !s)} data-testid="tq-seed-toggle">
              {showSeed ? "Close" : "Seed a trusted query"}
            </Button>
          }>
          {showSeed && <SeedTrustedForm key={connId} connId={connId} onDone={() => { setShowSeed(false); afterTrustedWrite(); }} />}
          {actNote && <p className="aug-fs-xs" role="status" style={{ color: "var(--grn4)", margin: "0 0 6px" }}>{actNote}</p>}
          {trusted === null && !trustedErr ? <Loading what="the trusted queries" />
            : trustedErr ? <ReadFailed what="the trusted queries" error={trustedErr} onRetry={loadTrusted} />
            : settled.length === 0 ? (
              <Empty>
                {waiting.length ? "None approved yet — the ones waiting are above." : "None yet — seed one, accept one from the Semantic Layer’s Import tab, or a verified answer lands here."}
              </Empty>
            ) : settled.map((q, i) => (
              <div key={q.id} data-testid={`tq-${q.id}`}>
                <Line first={i === 0}
                  actions={<>
                    {sqlButton(q)}
                    {q.status === "approved" && (
                      <Button size="xs" variant="ghost" disabled={busy === q.id}
                        onClick={() => act(q.id, () => transitionTrustedQuery(q.id, "deprecate", actorName()),
                          "Deprecated — it no longer reaches prompts.")}>
                        Deprecate
                      </Button>
                    )}
                    {removeButton(q)}
                  </>}
                  below={sqlBelow(q)}>
                  <div style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0 }}>
                    <Dot hue={q.status === "approved" ? "green" : "grey"}
                      title={q.status === "approved" ? "approved — reaches prompts" : `${q.status} — out of every prompt`} />
                    <span className="aug-fs-chrome" title={q.question} style={{ ...ONE_LINE, color: "var(--t1)" }}>{q.question}</span>
                    {q.status !== "approved" && <Chip>{q.status}</Chip>}
                  </div>
                  <div className="aug-fs-sm" title={q.note || undefined} style={{ ...MUTED, ...ONE_LINE, paddingLeft: 15 }}>
                    {where(q)}{q.note ? ` · ${q.note}` : ""}
                  </div>
                </Line>
              </div>
            ))}
        </Section>

      {!queriesOnly && <>
        <div style={{ ...RULE, marginTop: 16, paddingTop: 14, display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(300px, 1fr))", gap: 24 }}>
          <Section title="What reviewers said" testId="memory-verdicts"
            meta={verdicts && verdicts.total > 0
              ? <>{countNoun(verdicts.total, "verdict")}{verdicts.acceptance_rate != null && (
                  <span title="A correction counts as half an acceptance."> · {pct(verdicts.acceptance_rate)} accepted</span>
                )}</>
              : ""}>
            {summaryState === "loading" ? <Loading what="the verdicts" />
              : summaryState === "failed" ? <ReadFailed what="the verdicts" onRetry={loadSummary} />
              : !verdicts || verdicts.total === 0 ? <Empty>No reviewer has judged an answer yet.</Empty>
              : (
                <>
                  <HBars testId="memory-verdict-bars" bars={Object.entries(verdicts.counts ?? {}).map(([k, n]) => ({
                    key: k, name: VERDICT_WORD[k] ?? keyToWords(k), value: n, shown: formatCount(n),
                    tip: `${VERDICT_WORD[k] ?? keyToWords(k)}: ${countNoun(n, "verdict")}`,
                  }))} />
                  <div style={{ marginTop: 12 }}>
                    {trend.length >= 2 ? (
                      <>
                        <div className="aug-fs-xs" style={{ ...MUTED, marginBottom: 4 }}>
                          Accepted each week · {pct(trend[0].acceptance_rate)} → {pct(trend[trend.length - 1].acceptance_rate)} over {trend.length} weeks
                        </div>
                        {/* A column per measured week, never wider than a column needs: two weeks are two marks, not a wall. */}
                        <div style={{ maxWidth: Math.max(120, trend.length * 40) }}>
                        <Columns height={44} columns={trend.map(t => ({
                          key: t.week, value: t.acceptance_rate, label: t.week.replace(/^\d{4}-/, ""),
                          tip: `${t.week}: ${pct(t.acceptance_rate)} of ${countNoun(t.total, "verdict")} accepted`,
                        }))} />
                        </div>
                      </>
                    ) : (
                      <Empty>Fewer than two measured weeks — one point is a number, not a trend.</Empty>
                    )}
                  </div>
                  <div className="aug-fs-xs" style={{ ...MUTED, marginTop: 8 }}
                    title="Not how memory moved confidence, nor how many clarify questions it saved.">
                    Only acceptance is measured — not what memory changed.
                  </div>
                </>
              )}
          </Section>

          <Section title="Training corpus" testId="memory-corpus-moved" meta="on the AI Factory since 2026-11-26">
            <p className="aug-fs-sm" style={{ margin: 0, color: "var(--t2)" }}>
              What reviewers&apos; verdicts and the trusted queries become — the gates, Export now and which verdicts fed each
              version — is on the AI Factory&apos;s Corpus tab, where it is used.{" "}
              <Button size="xs" variant="link" onClick={() => openInApp("/?tab=ai-factory&factory=corpus")}>Open it</Button>
            </p>
          </Section>
        </div>
      </>}
      </article>
    </Page>
  );
}

// ── trusted-query forms (read first, edit behind Edit) ───────────────────────────────────────────────────────────────

const fieldStyle: React.CSSProperties = {
  width: "100%", boxSizing: "border-box", background: "var(--bg-2)",
  border: "1px solid var(--b1)", borderRadius: "var(--r2)",
  color: "var(--t1)", padding: "6px 8px", marginBottom: 6,
};

function SeedTrustedForm({ connId, onDone }: { connId?: string; onDone: () => void }) {
  const [conns, setConns] = useState<Connection[]>([]);
  const [f, setF] = useState({ connection_id: "", question: "", sql: "", note: "" });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  useEffect(() => {
    let current = true;
    getConnections().then(cs => {
      if (!current) return;
      setConns(cs);
      const selected = connId ? cs.find(c => c.id === connId) : cs[0];
      if (!selected) {
        setErr("Choose an available connection before verifying the query.");
        return;
      }
      setF(v => ({ ...v, connection_id: selected.id }));
    }).catch(() => {
      if (current) setErr("Connections could not be loaded. Close and reopen this form to retry.");
    });
    return () => { current = false; };
  }, [connId]);
  const seed = async () => {
    setBusy(true); setErr("");
    try {
      await createTrustedQuery({ ...f, actor: actorName() });
      onDone();
    } catch (e) { setErr(errText(e)); }
    finally { setBusy(false); }
  };
  return (
    <div className="aug-fs-sm" style={{ background: "var(--bg-1)", borderRadius: "var(--r3)", padding: 10, marginBottom: 10 }}>
      <SelectField aria-label="Trusted query connection" style={fieldStyle} value={f.connection_id}
        onChange={e => { setErr(""); setF(v => ({ ...v, connection_id: e.target.value })); }} data-testid="tq-seed-conn">
        {!f.connection_id && <option value="" disabled>Choose a connection</option>}
        {conns.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
      </SelectField>
      <Input style={fieldStyle} placeholder="The question this SQL answers, in the words people ask it"
        value={f.question} onChange={e => setF(v => ({ ...v, question: e.target.value }))}
        data-testid="tq-seed-question" />
      <Textarea style={{ ...fieldStyle, minHeight: 64 }}
        placeholder="SELECT …" value={f.sql} onChange={e => setF(v => ({ ...v, sql: e.target.value }))}
        data-testid="tq-seed-sql" />
      <Input style={fieldStyle} placeholder="note (optional) — why this is the right answer"
        value={f.note} onChange={e => setF(v => ({ ...v, note: e.target.value }))} />
      <div style={{ ...ROW, gap: 10 }}>
        <Button size="sm" disabled={busy || !f.question.trim() || !f.sql.trim() || !f.connection_id}
          onClick={seed} data-testid="tq-seed-submit">
          {busy ? "Verifying…" : "Seed"}
        </Button>
        <span className="aug-fs-xs" style={MUTED}>
          It runs and is guarded now: passing lands it proposed, failing a draft. Only approval reaches a prompt.
        </span>
      </div>
      {err && <p role="alert" className="aug-fs-xs" style={{ color: "var(--red4)", margin: "6px 0 0" }}>{err}</p>}
    </div>
  );
}

function EditTrustedForm({ row, onDone }: { row: TrustedQueryRow; onDone: () => void }) {
  const [f, setF] = useState({ question: row.question, sql: row.sql, note: row.note });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const save = async () => {
    setBusy(true); setErr("");
    try { await editTrustedQuery(row.id, { ...f, actor: actorName() }); onDone(); }
    catch (e) { setErr(errText(e)); }
    finally { setBusy(false); }
  };
  return (
    <div style={{ marginTop: 8 }}>
      <Input style={fieldStyle} value={f.question}
        onChange={e => setF(v => ({ ...v, question: e.target.value }))} />
      <Textarea style={{ ...fieldStyle, minHeight: 64 }}
        value={f.sql} onChange={e => setF(v => ({ ...v, sql: e.target.value }))} />
      <Input style={fieldStyle} placeholder="note" value={f.note}
        onChange={e => setF(v => ({ ...v, note: e.target.value }))} />
      <div style={{ ...ROW, gap: 10 }}>
        <Button size="xs" disabled={busy} onClick={save} title="Saving re-verifies it and resets any approval">Save</Button>
        <span className="aug-fs-xs" style={MUTED}>re-verifies, and resets any approval</span>
        {err && <span role="alert" className="aug-fs-xs" style={{ color: "var(--red4)" }}>{err}</span>}
      </div>
    </div>
  );
}

