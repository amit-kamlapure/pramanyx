"use client";

import { lazy, Suspense } from "react";
import { toast } from "@/components/ui/toast";
import { continuesReview, workRoute } from "@/lib/workRoute";
import { COMPOSER_TEXT } from "@/lib/typeRoles";
import { useEffect, useMemo, useRef, useState, useCallback } from "react";
import { answerableRun, DEEP_ANALYSIS_MODE, getCanvases, getConnections, getMetrics, listCards, listDashboards, listUserAgents, recordOverviewDrill, cancelActiveDeepRun, standingDashboards, type UserAgent } from "@/lib/api";
import { useQuery } from "@tanstack/react-query";
import { askedBefore, assistAt, historyStep, mentionIn, mentionOffers, withoutCommand, type Offer } from "@/lib/composerAssist";
import { useRichSchema } from "@/lib/schema-context";
import { doorFor, isPlainSend } from "@/lib/chatDoors";
import { attachmentKind, uploadAttachment, type AttachmentResult } from "@/lib/attachments";
import { projectThread, newSessionId, type PramanyxUIMessage, type ChatTurn } from "@/lib/chatTurn";
import { useExperience } from "@/lib/profiles";
import { searchVisibility, useSearchVisibility } from "@/lib/searchVisibility";
import { SelectField } from "@/components/ui/select";
import { usePramanyxChat, type UsePramanyxChatOptions } from "@/lib/usePramanyxChat";
import { takeQueuedAsk, useQueuedAsk } from "@/lib/askPanel";
import { changeable, setAskSubject, subjectBody, subjectKey, subjectWords, useAskSubject, usePageSubject } from "@/lib/askSubject";
import { SHEET_FILES, SheetEntryView, SheetGrounding, SheetTurnFoot, useSheetEntries } from "@/components/ask/SheetAssist";
import { useSheetDoors, useSheetsHome } from "@/lib/sheetBridge";
import { asksForAChange } from "@/lib/sheets";
import { useStickToBottom } from "@/lib/useStickToBottom";
import { brandEdge } from "@/components/ui/brand";
import { Button } from "@/components/ui/button";
import { StatusChip } from "@/components/brief/StatusChip";
import { sourceOf, SourcePanel, type SourcePanelData } from "./ChatMessage";
import { SourceFoot, sourcesOf } from "@/components/chat/AnswerFoot";
import { PartsMessage } from "./chat/PartsMessage";
import { ThreadPeople } from "./chat/ThreadPeople";
import { isShared, readThreadPeople, type ThreadPeople as People } from "@/lib/threads";

/** Who asked a question in a shared conversation: you (a question sent from this page carries no name yet), or them. */
function askedByWords(askedBy: string | undefined, people: People | null): string {
  const who = (askedBy || "").toLowerCase();
  return !who || who === people?.you ? "You asked" : `${who} asked`;
}
import { ErrorBoundary } from "./ErrorBoundary";
import { UpdateAnalysis } from "@/components/chat/UpdateAnalysis";
import { AnswerNow } from "@/components/chat/AnswerNow";
import styles from "./chat/ConversationInspector.module.css";
import { InspectorHost, InspectorProvider, useInspector } from "./shell/Inspector";
import { useNarrowScreen } from "@/lib/useNarrowScreen";
import { AnswerSources, SourceBeside, SourceContent } from "@/components/chat/AnswerSources";
import { HarnessContext, type HarnessLook } from "@/components/chat/harnessLook";
import { ConversationOf } from "@/components/chat/ContinueInCoworker";
import type { AnswerSource } from "@/lib/answerSources";

import { getApiBase } from "@/lib/config";
import { Icon } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";

const FALLBACK_STARTERS = [
  { text: "Show me the top 10 rows from any table",  mode: "ask" as const },
  { text: "What tables are available?",              mode: "ask" as const },
  { text: "What was the average order value last month?", mode: "ask" as const },
  { text: "Why did a key metric change recently?",   mode: "investigate" as const },
  { text: "What is driving an unexpected trend?",    mode: "investigate" as const },
  { text: "Diagnose an anomaly in the data",         mode: "investigate" as const },
];

// The default first-look — always the FIRST, featured starter on a
// fresh chat. Auto mode routes it to the deterministic overview fact tour.
const OVERVIEW_STARTER: Starter = {
  text: "Show me interesting facts about this schema",
  mode: "ask",
};

// requestMode/purpose (R13): a named research starter's declared route — sent on
// /ask so the router pins the deep or the explore route deterministically; chips style deep.
// label: the few words a named starter is listed by, when its question is a whole brief (the full text is what is asked).
type Starter = { text: string; mode: "ask" | "investigate"; requestMode?: "investigate" | "explore"; purpose?: string; label?: string };

interface Props {
  startPage?: (composer: React.ReactNode, suggestions: string[], fill: (text:string)=>void)=>React.ReactNode;
  connectionId: string;
  canvasId?: string | null;
  quickReads?: React.ReactNode;
  restoreSessionId?: string | null;
  /** A past run asked outside any conversation, opened as a conversation of that turn (`lib/pastRun`): drawn as a
   *  restored thread is, and a follow-up continues it — its history is these messages. */
  initialMessages?: PramanyxUIMessage[] | null;
  initialQuestion?: string;
  initialMode?: "ask" | "investigate";
  coworkerSubmit?: boolean;
  /** When the seeded question is a drill into a known finding, its insight id —
   *  routes the first turn to the Tier-0 Finding Dossier instead of a fresh deep analysis. */
  initialInsightId?: string;
  /** Optional landing block rendered atop the empty state (e.g. canvas Capabilities). */
  capabilities?: React.ReactNode;
  /** PX-5 — arrive already talking to one agent (the agent surface's Chat door).
   *  Seeds the composer's agent picker; the person can still switch or clear it. */
  initialAgentId?: string;
  /** Beside another page: the address stays that page's, and the connection's general suggestions are left out. */
  beside?: boolean;
  /** An existing Ask tab remains pinned while the page changes connections. */
  differentPageSource?: boolean;
  /** Which screen's `?chat=` is this panel's: `main` for the Ask screen, `canvas:<id>` for a canvas (`addressIsMine`). */
  address?: string;
  /** The coworker's layout for the conversation (`chat/harnessLook.ts`): the Ask panel's. */
  harness?: boolean;
  /** The one coworker's conversation at full size (a Data Canvas, 2026-11-20): with `harness`, the Ask panel's composer
   *  and conversation, as beside the work. */
  oneConversation?: boolean;
  /** Told the conversation's id and its first question once it has one: the Ask panel names its tab by it. */
  onSession?: (session: string, title: string) => void;
  /** A draft or active stream cannot be reconstructed from stored messages. */
  onLocalWork?: (pending: boolean) => void;
  /** A new conversation, beside this one: what the composer's /new does. Absent, /new is not offered. */
  onNew?: () => void;
  /** The Ask panel's conversation in front: it sends a question asked from outside the panel, on a chart (2026-11-19). */
  takesQueued?: boolean;
}

/** The modes a person can PICK in the composer. `auto` is deliberately absent: the
 *  toggle offers Quick and Agent, and Agent is the default (2026-08-26). */
export type ChatMode = "ask" | "investigate";

/** What `sendQuestion` may route with — the picker's two, plus the internal `auto`.
 *
 *  `auto` is not a mode anyone can select any more, but it is not dead: it is the only
 *  value that reaches the unified `/ask` door, and with it the router receipt, the
 *  deterministic overview tour and the clarify gate. The starters, the clarify
 *  follow-ups and the depth re-run route with it deliberately. Collapsing this into
 *  `ChatMode` would silently delete those three behaviours.
 */
type RouteMode = ChatMode | "auto";

/** A rejected team request may have reached a model or failed earlier.
 * Explain the safe next step only for a confirmed refusal with no results. */
function SeparateSources({ turn, names }: { turn: ChatTurn; names: Record<string, string> }) {
  if (turn.status !== "done" || turn.rows.length || turn.columns.length || turn.sql ||
      !turn.guardReceipts.some(r => r.guard === "approved_measures" && r.action === "not_answered")) return null;
  const words = (value: string) => " " + value.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim() + " ";
  const q = words(turn.question);
  const mentioned = new Set(Object.values(names).map(words).filter(name => name.trim() && q.includes(name)));
  if (mentioned.size < 2) return null;
  return <p className="aug-fs-sm" style={{ color: "var(--t2)" }}>
    No figures were combined. Ask separately for each source and use Compare to review the receipts.
    Verify units, currencies and reporting calendars before combining figures.
  </p>;
}

/** A focused question needs the approved metric's contact. Draft authors
 * and approvers do not own it by implication. */
function MetricOwner({ connectionId, metric }: { connectionId: string; metric: string }) {
  const access = useSearchVisibility();
  const visible = access.kind("metric") && !access.blocked(metric);
  const { data, isError } = useQuery({
    queryKey: ["ask-mention-metrics", access.key, connectionId],
    queryFn: () => getMetrics(connectionId),
    enabled: visible && !!connectionId,
  });
  if (!visible || !connectionId) return null;
  const approved = data?.filter(m => m.name === metric && m.status === "approved") ?? [];
  const owners = new Set(approved.map(m => m.owner?.trim() || ""));
  const owner = approved[0]?.owner?.trim();
  const text = isError ? "Metric owner unavailable" : !data ? "Checking metric owner…"
    : !approved.length ? "No approved definition found"
    : owners.size > 1 ? "Definitions disagree on the owner. Check the approved version in the answer receipt."
    : !owner ? "No owner recorded for this metric"
    : access.blocked(owner) ? "Metric owner unavailable" : "Metric owner · " + owner;
  return <p className="aug-fs-sm" style={{ color: "var(--t2)" }}>{text}</p>;
}

/** The connection's tables and metrics a person can mention with @: read from the shared caches, and only once a mention
 *  has been started, so a conversation nobody mentions anything in reads neither. */
function MentionObjects({ connectionId, onObjects }: { connectionId: string; onObjects: (objects: Offer[]) => void }) {
  const access = useSearchVisibility();
  const tables = access.kind("table"), measures = access.kind("metric"), apps = access.kind("dashboard"), spaces = access.kind("canvas");
  const { schema } = useRichSchema(tables ? connectionId : null);
  const { data: metrics } = useQuery({
    queryKey: ["ask-mention-metrics", access.key, connectionId], queryFn: () => getMetrics(connectionId), enabled: measures && !!connectionId, staleTime: 5 * 60_000,
  });
  // Stage 2 — the person's own dashboards, and the cards placed on them (never another person's): a card is offered with
  // the dashboard it is on
  const { data: boards } = useQuery({
    queryKey: ["ask-mention-dashboards", access.key, connectionId], enabled: apps && !!connectionId, staleTime: 5 * 60_000,
    queryFn: async () => {
      const mine = standingDashboards(await listDashboards(connectionId));
      const on = new Map<string, string>();
      for (const d of mine) for (const c of d.cards) if (!on.has(c)) on.set(c, d.title);
      const cards = on.size ? (await listCards({ connectionId })).filter(c => on.has(c.id)) : [];
      return { dashboards: mine, cards: cards.map(c => ({ title: c.title, on: on.get(c.id) ?? "" })) };
    },
  });
  const { data: canvases } = useQuery({
    queryKey: ["ask-mention-canvases", access.key, connectionId], queryFn: () => getCanvases(), enabled: spaces && !!connectionId,
  });
  useEffect(() => {
    const peers = (spaces ? canvases ?? [] : []).filter(c => !c.is_legacy && !c.refusal && c.scopes[0]?.connection_id !== connectionId)
      .map(c => ({ value: c.name, label: c.name, hint: "compare Data Canvas" }));
    onObjects([...peers, ...mentionOffers(tables ? schema?.tables ?? [] : [], measures ? metrics ?? [] : [],
      (apps && boards) || { dashboards: [], cards: [] })]);
  }, [schema, metrics, boards, canvases, connectionId, onObjects, tables, measures, apps, spaces]);
  return null;
}

/* ── Input box — module-level so React never remounts it on parent re-render ── */
interface InputBoxProps {
  landing?: boolean;
  quickNext?: boolean;
  textareaRef: React.RefObject<HTMLTextAreaElement | null>;
  multiline?: boolean;
  input: string;
  setInput: (v: string) => void;
  streaming: boolean;
  mode: ChatMode;
  setMode: (m: ChatMode) => void;
  onSend: () => void;
  onLatestSource?: () => void;
  onStop: () => void;
  onClear: () => void;
  attachedFile?: File | null;
  onAttach?: (f: File | null) => void;
  fileTypes?: string;
  // User-defined agents — an empty roster hides the picker.
  agents?: UserAgent[];
  agentId?: string;
  setAgentId?: (id: string) => void;
  /** Arc FA-2 — what the next question is about, in a line ("Asking about 12 orders · from Late dispatch"), and the
   *  way to take it off. Absent: the composer is as it was. */
  subject?: string;
  onDropSubject?: () => void;
  /** The subject is one a change can be asked about (`changeable`): the composer says so. */
  changes?: boolean;
  /** The coworker's composer: its edge wears the brand's colours at rest, as the coworker's does. */
  harness?: boolean;
  /** The Ask panel's composer (the user, 2026-11-20: "Do we need Quick/Agent, Agent selection dropdown here? I dont think
   *  so"): no way to choose how it answers or as whom — the conversation decides, a deep analysis being one of its tools. */
  plain?: boolean;
  /** What the composer offers while a person writes (`lib/composerAssist.ts`): @ objects, / commands, ↑↓ history. */
  priorReview?: boolean;
  assist?: ComposerAssistSources;
  /** Beside a sheet: what the composer says it takes, the files it takes (a sheet is made of one), and that a file alone
   *  may be sent. */
  sheet?: boolean;
  /** On the Spreadsheets home: a file it takes is made into a new sheet, said so. */
  newSheets?: boolean;
}

interface ComposerAssistSources {
  objects: Offer[];
  commands: Offer[];
  onCommand: (value: string) => void;
  /** The questions already asked in the conversation, oldest first. */
  history: string[];
  /** A person started writing a mention: read the objects there are to mention. */
  onWantObjects: () => void;
}

function InputBox({ landing, textareaRef, quickNext, multiline, input, setInput, streaming, mode, setMode, onSend, onLatestSource, onStop, onClear, attachedFile, onAttach, fileTypes, agents, agentId, setAgentId, subject, onDropSubject, changes = false, harness = false, plain = false, priorReview = false, assist, sheet = false, newSheets = false }: InputBoxProps) {
  const [focused, setFocused] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  // what the composer offers at the caret, and where a walk through the questions already asked stands
  const [caret, setCaret] = useState(0);
  const [pick, setPick] = useState(0);
  const [shut, setShut] = useState<number | null>(null);
  const [walk, setWalk] = useState<{ at: number; draft: string }>({ at: -1, draft: "" });
  const draftRoute = workRoute(input, priorReview);
  const found = assist ? assistAt(input, caret, assist.objects, assist.commands) : null;
  const offered = found && shut !== found.start ? found : null;
  const compact = landing && !offered && !attachedFile && !subject && !input.includes("\n") && input.length<52 && draftRoute.route!=="teams" && draftRoute.route!=="candidate";
  const offeredKey = offered ? `${offered.kind}:${offered.start}:${offered.query}` : "";
  useEffect(() => { setPick(0); }, [offeredKey]);
  const wantsObjects = !!assist && /(^|\s)@/.test(input);
  useEffect(() => { if (wantsObjects) assist?.onWantObjects(); }, [wantsObjects]); // eslint-disable-line react-hooks/exhaustive-deps -- once a mention starts
  const placeAt = (at: number) => requestAnimationFrame(() => {
    const ta = textareaRef.current;
    if (ta) { ta.setSelectionRange(at, at); setCaret(at); }
  });
  const choose = (offer: Offer) => {
    if (!offered || !assist) return;
    if (offered.kind === "mention") {
      const next = mentionIn(input, offered, offer);
      setInput(next.text);
      placeAt(next.caret);
    } else {
      setInput(withoutCommand(input, offered));
      placeAt(0);
      assist.onCommand(offer.value);
    }
  };
  const remembered = (e: React.SyntheticEvent<HTMLTextAreaElement>) => setCaret(e.currentTarget.selectionStart ?? 0);

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0] ?? null;
    onAttach?.(file);
    e.target.value = ""; // reset so same file can be re-selected
  };

  return (
    <div
      data-landing={compact || undefined}
      className="flex flex-col overflow-hidden"
      style={{
        // The composer is a field: --bg-3 and a --b2 hairline, with no shadow. Focus is drawn on the frame,
        // so the textarea inside keeps no outline of its own (aug-focus-frame).
        borderRadius: "var(--r-composer)",
        // at rest a hairline; while a person is writing to the model, the edge takes the brand's colours
        ...(focused || harness ? brandEdge("var(--bg-3)") : { background: "var(--bg-3)", border: "1.5px solid var(--b2)" }),
      }}
    >
      {/* Arc FA-2 — the subject the question carries, chosen on a dashboard */}
      {subject && (
        <div style={{ display: "flex", alignItems: "center", gap: 6, padding: "6px 12px 0" }}>
          <div data-testid="chat-subject" className="aug-fs-xs" style={{
            display: "flex", alignItems: "center", gap: 5, minWidth: 0,
            padding: "2px 8px", borderRadius: "var(--r2)",
            background: "var(--blue1)",
            color: "var(--blue5)", maxWidth: "100%",
          }}>
            <Icon name="table" size={11} className="shrink-0" />
            <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{subject}</span>
            <Button variant="ghost" size="icon-xs" onClick={() => onDropSubject?.()} title="Ask without it" aria-label="Ask without it"
              data-testid="chat-subject-drop"
              className="aug-fs-sm h-auto w-auto p-0 hover:bg-transparent dark:hover:bg-transparent"
              style={{ marginLeft: 2, opacity: .6, lineHeight: 1, color: "inherit" }}>×</Button>
          </div>
        </div>
      )}
      {/* Attached file chip */}
      {attachedFile && (
        <div style={{ display: "flex", alignItems: "center", gap: 6, padding: "6px 12px 0" }}>
          <div style={{
            display: "flex", alignItems: "center", gap: 5,
            padding: "2px 8px", borderRadius: "var(--r2)",
            background: "var(--blue1)",
            fontSize: 11, color: "var(--blue5)", maxWidth: 320,
          }}>
            <Icon name="attach" size={11} className="shrink-0" />
            <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{attachedFile.name}</span>
            <Button variant="ghost" size="icon-xs" onClick={() => onAttach?.(null)} title="Remove attachment"
              className="h-auto w-auto p-0 hover:bg-transparent dark:hover:bg-transparent"
              style={{ marginLeft: 2, opacity: .6, lineHeight: 1, color: "inherit", fontSize: 12 }}>×</Button>
          </div>
        </div>
      )}

      {/* What is on offer at the caret: objects to mention, or commands — chosen with the arrows and Enter, or a click */}
      {offered && (
        <div id="composer-offers" role="listbox" data-testid="composer-offers" data-kind={offered.kind}
          aria-label={offered.kind === "mention" ? "Objects to mention" : "Commands"}
          style={{ display: "flex", flexDirection: "column", gap: 1, padding: "6px 6px 0", maxHeight: 220, overflowY: "auto" }}>
          {offered.offers.map((o, i) => (
            <Button key={`${o.hint}:${o.value}`} variant="ghost" size="xs" role="option" aria-selected={i === pick} data-testid="composer-offer"
              onMouseDown={e => e.preventDefault()} onClick={() => choose(o)}
              style={{ justifyContent: "space-between", gap: 8, background: i === pick ? "var(--bg-sel)" : undefined }}>
              <span style={{ minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", color: "var(--t1)" }}>{o.label}</span>
              <span style={{ flex: "none", color: "var(--t3)" }}>{o.hint}</span>
            </Button>
          ))}
        </div>
      )}

      {/* Textarea row */}
      <textarea aria-label="Your question"
        ref={textareaRef}
        rows={compact ? 1 : multiline || assist ? 2 : 1}
        value={input}
        onChange={(e) => { setInput(e.target.value); setCaret(e.target.selectionStart ?? 0); if (walk.at !== -1) setWalk({ at: -1, draft: "" }); }}
        onSelect={remembered}
        onClick={remembered}
        aria-expanded={offered ? true : undefined}
        aria-controls={offered ? "composer-offers" : undefined}
        onKeyDown={(e) => {
          if (offered) {
            const n = offered.offers.length;
            if (e.key === "ArrowDown") { e.preventDefault(); setPick(i => (i + 1) % n); return; }
            if (e.key === "ArrowUp") { e.preventDefault(); setPick(i => (i - 1 + n) % n); return; }
            if ((e.key === "Enter" || e.key === "Tab") && !e.shiftKey) { e.preventDefault(); choose(offered.offers[Math.min(pick, n - 1)]); return; }
            if (e.key === "Escape") { e.preventDefault(); setShut(offered.start); return; }
          } else if (assist && !e.shiftKey && !e.altKey && !e.metaKey && !e.ctrlKey) {
            // ↑ copies only the question text into a new draft. ↓ restores the draft we started with.
            const ta = e.currentTarget;
            const top = !input.slice(0, ta.selectionStart ?? 0).includes("\n");
            const bottom = !input.slice(ta.selectionEnd ?? input.length).includes("\n");
            if (e.key === "ArrowUp" && top && (input === "" || walk.at !== -1)) {
              const at = historyStep(assist.history, walk.at, "back");
              if (at !== -1) {
                e.preventDefault();
                setWalk({ at, draft: walk.at === -1 ? input : walk.draft });
                setInput(assist.history[at]);
                placeAt(assist.history[at].length);
                return;
              }
            }
            if (e.key === "ArrowDown" && bottom && walk.at !== -1) {
              e.preventDefault();
              const at = historyStep(assist.history, walk.at, "forward");
              const text = at === -1 ? walk.draft : assist.history[at];
              setWalk({ at, draft: walk.draft });
              setInput(text);
              placeAt(text.length);
              return;
            }
          }
          if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); setWalk({ at: -1, draft: "" }); onSend(); }
        }}
        onFocus={() => setFocused(true)}
        onBlur={() => setFocused(false)}
        /* P5 — the input is NEVER disabled. A user who has thought of the next question
           while an answer streams should be able to type it; sending interrupts the run
           in flight (useChat.ask aborts before it starts, and the backend stops the core
           at its next checkpoint). Disabling here made the product argue with the user
           about whose turn it was. */
        placeholder={compact ? "Ask a question…" : harness
          ? `${sheet ? "Ask about this sheet, drop a file, or ask for a change" : newSheets ? "Drop a file and say what it is for, or ask anything" : changes ? "Ask anything, or describe a change" : "Ask anything"}${assist ? " · @ for objects, / for commands, ↑↓ for history" : ""}`
          : multiline ? "Ask anything about your data…" : "Ask your question…"}
        className="aug-focus-frame w-full bg-transparent text-zinc-100 placeholder:text-[var(--t3)] px-4 pt-3 pb-2 resize-none focus:outline-none disabled:opacity-50"
        // the frame around it says it is being written in: the field draws no second one inside; what a person types is
        // at the size it is sent at — the coworker's box writes the same (`lib/typeRoles.ts`)
        style={{ display: "block", border: "none", outline: "none", boxShadow: "none", fontFamily: "inherit",
                 fontSize: COMPOSER_TEXT, lineHeight: 1.5 }}
      />

      {onLatestSource && (
        <Button type="button" size="xs" variant="outline" className="self-start not-focus:sr-only"
          onClick={onLatestSource}>Show source for latest answer</Button>
      )}
      {/* Toggle row — mode buttons left, actions right */}
      <div className="flex items-center justify-between px-3 pb-2">
        {/* Mode toggle — Quick answers, Agent runs a deep analysis. Agent is the default. The one conversation's composer has none:
            the conversation decides, and a typed /agent is said here until it is let go (the user, 2026-11-23 — it stayed on
            for the rest of the conversation with nothing on screen saying so). */}
        {compact ? <SelectField aria-label="Analysis mode" value={mode} onChange={e=>setMode(e.target.value as ChatMode)}>
          <option value="ask">Auto</option><option value={DEEP_ANALYSIS_MODE}>Deep</option>
        </SelectField> : plain && !sheet && !agentId && !subject && !attachedFile && (draftRoute.route === "teams" ||
          (!quickNext && mode !== DEEP_ANALYSIS_MODE && draftRoute.route === "candidate")) ? (
          <span className="aug-fs-xs" style={{color:"var(--t2)"}} title="The model receives your question and approved metric names. Use /agent to run a deep analysis with one agent.">
            {draftRoute.explicit ? "Team" : "May use a team"} · up to 7 calls
          </span>
        ) : plain ? (mode === DEEP_ANALYSIS_MODE ? (
          <span data-testid="composer-depth" className="aug-fs-xs"
            style={{ marginRight: 8, display: "inline-flex", alignItems: "center", gap: 4, padding: "2px 2px 2px 8px",
              borderRadius: "var(--r2)", background: "var(--gray-a3)", color: "var(--t1)" }}>
            <Icon name="spark" size={12} /> Agent
            <Button variant="ghost" size="icon-xs" aria-label="Answer straight away instead" title="Answer straight away instead · /quick"
              onClick={() => setMode("ask")}>
              <Icon name="close" size={12} />
            </Button>
          </span>
        ) : <span />) : <span />}

        {/* The one conversation (2026-11-20) has no agent picker: a saved agent is asked by name in the conversation. One
            the person arrived talking to (an agent's own Chat door) is still said here, and can be let go. */}
        {plain && agentId && setAgentId && (
          <span data-testid="composer-agent" className="aug-fs-xs" style={{ marginRight: "auto", display: "inline-flex", alignItems: "center", gap: 6, color: "var(--t2)" }}>
            Talking to {agents?.find(a => a.id === agentId)?.name ?? "a saved agent"}
            <Button variant="ghost" size="icon-xs" aria-label="Stop talking to this agent" title="Stop talking to this agent" onClick={() => setAgentId("")}>
              <Icon name="close" size={12} />
            </Button>
          </span>
        )}

        {/* Agent picker — answer AS a saved user-defined persona.
            Hidden when the roster is empty (flag off → the list endpoint 404s → []), and in the one conversation. */}
        {/* Actions: clear · attach · send/stop */}
        <div className="flex items-center gap-1.5">
          {!multiline && !streaming && (
            <Button
              variant="ghost"
              size="xs"
              onClick={onClear}
              className="aug-fs-sm px-1"
              style={{ color: "var(--t3)" }}
              title="Clear conversation"
            >
              Clear
            </Button>
          )}

          {fileTypes && <>
            <input
              ref={fileInputRef}
              type="file"
              accept={fileTypes}
              style={{ display: "none" }}
              onChange={handleFileChange}
            />

            {/* Attach button */}
            <Button
              variant="ghost" size="icon-sm"
              onClick={() => fileInputRef.current?.click()}
              title={sheet || newSheets ? "Make a sheet from a file" : "Attach file"}
              style={{ color: attachedFile ? "var(--blue4)" : "var(--t3)" }}
            >
              <Icon name={compact?"plus":"attach"} size={compact?21:15} label="Attach a file" />
            </Button>
          </>}

          {/* Send ⇄ Stop — one solid circular button that morphs in place (CK-grade):
              a filled interactive-blue disc with an up-arrow while composing, a filled
              square while a run streams (kept enabled so Stop is always one click away). */}
          {streaming ? (
            <Button
              variant="ghost"
              size="icon-sm"
              onClick={onStop}
              title="Stop"
              className="aug-pressable rounded-[var(--r-pill)] hover:bg-transparent dark:hover:bg-transparent"
              style={{ width: 32, height: 32, background: "var(--t2)", color: "var(--bg-1)" }}
            >
              <Icon name="stop" size={12} className="aug-icon-filled" />
            </Button>
          ) : (
            <Button
              variant="ghost"
              size="icon-sm"
              onClick={() => onSend()}
              disabled={!input.trim() && !(sheet && attachedFile)}
              title="Send"
              className="aug-pressable rounded-[var(--r-pill)] hover:bg-transparent dark:hover:bg-transparent disabled:opacity-100"
              style={{
                width: 32, height: 32,
                background: input.trim() || (sheet && attachedFile) ? "var(--blue-solid)" : "var(--bg-3)",
                color: input.trim() || (sheet && attachedFile) ? "var(--on-primary)" : "var(--t3)",
              }}
            >
              <Icon name="send" size={16} stroke={2.2} />
            </Button>
          )}
        </div>
      </div>
    </div>
  );
}

// ── Debug log drawer ──────────────────────────────────────────────────────────
// CA-1: fed from the SDK's onData callback (every typed data part as it arrives)
// rather than the retired reducer's SSE tap. Text deltas don't appear — the
// drawer's job is "which frames arrived", and every frame that isn't pure text
// is a data part now.

export interface DebugEvent {
  ts: number;            // Date.now()
  type: string;          // data part name (the wire frame's type)
  summary: string;       // brief human-readable summary
  payload: unknown;      // full payload (shown on expand)
}
const MAX_LOG = 300;

function DebugLogDrawer({ eventLogRef, onClose }: { eventLogRef: React.RefObject<DebugEvent[]>; onClose: () => void }) {
  const [events, setEvents] = useState<DebugEvent[]>([]);
  const [expanded, setExpanded] = useState<number | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);

  // Refresh every 500 ms while open
  useEffect(() => {
    const refresh = () => setEvents([...eventLogRef.current]);
    refresh();
    const id = setInterval(refresh, 500);
    return () => clearInterval(id);
  }, [eventLogRef]);

  useEffect(() => {
    if (scrollRef.current) scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
  }, [events.length]);

  // Keyed by SSE event TYPE — wire names, frozen (`ada_report` is the backend's spelling).
  const TYPE_COLOR: Record<string, string> = {
    start: "text-sky-400", done: "text-emerald-400", error: "text-red-400",
    ada_report: "text-violet-400", report: "text-blue-400",
    phase_complete: "text-amber-400", tables_used: "text-zinc-400", followups: "text-zinc-400",
  };

  return (
    <div className="fixed bottom-0 right-0 z-50 flex flex-col bg-zinc-950 border border-zinc-700/80 rounded-tl-[var(--r3)] shadow-[var(--shadow-md)]" style={{ width: 520, height: 380 }}>
      <div className="flex items-center gap-2 px-3 py-2 shrink-0">
        <span className="text-emerald-400"><Icon name="sql" size={16} label="Debug log" /></span>
        <span className="aug-fs-xs font-mono text-zinc-300 flex-1">SSE Event Log · {events.length} events</span>
        <span className="aug-fs-xs text-zinc-500 mr-2">⌘⇧L to close</span>
        <Button variant="ghost" size="icon-xs" onClick={onClose} className="text-zinc-500 hover:text-zinc-300 hover:bg-transparent"><Icon name="close" size={16} label="Close" /></Button>
      </div>
      <div ref={scrollRef} className="flex-1 overflow-y-auto min-h-0 font-mono aug-fs-xs">
        {events.length === 0 ? (
          <p className="text-zinc-500 p-3">No events yet. Send a message to start.</p>
        ) : events.map((ev, i) => (
          <div key={i} className="border-b border-zinc-900 hover:bg-zinc-900/40">
            <button
              className="w-full flex items-center gap-2 px-3 py-1.5 text-left"
              onClick={() => setExpanded(expanded === i ? null : i)}
            >
              {expanded === i
                ? <span className="text-zinc-500 shrink-0"><Icon name="chevd" size={16} /></span>
                : <span className="text-zinc-500 shrink-0"><Icon name="chevr" size={16} /></span>}
              <span className="text-zinc-500 shrink-0">{new Date(ev.ts).toLocaleTimeString()}</span>
              <span className={`shrink-0 w-28 truncate ${TYPE_COLOR[ev.type] ?? "text-zinc-300"}`}>{ev.type}</span>
              <span className="text-zinc-500 truncate flex-1">{ev.summary}</span>
            </button>
            {expanded === i && (
              <pre className="px-4 py-2 aug-fs-xs text-zinc-400 bg-zinc-900/60 overflow-x-auto whitespace-pre-wrap leading-relaxed">
                {JSON.stringify(ev.payload, null, 2)}
              </pre>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

/** A turn's steps as lines, for the conversation to continue from: each tool, and what it said when it said no. */
function stepsSaid(steps: { index: number; tool: string; ok: boolean; detail: string; refused?: boolean }[], found: string[] = []): string {
  const said = steps.map(s => `${s.index}. ${s.tool}${s.refused ? ` — said no: ${s.detail}` : !s.ok ? ` — failed: ${s.detail}` : ""}`).join("\n");
  // what the queries found, so the next turn starts from it rather than running them again (2026-11-20)
  return found.length ? `${said}\nWhat the queries found:\n${found.join("\n")}` : said;
}

/* ── Depth banner — the auto+transparency receipt on each /ask turn ──
   Shows the depth the router chose + why, with a one-click re-run at the
   other depth. Renders nothing on legacy/explicit and restored turns. */
function DepthBanner({ turn, onRerun }: { turn: ChatTurn; onRerun: (depth: "quick" | "deep") => void }) {
  const r = turn.route;
  if (!r) return null;
  const deep = r.depth === "deep";
  const overview = r.depth === "overview";
  const done = turn.status !== "loading";
  // The coworker's layout keeps what a person acts on or must be told: how the platform read the question, what the turn
  // was about, and the other depth to ask again at. Which depth answered is the composer's own choice, already in view.
  // a change asked in the conversation is not re-run as an answer, nor read as a question; a turn the conversation
  // decided already chose its depth, and asking again at the other would reach the same conversation
  const change = turn.stagedProposals.length > 0;
  // …and a turn the uploaded documents answered (R7b) is the documents' answer at either depth: asking again would say it again
  const rerun = done && !overview && !change && !r.conversationDecided && r.engine !== "documents" && r.engine !== "team";
  // Why the router chose this depth ("answering directly, as you asked") is the receipt's, under the answer's source —
  // never a line over the turn (the user, 2026-12-01, of the same words under the answer: "unnecessary & stupid").
  if (!r.subject && !r.downgradedFrom && !rerun) return null;
  return (
    <div className="aug-fs-xs" data-testid="turn-depth" style={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: 8, marginBottom: 6, color: "var(--t3)" }}>
      {r.subject && (
        <span data-testid="turn-subject" style={{ color: "var(--t2)" }}>
          {r.subject.said}{r.subject.carried ? "" : " · this answer did not read them"}
        </span>
      )}
      {r.downgradedFrom && <span style={{ fontStyle: "italic" }}>deep analysis needs an upgrade</span>}
      {rerun && (
        <Button variant="ghost" size="xs" onClick={() => onRerun(deep ? "quick" : "deep")} style={{ marginLeft: "auto" }}
          title={deep ? "Re-run as a quick answer" : "Re-run as a deep analysis"}>
          {deep ? "Answer quickly instead" : "Run a deep analysis instead"}
        </Button>
      )}
    </div>
  );
}

/* ── Agent badge — the user-agent receipt on a turn.
   Mirrors DepthBanner: reads turn.agent, renders nothing on plain turns. */
function AgentBadge({ turn }: { turn: ChatTurn }) {
  const a = turn.agent;
  if (!a) return null;
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 10 }}>
      <StatusChip hue="positive" icon={<Icon name="spark" size={16} />}>
        Answering as {a.name}
      </StatusChip>
      {a.docCount > 0 && (
        <span style={{ fontSize: 12, color: "var(--t3)" }}>
          {a.docCount} bound document{a.docCount === 1 ? "" : "s"}
        </span>
      )}
    </div>
  );
}

/* ── Clarify card — the ask-vs-guess prompt (Phase 3) ──
   Shown when the agent asked one targeted question instead of guessing. The user's
   reply (an option chip, a typed detail, or "answer anyway") re-asks the original
   question with skip_clarify so we don't loop. */
function ClarifyCard({ turn, onClarify, onAnswerAnyway }: {
  turn: ChatTurn;
  onClarify: (detail: string) => void;
  onAnswerAnyway: () => void;
}) {
  const c = turn.clarify;
  const [val, setVal] = useState("");
  if (!c) return null;
  const submit = () => { const v = val.trim(); if (v) { onClarify(v); setVal(""); } };
  return (
    <div style={{ marginTop: 8, padding: "12px 14px", borderRadius: "var(--r2)", background: "var(--blue1)" }}>
      <div style={{ display: "flex", alignItems: "center", gap: 7, marginBottom: c.reason ? 4 : 8 }}>
        <span style={{ color: "var(--blue5)", display: "inline-flex" }}><Icon name="chat" size={16} /></span>
        <span style={{ fontSize: 13, fontWeight: 500, color: "var(--blue5)" }}>{c.question}</span>
      </div>
      {c.reason && <p style={{ fontSize: 12, color: "var(--t3)", margin: "0 0 8px 23px" }}>{c.reason}</p>}
      {c.options.length > 0 && (
        <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginBottom: 8 }}>
          {c.options.map((o, i) => (
            <Button key={`${i}:${o}`} variant="outline" size="xs" onClick={() => onClarify(o)}
              className="h-auto flex-col items-start gap-px whitespace-normal text-left"
              style={{ fontSize: 12, fontWeight: 500, padding: "4px 10px", background: "var(--bg-1)", color: "var(--blue5)" }}>
              <span>{o}</span>
              {c.previews?.[i] && <span style={{ fontSize: 11, fontWeight: 400, color: "var(--t3)" }}>{c.previews[i]}</span>}
            </Button>
          ))}
        </div>
      )}
      <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
        <Input aria-label="Add the detail"
          value={val}
          onChange={e => setVal(e.target.value)}
          onKeyDown={e => { if (e.key === "Enter") { e.preventDefault(); submit(); } }}
          placeholder="Add the detail…"
          style={{ flex: 1 }}
        />
        <Button variant="ghost" size="xs" onClick={submit} disabled={!val.trim()}
          className="h-auto hover:bg-transparent dark:hover:bg-transparent disabled:opacity-40"
          style={{ fontSize: 12, fontWeight: 500, color: "var(--blue4)", padding: "6px 4px" }}>
          Send
        </Button>
        {c.source !== "metric_name" && <Button variant="ghost" size="xs" onClick={onAnswerAnyway} title="Answer with a best guess"
          className="h-auto font-normal hover:bg-transparent dark:hover:bg-transparent"
          style={{ fontSize: 12, color: "var(--t3)", padding: "6px 4px" }}>
          Answer anyway →
        </Button>}
      </div>
    </div>
  );
}

/* ── Escalation bar — progressive escalation (Phase 5) ──
   Shown when a quick answer was inconclusive; one click re-runs the question as a
   deep analysis (auto + transparency — the agent offers, the user decides). */
function EscalateBar({ turn, onEscalate }: { turn: ChatTurn; onEscalate: () => void }) {
  const e = turn.escalate;
  if (!e || turn.status === "loading") return null;
  return (
    <div style={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: 8, marginTop: 8,
                  padding: "8px 12px", borderRadius: "var(--r2)", background: "var(--vio1)" }}>
      <span style={{ color: "var(--vio5)", display: "inline-flex" }}><Icon name="spark" size={16} /></span>
      <span style={{ fontSize: 12, color: "var(--t2)", flex: 1, minWidth: 180 }}>{e.reason}</span>
      <Button
        variant="ghost"
        size="xs"
        onClick={onEscalate}
        className="hover:bg-transparent dark:hover:bg-transparent"
        style={{ fontSize: 12, fontWeight: 500, color: "var(--vio5)" }}
      >
        Investigate this →
      </Button>
    </div>
  );
}

//: The `?chat=` id may be adopted exactly once per page load.
//
// A browser RELOAD and the "New conversation" button both remount this component — the
// button resets it by bumping a React key — so mounting is not enough to tell them
// apart, and a component that resumed on every mount would make "New conversation" reopen
// the conversation the user just dismissed. A page load happens once; a reset can happen
// all afternoon. Module scope is exactly that lifetime.
let _urlSessionUnclaimed = true;
// …except that the panel the address opened may be mounted again while the page is still loading — a canvas mounts its
// conversation, the shell settles, and it mounts it again — and that second mount found the address already claimed: it
// started a fresh conversation and dropped `?chat=`. A reload while an answer was running lost the conversation it was
// running in (the user, 2026-11-30). Until the person first clicks or types, a mount of the SAME panel while the address
// still names the same conversation adopts it again; after that the address is adopted once, as before, so "New
// conversation" — a click — starts afresh.
let _claimed: { address: string; session: string } | null = null;
let _touched = false;
if (typeof window !== "undefined") {
  const touched = () => { _touched = true; };
  window.addEventListener("pointerdown", touched, { capture: true, once: true });
  window.addEventListener("keydown", touched, { capture: true, once: true });
}

/** Whether the page's address opens the screen this panel lives on, so its `?chat=` is this panel's conversation.
 *  `main` is the Ask screen's own conversation: every address but a canvas's. `canvas:<id>` is that canvas's chat. A panel
 *  named by neither (a page that is all conversation) owns whatever address it is on. */
export function addressIsMine(params: URLSearchParams, address?: string): boolean {
  if (!address) return true;
  const onCanvas = params.get("tab") === "canvas-workspace";
  if (address === "main") return !onCanvas;
  return onCanvas && `canvas:${params.get("canvas") ?? ""}` === address;
}

/** The `?chat=` this panel adopts, at most once per page load and only by the panel whose screen the address opens: the
 *  Ask screen's panel stays mounted behind a canvas and, mounted first, took a canvas's conversation on every reload. */
export function claimChatAddress(params: URLSearchParams, address?: string): string | null {
  if (!addressIsMine(params, address)) return null;
  const session = params.get("chat");
  if (_urlSessionUnclaimed) {
    _urlSessionUnclaimed = false;
    if (session) _claimed = { address: address ?? "", session };
    return session;
  }
  if (!_touched && session && _claimed && _claimed.address === (address ?? "") && _claimed.session === session) return session;
  return null;
}

/** A question asked from OUTSIDE a conversation — Home's box, ⌘K, a run's "Ask again" — starts a conversation of its
 *  own. The address may still name the last one (`?chat=` stays while the person is on another page), and a
 *  conversation mounting for the first time since the page loaded adopts what the address names — so the new question
 *  was appended to a conversation nobody had open (the 2026-12-08 audit). The asker forgets it first. */
export function dropChatFromAddress(): void {
  if (typeof window === "undefined") return;
  _urlSessionUnclaimed = false;
  _claimed = null;
  const params = new URLSearchParams(window.location.search);
  if (!params.has("chat")) return;
  params.delete("chat");
  const qs = params.toString();
  window.history.replaceState(null, "", `${window.location.pathname}${qs ? `?${qs}` : ""}`);
}


// ── Agent landing block ───────────────────────────────────────────────────────

/**
 * The Canvas workspace greets you with what that canvas IS — a mark, its name, its
 * description, what it can do. Arriving from Agent Ops ▸ an agent ▸ Chat gave the
 * generic "Ask your data anything" instead, so the one screen that knows exactly who
 * you are about to talk to was the one screen that would not say. Same shape as
 * `CapabilitiesBlock`, because it is the same promise about a different subject.
 *
 * Capabilities are DERIVED from the agent's own record — its scope, its documents, its
 * grants — never written as flattering copy. A grant in particular is stated as what
 * it is: this agent may PROPOSE those actions, and never executes one.
 */
function AgentLandingBlock({ agent, connectionName }: { agent: UserAgent; connectionName?: string }) {
  // The agent's OWN connection, not the chat's. Naming the chat's connection beside the
  // agent's schema produced "spotify · thelook" — two halves of two different scopes
  // presented as one.
  const scope = agent.schema_scope
    ? `${connectionName ? `${connectionName} · ` : ""}${agent.schema_scope}`
    : connectionName ?? "this connection";
  const caps: string[] = [`Answers over ${scope}`];
  if (agent.doc_ids.length) {
    caps.push(`Reads ${agent.doc_ids.length} document${agent.doc_ids.length === 1 ? "" : "s"} you gave it`);
  }
  if (agent.pack_ids.length) {
    caps.push(`Carries ${agent.pack_ids.length} knowledge pack${agent.pack_ids.length === 1 ? "" : "s"}`);
  }
  // the one conversation has no Quick/Agent picker: it decides how far to go, and /agent goes deep (2026-11-27)
  caps.push("Answers a figure straight away and goes in depth when a question needs it; type /agent to always go deep");
  if (agent.tool_grants.length) {
    caps.push(`May PROPOSE ${agent.tool_grants.length} action${agent.tool_grants.length === 1 ? "" : "s"} — proposing is not doing; you approve each one`);
  }

  // The instructions are the closest thing an agent has to a description. Its first
  // paragraph is the part written for a reader; the rest is prompt scaffolding.
  const description = (agent.instructions || "").split(/\n\s*\n/)[0].trim();

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12, textAlign: "left", marginBottom: 4 }}
      data-testid="agent-landing">
      <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
        <div style={{
          width: 44, height: 44, borderRadius: "var(--r2)", flexShrink: 0,
          display: "flex", alignItems: "center", justifyContent: "center",
          background: "color-mix(in srgb, var(--grn3) 14%, transparent)",
        }}>
          <Icon name="spark" size={22} />
        </div>
        <div className="aug-fs-h1" style={{ fontWeight: 700, color: "var(--t1)" }}>{agent.name}</div>
      </div>

      {description && (
        <p className="aug-fs-ui" style={{ color: "var(--t2)", lineHeight: 1.55, margin: 0 }}>{description}</p>
      )}

      <div>
        <div className="aug-fs-xs" style={{ fontWeight: 600, color: "var(--t2)", marginBottom: 7 }}>Capabilities</div>
        <ul style={{ margin: 0, padding: 0, listStyle: "none", display: "flex", flexDirection: "column", gap: 6 }}>
          {caps.map(c => (
            <li key={c} className="aug-fs-ui" style={{ display: "flex", alignItems: "flex-start", gap: 8, color: "var(--t2)", lineHeight: 1.5 }}>
              <span style={{ width: 4, height: 4, borderRadius: "50%", background: "var(--t4)", marginTop: 7, flexShrink: 0 }} />
              {c}
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}

const ForecastEntry = lazy(() => import("@/components/aiFactory/ForecastEntry").then(m => ({ default: m.ForecastEntry })));
const RelatedReviews = lazy(() => import("@/components/catalog/Fabric").then(m => ({ default: m.RelatedReviews })));
const ReviewDialog = lazy(() => import("@/components/catalog/Fabric").then(m => ({ default: m.ReviewDialog })));

/** Interactive turns and automatic answer checks use the same session,
 * surface and reconnect rules. Only a restored thread can have a stream. */
export function usePanelConversation({
  connectionId, sessionId, resumeId, canvasId, beside, preferences, onData,
}: Pick<UsePramanyxChatOptions, "connectionId" | "sessionId" | "onData"> & {
  resumeId?: string | null;
  canvasId?: string | null;
  beside?: boolean;
  preferences?: Record<string, unknown>;
}) {
  return usePramanyxChat({
    connectionId, sessionId, onData,
    resume: sessionId === resumeId,
    body: {
      ...(canvasId ? { canvas_id: canvasId } : {}),
      ...(beside ? { surface: "ask_panel" } : {}),
      ...(preferences ? { answer_preferences: preferences } : {}),
    },
  });
}

export function ChatPanel(props: Props) {
  const { ready, allows, scope } = useExperience();
  if (!ready) return null;
  if (!allows("chat") || (props.canvasId && !allows("canvases")) || (props.initialAgentId && !allows("agentic-ops"))) {
    return <p className="aug-fs-sm p-3" style={{ color: "var(--t3)" }}>This conversation is unavailable in your profile.</p>;
  }
  const key = JSON.stringify([scope, props.connectionId, props.canvasId, allows("agentic-ops"), allows("semantic")]);
  // Standalone Coworker is outside the platform shell. Use its Inspector, scoped
  // to the active conversation, while leaving embedded Ask panels in their host.
  return props.coworkerSubmit
    ? <InspectorProvider key={key} pageKey={key}><Conversation {...props} /></InspectorProvider>
    : <Conversation key={JSON.stringify([scope, props.canvasId, allows("agentic-ops"), allows("semantic")])} {...props} />;
}

function Conversation({ startPage, connectionId, canvasId, quickReads, restoreSessionId, initialMessages, initialQuestion, initialMode, coworkerSubmit, initialInsightId, capabilities, initialAgentId, beside = false, differentPageSource, address, harness = true, oneConversation = true, onSession, onLocalWork, onNew, takesQueued = false }: Props) {
  // Read during the first render, into a ref, because both this component and page.tsx's
  // URL-sync effect rewrite the query string — whichever ran first would erase the id
  // before the restore below could read it. A ref initializer is safe here specifically
  // because this value is never rendered: what made the nav mismatch in #290 was
  // URL-seeded state that the server had no way to agree with, and a ref has no server
  // rendering to disagree with.
  const resumeIdRef = useRef<string | null>(null);
  if (resumeIdRef.current === null && typeof window !== "undefined") {
    const fromUrl = beside ? null : claimChatAddress(new URLSearchParams(window.location.search), address);
    resumeIdRef.current = restoreSessionId || fromUrl || "";
  }
  const resumeId = resumeIdRef.current || null;

  // The conversation's identity. A resumed thread adopts its own id (reading a
  // session back and continuing it are the same act); "Clear" mints a fresh one,
  // which rebuilds the Chat instance and with it an empty message list.
  const [sessionId, setSessionId] = useState<string>(() => resumeId || newSessionId());
  // Whether the conversation's earlier turns are on screen yet: a thread read back from the server replaces what the panel
  // holds, so a question queued from outside waits for it (2026-12-10: a chart's question, sent the moment the panel
  // mounted on an earlier conversation, was wiped from the screen by that conversation's turns landing a beat later).
  const [threadRead, setThreadRead] = useState(() => !resumeId);

  const experience = useExperience();
  const { profile, allows, scope } = experience;
  const access = useMemo(() => searchVisibility(experience), [experience]);
  const [override, choose] = useState<{ key: string; value: string }>();
  const [reviewId,setReviewId] = useState("");
  const [reviewKey, setReviewKey] = useState("");
  const preferenceKey = JSON.stringify([scope, profile.id, profile.revision, sessionId]);
  const choice = override?.key === preferenceKey ? override.value : "";
  const perspective = (choice === "neutral" ? "" : choice || profile.perspective).trim().slice(0, 240);
  const focus = choice ? [] : profile.focus.map(s => s.trim().slice(0, 80)).filter(Boolean).slice(0, 8);
  const preferences = perspective || focus.length ? { perspective, focus } : undefined;

  // Debug event log — ring buffer, never triggers re-render; read on demand.
  const eventLogRef = useRef<DebugEvent[]>([]);

  // Wall-clock per turn, keyed by the turn's USER message id. The SDK message
  // carries no clock, so the surface that watches the stream measures it — the
  // "Completed in …" line and the arrival-fade both read from here. STATE, not a
  // ref: the projection reads it during render, and a ref written after the
  // stream settles would leave "Completed in" invisible until an unrelated
  // re-render. Restored turns are absent (inert), as the old restore left them.
  const [timings, setTimings] = useState<Map<string, { startedAt: number; elapsedMs: number | null }>>(new Map());

  const {
    messages, sendMessage: sdkSend, setMessages, stop: sdkStop, status, error, clearError,
  } = usePanelConversation({
    connectionId, sessionId, resumeId, canvasId, beside, preferences,
    onData: useCallback((part: { type: string; data: unknown }) => {
      const payload = part.data;
      eventLogRef.current = [...eventLogRef.current.slice(-(MAX_LOG - 1)), {
        ts: Date.now(),
        type: part.type.slice("data-".length),
        summary: JSON.stringify(payload ?? {}).slice(0, 80),
        payload,
      }];
    }, []),
  });

  // When this panel last sent a turn (0: none since that turn's clock started) — the clock below starts only for a turn
  // the panel sent, never for a stream it joined.
  const sentAtRef = useRef(0);
  const sendMessage = useCallback((...args: Parameters<typeof sdkSend>) => {
    sentAtRef.current = Date.now();
    return sdkSend(...args);
  }, [sdkSend]);

  const busy = status === "submitted" || status === "streaming";
  // read by the reload's restore (below), which runs in timers: whether a reattached stream is still delivering
  const busyRef = useRef(busy);
  useEffect(() => { busyRef.current = busy; }, [busy]);

  // ── who is in this conversation (group conversations, 2026-11-17) ──────────
  // Read again as the conversation grows: its first question makes it the asker's. In a conversation more than one
  // person is in, each question says who asked it, and what the others ask arrives while it is open and quiet.
  const [people, setPeople] = useState<People | null>(null);
  useEffect(() => {
    const read = new AbortController();
    readThreadPeople(sessionId, read.signal).then((p) => { if (!read.signal.aborted) setPeople(p); })
      .catch(() => { if (!read.signal.aborted) setPeople(null); });
    return () => read.abort();
  }, [sessionId, messages.length]);
  const shared = isShared(people);
  const messageCount = useRef(0);
  messageCount.current = messages.length;
  useEffect(() => {
    if (!shared || busy) return;
    const read = new AbortController();
    let loading = false;
    const look = window.setInterval(() => {
      if (loading) return;
      loading = true;
      fetch(`${getApiBase()}/chat-sessions/${encodeURIComponent(sessionId)}/messages`, { signal: read.signal })
        .then((r) => (r.ok ? r.json() : null))
        .then((msgs: PramanyxUIMessage[] | null) => {
          if (!read.signal.aborted && Array.isArray(msgs) && msgs.length !== messageCount.current) setMessages(msgs);
        })
        .catch(() => {})
        .finally(() => { loading = false; });
    }, 5_000);
    return () => { window.clearInterval(look); read.abort(); };
  }, [shared, busy, sessionId, setMessages]);

  // ── messages → turns: the projection that replaced the reducer ─────────────
  // `projectThread` is pure, so this is a derivation, not a second store.
  const turns = useMemo(() => projectThread(messages, {
    streaming: busy,
    transportError: status === "error" ? (error?.message ?? "The turn failed.") : null,
    timingFor: (id) => timings.get(id),
  }), [messages, busy, status, error, timings]);

  // FL-1b — the still-loading turn, for the job cancel below (a deep run is a
  // kernel job; the SDK abort stops the watching, not the work — see
  // `cancelActiveDeepRun`). Ref, not state: read at event time.
  const activeTurnRef = useRef<ChatTurn | null>(null);
  useEffect(() => {
    const last = turns[turns.length - 1]?.turn;
    activeTurnRef.current = last && last.status === "loading" ? last : null;
  }, [turns]);
  const cancelActiveRun = useCallback(() => {
    cancelActiveDeepRun(activeTurnRef.current);
  }, []);

  // Wall-clock bookkeeping: stamp a turn this panel SENT when its stream opens, freeze it when the stream settles.
  // Mirrors the reducer's ASK / finish() pair. A stream the panel joined (a reload, a page that reattached to a run under
  // way) gets no clock of its own: it would time the replay, not the run (2026-12-10: "Completed in 177ms" over
  // "Answered at the time limit (170 s of 120 s)"); the run's own time arrives with its answer (`took_ms`).
  useEffect(() => {
    const last = turns[turns.length - 1];
    if (!last) return;
    const t = timings.get(last.userMsg.id);
    if (busy && !t && sentAtRef.current) {
      const startedAt = sentAtRef.current;
      sentAtRef.current = 0;
      setTimings((prev) => new Map(prev).set(last.userMsg.id, { startedAt, elapsedMs: null }));
    } else if (!busy && t && t.elapsedMs == null) {
      setTimings((prev) => new Map(prev).set(last.userMsg.id, { ...t, elapsedMs: Date.now() - t.startedAt }));
    }
  }, [busy, turns, timings]);

  const [input, setInput]           = useState("");
  // the Ask panel beside a page sends every question to the conversation, which decides how far to go
  // The one coworker's conversation (2026-11-20): the Ask panel beside the work, and a Data Canvas — its page and an
  // opened canvas, scoped to the canvas's tables. One composer with no Quick/Agent picker (/agent goes deep), the same
  // abilities and one Allow rule, staged cards, Keep going, plans and helpers.
  const inPanel = harness && (beside || oneConversation);
  const [mode, setMode]             = useState<ChatMode>(inPanel ? "ask" : "investigate");
  // The one conversation has no Quick/Agent picker, so its plain question is not forced quick: the router reads it (an
  // open question or a why goes deep, a figure quick) and `/agent` alone forces deep (2026-11-27: every question typed in
  // the Ask panel or a Data Canvas was pinned quick, and an open one never reached the analyst).
  const quickOnce = useRef(false);            // `/quick` answers the next question quickly, then the router reads again
  // User-defined agents: the roster + the picked persona.
  const [agents, setAgents]         = useState<UserAgent[]>([]);
  const [agentId, setAgentId]       = useState<string>(initialAgentId ?? "");
  useEffect(() => {
    if (!agentId) return;
    const read = new AbortController();
    listUserAgents(read.signal).then(rows => { if (!read.signal.aborted) setAgents(rows); }).catch(() => {});
    return () => read.abort();
  }, [agentId]);
  /** The agent this chat is aimed at, if any — drives the landing block. */
  const activeAgent = useMemo(
    () => agents.find(a => a.id === agentId) ?? null, [agents, agentId]);
  // Named for the AGENT's connection when there is one — that is the warehouse it
  // answers over, and it need not be the one this chat happens to be pointed at.
  const [connNames, setConnNames] = useState<Record<string, string>>({});
  useEffect(() => {
    const read = new AbortController();
    getConnections(read.signal)
      .then(cs => { if (!read.signal.aborted) setConnNames(Object.fromEntries(cs.map(c => [c.id, c.name]))); })
      .catch(() => { if (!read.signal.aborted) setConnNames({}); });
    return () => read.abort();
  }, []);
  const agentConnectionName = activeAgent
    ? connNames[activeAgent.connection_id] ?? connNames[connectionId]
    : undefined;
  const [starters, setStarters]     = useState<Starter[]>(FALLBACK_STARTERS);
  const [loadingStarters, setLoadingStarters] = useState(false);
  /** Why the model's suggested questions are missing (no model key, a failed call) — said
   *  under the starters rather than leaving a shorter list to look complete. */
  const [suggestionsMissing, setSuggestionsMissing] = useState("");
  const [showDebug, setShowDebug]   = useState(false);

  const narrowSource = useNarrowScreen();
  const {inspect, close, closeAll} = useInspector();
  const [sourcePanel, setSourcePanel] = useState<SourcePanelData | null>(null);
  // Embedded Ask retains its own overlay inside the parent page.
  const [sourcePage, setSourcePage] = useState<AnswerSource | null>(null);
  useEffect(() => {
    setSourcePanel(null);
    setSourcePage(null);
    if (coworkerSubmit) closeAll();
  }, [connectionId, sessionId, coworkerSubmit, closeAll]);
  const [attachedFile, setAttachedFile] = useState<File | null>(null);
  const localWork = busy || !!input || !!attachedFile;
  useEffect(() => {
    onLocalWork?.(localWork);
    return () => onLocalWork?.(false);
  }, [onLocalWork, localWork]);
  // CA-5 — attachments land NOW, not at send: a file whose upload is deferred to the
  // next question can fail silently after the question has already gone. `pending` is
  // the in-flight name; `results` are the outcomes, each of which must be rendered.
  const [uploading, setUploading] = useState<string | null>(null);
  const [uploads, setUploads] = useState<AttachmentResult[]>([]);
  const [dragging, setDragging] = useState(false);
  const turnTopRefs             = useRef<Map<string, HTMLElement>>(new Map());
  const textareaRef             = useRef<HTMLTextAreaElement>(null);
  const restoreComposer = useRef(false);
  const wasStreamingRef         = useRef(false);

  // ── Keyboard shortcut: ⌘⇧L toggles debug log ──────────────────────────────
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.shiftKey && e.key === "L") {
        e.preventDefault();
        setShowDebug(v => !v);
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, []);

  // The connection this conversation is on. Moving to ANOTHER connection starts a new conversation; mounting does
  // not — the session `useState` minted above is already new. Minting a second one on mount replaced the conversation
  // a beat after an injected question (the Briefing's Open in Ask) had been sent into the first: the run started and the
  // screen showed an empty conversation (2026-10-11). A connection arriving late ("" → an id) is not a move either.
  const onConnectionRef = useRef(connectionId);
  useEffect(() => {
    const moved = !!onConnectionRef.current && onConnectionRef.current !== connectionId;
    onConnectionRef.current = connectionId;
    // `resumeId`, not `restoreSessionId`: a reload resuming from `?chat=` must not be
    // cleared out from under the restore that is about to run.
    //
    // Dropping the id belongs HERE, to the reset, and nowhere else. Keying it off "the
    // turn list is empty" looked equivalent and is not: a resumed conversation is also
    // empty for as long as its fetch is in flight, so that version deleted the id a beat
    // before the turns arrived — and the id is the only handle the conversation has.
    if (!resumeId) {
      if (moved) setSessionId(newSessionId()); // a fresh Chat instance — the conversation resets with it
      const params = new URLSearchParams(window.location.search);
      // only the panel the address opens may drop its conversation: a panel mounted behind it must leave it be
      if (!beside && params.has("chat") && addressIsMine(params, address)) {
        params.delete("chat");
        const qs = params.toString();
        window.history.replaceState(null, "", `${window.location.pathname}${qs ? `?${qs}` : ""}`);
      }
    }
    setStarters(FALLBACK_STARTERS);
    // No connection yet — ask the backend nothing. `selectedConn` is DERIVED and reads
    // "" for as long as the workspace clamp is fail-closed (and again whenever the
    // active connection is deleted), and this panel is mounted on every tab, so that
    // window used to spend two requests on a connection with no id on every single
    // load. The prewarm is the one that draws blood: an empty path segment makes
    // Vercel's EDGE answer `/connections//prewarm` with a 308 before the request ever
    // reaches the app, an edge redirect carries no Access-Control-Allow-Origin, so the
    // browser blocks it and the UI paints "Failed to fetch" — an error belonging to a
    // request that should never have been made, sitting on top of whatever the user
    // was actually doing. Settle on the fallback starters instead of a spinner: with
    // no connections at all this state is the destination, not a way station. The
    // effect re-runs the moment a real id arrives.
    if (!connectionId) {
      setLoadingStarters(false);
      return;
    }
    setLoadingStarters(true);
    setSuggestionsMissing("");
    const controller = new AbortController();
    const { signal } = controller;
    // A mount immediately cleaned up (including Strict Mode's probe) should
    // never start an expensive remote connector or publish stale starters.
    queueMicrotask(() => {
      if (signal.aborted) return;
      // R5 — composer-open prewarm (a preload): warm the profile
      // cache + entity-value samples before the first question. Fire-and-forget; the
      // backend job is supervised, idempotent, and Curator-governance-gated.
      fetch(`${getApiBase()}/connections/${encodeURIComponent(connectionId)}/prewarm`, { method: "POST", signal })
        .catch(() => {});
      fetch(`${getApiBase()}/suggestions?connection_id=${encodeURIComponent(connectionId)}`, { signal })
        .then(r => r.json())
        .then(data => {
          if (signal.aborted) return;
          setSuggestionsMissing(typeof data.unavailable === "string" ? data.unavailable : "");
          const suggestions: Starter[] = (data.suggestions ?? []).map((s: { text: string; mode: string }) => ({
            text: s.text,
            mode: (s.mode === "investigate" ? "investigate" : "ask") as "ask" | "investigate",
          }));
          // R13 — named research-starter playbooks: lead the
          // grid, styled as deep chips, carrying their declared route + purpose tag.
          const library: Starter[] = (data.starters ?? []).map((s: { text: string; mode: string; purpose?: string; title?: string; source?: string }) => ({
            text: s.text,
            mode: "investigate" as const,
            requestMode: (s.mode === "explore" ? "explore" : "investigate") as "investigate" | "explore",
            purpose: s.purpose,
            // a named starter's question is a brief of several lines; it is listed by its title (a curated one's title
            // is its table's name, so it is listed by its question)
            label: s.source === "curated" ? undefined : s.title || undefined,
          }));
          const merged = [...library, ...suggestions].slice(0, 9);
          if (merged.length > 0) setStarters(merged);
        })
        .catch(() => {})
        .finally(() => { if (!signal.aborted) setLoadingStarters(false); });
    });
    return () => controller.abort();
  }, [connectionId]); // eslint-disable-line react-hooks/exhaustive-deps

  // A past run opened here (`initialMessages`): drawn at once, as a restored thread is.
  useEffect(() => {
    if (!resumeId && initialMessages?.length) setMessages(initialMessages);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!resumeId) return;
    let cancelled = false;

    // "Is this chat still generating?" — the reconnect half of P5.2, and the reason this
    // is a retry rather than a fetch. A reload does not find a settled conversation: it
    // CAUSES the turn it interrupted to settle. The client goes away, the backend notices
    // at its next cancellation checkpoint, and only then writes the partial. Ask once and
    // you race that write and lose — the session reads empty a beat before its last turn
    // exists. Measured: the row landed, and the single-shot version had already given up.
    //
    // Bounded and silent. It gives up after ~12s rather than polling forever, and an
    // empty session (a stale or shared link) simply stays empty — the same outcome as
    // before, reached a few seconds later.
    //
    // CA-1: the endpoint returns `UIMessage[]` — the same shape the stream
    // accumulates — so restoring a thread IS `setMessages`. The 40-field manual
    // turn literal this used to build is gone; `projectTurn` derives the turn
    // from the same parts either way.
    // A turn still under way (2026-11-30: a reload mid-answer lost the question): the server says which, and its question
    // goes on screen while the reattached stream finishes the answer; the thread is read again until the turn is filed —
    // every 3 s, for as long as the server says it is running (bounded at 15 minutes).
    let running = false;
    let afterEnd = 3;
    const restore = new AbortController();
    const readThread = async (part: "messages" | "running") => {
      const scope = canvasId ? "?canvas_id=" + encodeURIComponent(canvasId) : "";
      const id = encodeURIComponent(resumeId);
      const response = await fetch(part === "messages"
        ? `${getApiBase()}/chat-sessions/${id}/messages${scope}`
        : `${getApiBase()}/chat-sessions/${id}/running${scope}`, { signal: restore.signal });
      if (!cancelled && response.status === 409) {
        cancelled = true;
        dropChatFromAddress();
        setSessionId(newSessionId());
        setThreadRead(true);
        toast.info("Opened a new conversation. The saved thread belongs to another canvas.");
      }
      return response.ok ? response.json() : null;
    };
    const showRunning = () =>
      readThread("running")
        .then((got: { question?: string } | null) => {
          running = !!got?.question;
          if (cancelled || !got?.question) return;
          const asked: PramanyxUIMessage = { id: `asked-${resumeId}`, role: "user", parts: [{ type: "text", text: got.question }] } as PramanyxUIMessage;
          setMessages(prev => (prev.some(m => m.role === "user") ? prev : [asked, ...prev]));
        })
        .catch(() => { running = false; });
    const attempt = (tries: number, waited = 0) => {
      readThread("messages")
        .then(async (msgs: PramanyxUIMessage[]) => {
          if (cancelled) return;
          if (!Array.isArray(msgs) || !msgs.length) {
            if (waited === 0) await showRunning();
            if (cancelled) return;
            // nothing to show and nothing running: an empty thread is read, and a queued question may go now
            if (waited === 0 && !running) setThreadRead(true);
            if (tries > 0) setTimeout(() => { if (!cancelled) attempt(tries - 1, waited + 1500); }, 1500);
            else if ((running || afterEnd-- > 0) && waited < 15 * 60_000) {
              // a few more reads once it ends: the thread is filed a beat after the server stops calling it running
              setTimeout(() => { if (!cancelled) { void showRunning(); attempt(0, waited + 3000); } }, 3000);
            } else setThreadRead(true);
            return;
          }
          // The thread is filed while a reattached stream may still be delivering its last frames: shown now, the stream's
          // copy lands after it as a second turn ("(resumed conversation)", seen 2026-11-30). Shown once it has ended.
          if (busyRef.current && waited < 15 * 60_000) {
            setTimeout(() => { if (!cancelled) attempt(0, waited + 1000); }, 1000);
            return;
          }
          setMessages(msgs);
          setThreadRead(true);
        })
        .catch(() => { if (!cancelled) setThreadRead(true); });
    };
    attempt(8);
    return () => { cancelled = true; restore.abort(); };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [resumeId]); // eslint-disable-line react-hooks/exhaustive-deps

  // ── The actions (the reducer hook's verbs, on the SDK's transport) ──────────

  /** Per-turn options, exactly the reducer path's `ask` opts. */
  interface AskOpts {
    skipCache?: boolean; schema?: string | null; insightId?: string;
    seedSql?: string | null; seedContext?: string; deep?: boolean;
    depth?: "quick" | "deep"; skipClarify?: boolean; clarifyReading?: string;
    clarifySubject?: string; clarifySource?: string;
    /** "Answer anyway": the clarifying question left unanswered and the readings it offered — kept on the receipt. */
    clarifyAsked?: string; clarifyOptions?: string[];
    requestMode?: "investigate" | "explore"; purpose?: string;
    /** Keep going (2026-11-20): the steps the turn before took, for the conversation to continue from. */
    keepGoing?: string;
  }

  // Arc FA-2 — what a dashboard handed over as the question's subject
  const handed = useAskSubject();
  // a subject chosen on another connection is not this conversation's to send
  // The Ask panel also asks about what the page on screen shows, unless a person chose something else or took it off.
  const onPage = usePageSubject();
  const [droppedPage, setDroppedPage] = useState("");
  const pageHere = harness && onPage && onPage.connectionId === connectionId && subjectKey(onPage) !== droppedPage ? onPage : null;
  const candidate = (handed && handed.connectionId === connectionId ? handed : null) ?? pageHere;
  const subject = candidate && allows({
    sheet: "spreadsheets", dashboard: "dashboards", set: "dashboards", objects: "ontology", segment: "ontology",
    edition: "intelligence", editionPart: "intelligence", table: "catalog", query: "builder",
    focus: candidate.kind === "focus" && candidate.focus.kind === "metric" ? "semantic" : "agentic-ops",
  }[candidate.kind]) ? candidate : null;
  // Beside a sheet (Stage 1, 2026-11-19: the sheet's own chat folds in): its doors while it is on screen, the proposals
  // asked for here, and which turns were asked about it
  const sheetHere = subject?.kind === "sheet" ? subject : null;
  const sheetDoors = useSheetDoors(sheetHere?.id);
  // on the Spreadsheets home (2026-11-20, its "In the chat"): a file dropped or attached becomes a proposal for a new sheet,
  // and the sheet made opens there
  const homeDoors = useSheetsHome();
  const sheetsHome = allows("spreadsheets") && !sheetHere && !subject && homeDoors ? homeDoors : null;
  const makesSheets = !!sheetHere || !!sheetsHome;
  const entryDoors = useMemo(() => sheetDoors
    ?? (sheetsHome ? { applied: () => {}, openView: () => {}, openSheet: sheetsHome.openSheet } : null), [sheetDoors, sheetsHome]);
  const sheetAssist = useSheetEntries(sheetHere?.id ?? null);
  const [sheetAsked, setSheetAsked] = useState<ReadonlySet<number>>(() => new Set());

  // Reference the user's instructions only. Never put another source's rows into chat memory.
  const priorReview = useMemo(() => {
    const goals: string[] = [];
    for (let i = turns.length - 1; i >= 0; i--) {
      const t = turns[i].turn;
      if (t.status !== "done" || t.route?.engine !== "team" || t.columns[3] !== "Source") return "";
      goals.unshift(t.question);
      if (!continuesReview(t.question)) return goals.join("\nThen: ");
      if (goals.length >= 4) break;
    }
    return "";
  }, [turns]);

  const sendQuestion = useCallback((question: string, m: RouteMode = "investigate", opts: AskOpts = {}, interactive = false) => {
    const choice = interactive && isPlainSend(opts) ? workRoute(question, !!priorReview) : null;
    const automatic = inPanel && m !== DEEP_ANALYSIS_MODE && !quickOnce.current && !opts.depth && !agentId && !subject && !sheetHere;
    const workMode = choice?.route === "teams" ? "teams" : automatic && choice?.route === "candidate" ? "candidate" : undefined;
    if (choice?.explicit && choice.question) question = choice.question;
    if (choice?.route === "quick") { m = "ask"; quickOnce.current = true; }
    if (choice?.route === "agent" || (automatic && choice?.route === DEEP_ANALYSIS_MODE)) m = DEEP_ANALYSIS_MODE;
    if (workMode) m = "auto";
    const agentMode = choice && m === DEEP_ANALYSIS_MODE && !agentId && !subject && !sheetHere ? "agent" : undefined;
    // An interrupt — the user sent this while a turn was still streaming. The SDK
    // abort settles the outgoing turn with whatever it produced (the projection
    // reads a non-streaming message as done), and the new send is its own turn.
    // FL-1b: the abort alone no longer stops a deep run (it is a kernel job) —
    // cancel it too, or the superseded run keeps spending server-side.
    if (busy) { cancelActiveRun(); sdkStop(); }
    if (status === "error") clearError();
    // The turn's initial mode drives the loading UI until the router's `route`
    // receipt corrects it; a starter's requestMode always routes deep.
    const initialMode: "ask" | "investigate" = m === "investigate" || opts.requestMode ? "investigate" : "ask";
    // PENDING item 15 — Quick and Agent go through `/ask` (the conversation agent and its
    // ontology tools).
    // Arc FA-2 — a plain question with a subject goes through `/ask`, the one door that reads one: Quick at quick
    // depth, Agent at deep, as the buttons reach it; a send carrying more than a question keeps its own door.
    const about = subject && isPlainSend(opts) ? subject : null;
    const qd: "auto" | "quick" = inPanel && !quickOnce.current ? "auto" : "quick";
    quickOnce.current = false;
    const door = about
      ? { mode: "auto" as const, depth: opts.depth ?? (m === "ask" ? qd : m === "auto" ? "auto" as const : "deep" as const) }
      : doorFor(m, opts.depth ?? "auto", isPlainSend(opts), qd);
    void sendMessage(
      { text: question, metadata: { mode: initialMode } },
      { body: {
        mode: door.mode,
        depth: door.depth,
        ...(workMode || agentMode ? {work_mode: workMode || agentMode} : {}),
        ...(workMode === "candidate" && priorReview && continuesReview(question) ? { work_context: priorReview } : {}),
        schema: opts.schema ?? null,
        agent_id: agentId || null,
        skip_clarify: opts.skipClarify ?? false,
        clarify_reading: opts.clarifyReading ?? "",
        clarify_subject: opts.clarifySubject ?? "",
        clarify_source: opts.clarifySource ?? "",
        clarify_asked: opts.clarifyAsked ?? "",
        clarify_options: opts.clarifyOptions ?? [],
        insight_id: opts.insightId ?? null,
        deep: opts.deep ?? false,
        seed_sql: opts.seedSql ?? null,
        seed_context: opts.seedContext ?? "",
        skip_cache: opts.skipCache ?? false,
        request_mode: opts.requestMode ?? null,
        purpose: opts.purpose ?? "",
        ...(opts.keepGoing ? { keep_going: opts.keepGoing.slice(0, 3900) } : {}),
        ...(about ? subjectBody(about) : {}),
      } },
    );
  }, [busy, status, sdkStop, cancelActiveRun, clearError, sendMessage, agentId, subject, inPanel, sheetHere, priorReview]);

  // Ask again keeps the current depth and page subject, and requests a fresh answer.
  const askAgain = useCallback((question: string) => {
    if (busy) sdkStop();
    const qd = inPanel ? "auto" as const : "quick" as const;
    const door = subject ? { mode: "auto" as const, depth: mode === "ask" ? qd : "deep" as const } : doorFor(mode, "auto", true, qd);
    void sendMessage({ text: question, metadata: { mode } }, { body: {
      mode: door.mode, depth: door.depth, agent_id: agentId || null, purpose: "ask_again",
      ...(subject ? subjectBody(subject) : {}),
    } });
  }, [busy, sdkStop, sendMessage, mode, subject, agentId, inPanel]);

  const stop = useCallback(() => { cancelActiveRun(); sdkStop(); }, [cancelActiveRun, sdkStop]);

  const clear = useCallback(() => {
    cancelActiveRun();
    sdkStop();
    setTimings(new Map());
    eventLogRef.current = [];
    setSessionId(newSessionId()); // a fresh Chat instance — empty conversation, new session row
  }, [sdkStop]);

  // ── The conversation's id lives in the URL, so a reload resumes it ──────────
  // Written once the conversation has something worth coming back to, and removed when it
  // does not, so a stale id can never outlive the turns it names — reload after "New
  // conversation" would otherwise reopen exactly what was just dismissed.
  //
  // `replaceState`, never `pushState`: continuing a conversation is not a navigation, and
  // a history entry per turn would make Back walk the conversation instead of leaving the
  // screen. Only the `chat` key is touched, and the rest of the query string is read fresh
  // each time, so this and page.tsx's tab/conn/layer sync can both write without either
  // erasing the other's keys.
  useEffect(() => {
    if (typeof window === "undefined" || beside) return;
    if (!messages.length) return;   // see below: emptiness is not a reason to forget
    // a past run drawn as its own turn is no stored conversation: the address names the run (`pastRun.runInAddress`)
    // until a question is asked after it — then this conversation is the one to come back to
    if (initialMessages?.length && messages.length <= initialMessages.length) return;
    const params = new URLSearchParams(window.location.search);
    // a panel behind another screen keeps its conversation out of that screen's address
    if (params.get("chat") === sessionId || !addressIsMine(params, address)) return;
    params.set("chat", sessionId);
    params.delete("run");
    window.history.replaceState(null, "", `${window.location.pathname}?${params.toString()}`);
  }, [messages.length, sessionId, beside, address, initialMessages]);

  // The Ask panel names its tab after the conversation's first question, and keeps the conversation's id to open it again.
  const onSessionRef = useRef(onSession);
  useEffect(() => { onSessionRef.current = onSession; });
  const firstQuestion = (turns[0]?.turn.question ?? "").trim();
  useEffect(() => {
    if (messages.length && firstQuestion) onSessionRef.current?.(sessionId, firstQuestion.slice(0, 80));
  }, [messages.length > 0, sessionId, firstQuestion]); // eslint-disable-line react-hooks/exhaustive-deps

  // ── Scroll: follow the newest content while pinned to the bottom, release
  //    the moment the user scrolls up to read, snap back on completion. ───────
  const streamingKey = turns.map(({ turn: t }) => `${t.id}:${t.phases.length}:${t.statusText}`).join("|");
  const { scrollRef, pinned, scrollToBottom } = useStickToBottom(streamingKey, { active: busy });

  useEffect(() => {
    if (wasStreamingRef.current && !busy && turns.length > 0) {
      const lastTurn = turns[turns.length - 1].turn;
      setTimeout(() => {
        const el = turnTopRefs.current.get(lastTurn.id);
        el?.scrollIntoView({ behavior: "smooth", block: "start" });
      }, 150);
    }
    wasStreamingRef.current = busy;
  }, [busy]); // eslint-disable-line

  // Auto-submit a question injected from outside (e.g. a deep analysis started from the Ontology canvas)
  const initialFiredRef = useRef(false);
  // The send of the conversation ON SCREEN when the timer fires — not the one this effect's render held, which belongs
  // to whichever conversation was current then.
  const sendQuestionRef = useRef(sendQuestion);
  useEffect(() => { sendQuestionRef.current = sendQuestion; });
  useEffect(() => {
    // …and only once there is a connection to ask: a question sent on none is refused, and lost.
    if (!initialQuestion || initialFiredRef.current || busy || !connectionId) return;
    if (initialMode) setMode(initialMode);
    // Small delay so the component is fully mounted and mode is set.
    // The fired-latch is set INSIDE the timer: StrictMode's dev double-invoke
    // (setup → cleanup → setup) clears the first timer, and latching eagerly
    // would make the second setup bail — auto-submit would never fire in dev.
    const t = setTimeout(() => {
      initialFiredRef.current = true;
      sendQuestionRef.current(initialQuestion, initialMode ?? "investigate", { insightId: initialInsightId }, coworkerSubmit);
    }, 80);
    return () => clearTimeout(t);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialQuestion, connectionId]);

  // A question asked on a chart (2026-11-19): the conversation in front sends it once the chart is its subject — a quick
  // turn, the conversation itself, which holds the change to that one chart
  const queued = useQueuedAsk();
  useEffect(() => {
    // a question queued with a subject is sent only with that subject; one queued with none (the command palette's) is sent
    // as typed, with whatever the page on screen is
    if (!takesQueued || !queued || !threadRead || queued.connectionId !== connectionId
        || (queued.subject && (!subject || subjectKey(subject) !== queued.subject))) return;
    // Sent from a timer the effect's cleanup clears, and only by the run that takes it — as the injected question above is.
    // 2026-12-10: a chart's question opened the hidden panel, and the conversation it mounted asked it TWICE — React's dev
    // double-run mounts, unmounts and mounts again, and each mount sent it from its own copy: two runs, two turns kept. Sent
    // before the conversation's earlier turns were read back (`threadRead`), it was then wiped from the screen by them, and
    // its answer drawn under "(resumed conversation)".
    const { n, text } = queued;
    const t = setTimeout(() => { if (takeQueuedAsk(n)) sendQuestionRef.current(text, "ask"); }, 0);
    return () => clearTimeout(t);
  }, [takesQueued, queued, threadRead, connectionId, subject]);

  const fileTypes = makesSheets ? SHEET_FILES : [
    allows("catalog") && ".csv", allows("documents") && ".pdf,.txt,.md",
  ].filter(Boolean).join(",");
  /** Upload one attachment through the door its kind names, and SHOW the outcome. */
  const takeFile = useCallback(async (file: File) => {
    setAttachedFile(null);
    const kind = attachmentKind(file);
    if (!allows(kind === "data" ? "catalog" : "documents")) {
      setUploads(prev => [...prev, { kind, filename: file.name, error: "This file type is unavailable in your profile." }]);
      return false;
    }
    setUploading(file.name);
    const res = await uploadAttachment(file, connectionId);
    setUploading(null);
    setUploads((prev) => [...prev, res]);
    return true;
  }, [connectionId, allows, setAttachedFile, setUploads]);

  const onDrop = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    setDragging(false);
    const files = Array.from(e.dataTransfer?.files ?? []);
    // beside a sheet, a file dropped becomes one proposal for a new sheet, said with what was written
    if (makesSheets && files[0]) { sheetAssist.proposeFile(files[0], input.trim(), turns.length); setInput(""); return; }
    for (const f of files) void takeFile(f);
  }, [takeFile, makesSheets, sheetAssist, input, turns.length, setDragging, setInput]);

  const handleSend = useCallback(async (q?: string, m?: RouteMode, opts?: { skipCache?: boolean; requestMode?: "investigate" | "explore"; purpose?: string }) => {
    const question = (q ?? input).trim();
    // Only an EMPTY question is refused. Sending while a turn streams is not an error —
    // it is the interrupt: `sendQuestion` aborts the in-flight request before starting,
    // and the backend's core stops at its next cancellation checkpoint rather than
    // running on for a client that has moved on. Refusing here (as this did) made an
    // enabled input worse than a disabled one: it accepted the text and silently
    // dropped it.
    if (!question || (q === undefined && /^\/(?:teams?|quick|agent)$/i.test(question))) return;
    setInput("");
    // A file still sitting in the composer goes through the SAME door a dropped one
    // does — and its outcome is rendered rather than swallowed. The old path caught
    // and discarded upload errors, then asked the question anyway: the answer that
    // came back was about whatever else was in scope, with nothing on screen saying
    // the file never arrived.
    if (attachedFile && !await takeFile(attachedFile)) { setInput(question); return; }
    restoreComposer.current = document.activeElement === textareaRef.current;
    sendQuestion(question, m ?? mode, opts ?? {}, q === undefined && !attachedFile && !sheetHere);
    textareaRef.current?.focus();
  }, [input, sendQuestion, mode, attachedFile, takeFile, sheetHere, setInput]);

  const [confirmSource, setConfirmSource] = useState(false);
  useEffect(() => setConfirmSource(false), [input, differentPageSource, sessionId, takesQueued]);

  /** The composer's send. Beside a sheet, a file goes to a proposal for a new sheet and a change asked for to a proposal on
   *  the sheet; a question is asked, and remembered as asked about the sheet. */
  const sendFromComposer = useCallback((confirmed = false) => {
    if (differentPageSource && !confirmed) {
      setConfirmSource(true);
      return;
    }
    setConfirmSource(false);
    if (sheetsHome && attachedFile) {
      const f = attachedFile; setAttachedFile(null); setInput(""); sheetAssist.proposeFile(f, input.trim(), turns.length); return;
    }
    if (sheetHere) {
      const words = input.trim();
      if (attachedFile) { const f = attachedFile; setAttachedFile(null); setInput(""); sheetAssist.proposeFile(f, words, turns.length); return; }
      if (words && asksForAChange(words)) { setInput(""); sheetAssist.proposeChange(words, turns.length); return; }
      if (words) setSheetAsked(s => new Set(s).add(turns.length));
    }
    void handleSend();
  }, [differentPageSource, sheetHere, sheetsHome, input, attachedFile, sheetAssist, turns.length, handleSend, setInput, setAttachedFile]);
  const askOnSheet = (words: string) => { setSheetAsked(s => new Set(s).add(turns.length)); void handleSend(words); };
  const proposeOnSheet = (words: string) => sheetAssist.proposeChange(words, turns.length);
  const sheetEntriesAfter = (n: number) => sheetAssist.entries.filter(en => en.after === n).map(en => (
    <SheetEntryView key={en.id} entry={en} doors={entryDoors} onSettle={sheetAssist.settle} onAsk={askOnSheet} />
  ));

  const isEmpty = messages.length === 0 && sheetAssist.entries.length === 0;
  // The first submission replaces the landing input. Restore keyboard focus
  // only if that replacement lost it and the reader has not moved elsewhere.
  useEffect(() => {
    if (!isEmpty && restoreComposer.current && document.activeElement === document.body) {
      textareaRef.current?.focus({ preventScroll: true });
    }
    restoreComposer.current = false;
  }, [isEmpty]);
  // Source warnings, owner details and wrapped questions change the floating
  // composer's height. Keep the final answer's controls above it.
  const composer = useRef<HTMLDivElement>(null);
  const spacer = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const box = composer.current, gap = spacer.current;
    if (!box || !gap) return;
    const resize = new ResizeObserver(() => {
      gap.style.height = (box.offsetHeight + 24) + "px";
    });
    resize.observe(box);
    return () => resize.disconnect();
  }, [isEmpty]);

  const openSource = useCallback((source: AnswerSource) => {
    if (!coworkerSubmit) { setSourcePanel(null); setSourcePage(source); return; }
    inspect({key: source.page || JSON.stringify([source.key, source.table]), title:source.label,
      icon:source.kind === "document" ? "playbook" : "table",
      kind:source.kind, bare:true, tabs:{overview:<div className={styles.content}><SourceContent source={source}/></div>}});
  }, [coworkerSubmit, inspect]);

  const openResult = (data:SourcePanelData, turnId:string) => {
    if (!coworkerSubmit) { setSourcePage(null); setSourcePanel(data); return; }
    const key = JSON.stringify(["result", turnId, data.findingId, data.title, data.sql, data.columns]);
    const turn = data.turn;
    inspect({key, title:data.title, kind:"Query result", icon:"table", bare:true, tabs:{
      overview:<div className={styles.content} data-testid="result-source">
        <SourcePanel inTab {...data} metricSource={turn?.envelope?.provenance.metricSource}
          connectionId={connectionId} onClose={()=>close(key)}
          foot={turn && <div className="flex flex-col gap-2">
            {turn.publicReceiptId && connectionId &&
              <AnswerSources receiptId={turn.publicReceiptId} connectionId={connectionId} onOpen={openSource} />}
            <SourceFoot turn={turn} connectionId={connectionId} />
          </div>} />
      </div>,
    }});
  };
  const harnessLook = useMemo<HarnessLook>(() => ({
    on:harness, openSource,
    openReceipt: coworkerSubmit ? id => inspect({key:"receipt:"+id, kind:"Evidence", title:"Trust receipt", bare:true,
      tabs:{overview:<div className={styles.content}><iframe className="w-full h-full border-0" title="Trust receipt"
        src={"/receipt/"+encodeURIComponent(id)} /></div>}}) : undefined,
  }), [harness, openSource, coworkerSubmit, inspect]);

  function openLinkedSource(event: React.MouseEvent<HTMLDivElement>) {
    if (event.defaultPrevented || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const anchor = event.target instanceof Element ? event.target.closest("a") : null;
    if (!(anchor instanceof HTMLAnchorElement) || anchor.origin !== location.origin || anchor.hasAttribute("download")) return;
    const kinds = new Map<string,AnswerSource["kind"]>([["documents","document"],["objects","object"],
      ["ontology","object"],["metrics","metric"],["definitions","definition"],["sheets","sheet"]]);
    const kind = kinds.get(anchor.pathname.split("/")[1]);
    if (!kind || !anchor.pathname.split("/")[2]) return;
    event.preventDefault();
    const page = anchor.pathname + anchor.search + anchor.hash;
    openSource({key:page, label:anchor.textContent?.trim() || kind, title:anchor.title, page, kind});
  }

  // What the composer offers while a person writes (the panel's layout): the connection's tables and metrics to mention,
  // read only once a mention is started; its commands; and the questions already asked here.
  const [wantsObjects, setWantsObjects] = useState(false);
  const mentionKey = JSON.stringify([scope, access.key, connectionId]);
  const [offers, setOffers] = useState<{ key: string; items: Offer[] }>();
  const setObjects = useCallback((items: Offer[]) => setOffers({ key: mentionKey, items }), [mentionKey]);
  const objects = useMemo(() => offers?.key === mentionKey
    ? offers.items.filter(o => !access.blocked(o.label) && !access.blocked(o.value) && !access.blocked(o.hint)) : [],
    [offers, mentionKey, access]);
  const reviewAllowed = experience.ready && experience.canAnalyze && allows("catalog");
  const assist = useMemo(() => {
    if (!harness) return undefined;
    const commands: Offer[] = [
      { value: "quick", label: "/quick", hint: "answer quickly" },
      { value: "agent", label: "/agent", hint: "run a deep analysis" },
      { value: "teams", label: "/teams", hint: "check independent measures" },
      ...(reviewAllowed ? [{ value: "review", label: "/review", hint: "inspect private Business Fabric evidence" }] : []),
      ...(onNew ? [{ value: "new", label: "/new", hint: "a new conversation" }] : []),
      { value: "clear", label: "/clear", hint: "clear this conversation" },
    ];
    const onCommand = (value: string) => {
      if (value === "quick") { setMode("ask"); quickOnce.current = true; }
      else if (value === "agent") { quickOnce.current = false; setMode(DEEP_ANALYSIS_MODE); }
      else if (value === "teams") { quickOnce.current = false; setMode("ask"); setInput("/teams "); requestAnimationFrame(() => textareaRef.current?.setSelectionRange(7,7)); }
      else if (value === "review" && reviewAllowed) {setReviewId("");setReviewKey(preferenceKey);}
      else if (value === "new") onNew?.();
      else if (value === "clear") clear();
    };
    return { objects, commands, onCommand, history: askedBefore(turns.map(t => t.turn.question)).filter(q => !access.blocked(q)),
      onWantObjects: () => setWantsObjects(true) };
  }, [harness, objects, onNew, clear, turns, access, setMode, setInput, reviewAllowed, preferenceKey]);

  // An override belongs to this conversation only. A recommendation fills the
  // composer for review and never starts a run or selects a bound agent.
  const metric = focus.find(s => !access.blocked(s));
  const check = /finance|cfo|fp&a|controller/i.test(perspective) ? "Separate price, volume and mix where supported."
    : /sales|territor/i.test(perspective) ? "Which regions contributed most?"
    : "Which segments contributed most?";
  const last = turns.at(-1)?.turn;
  const customReading = /\b(?:perspective|lens|viewpoint|point of view|answer as|act as|ignore my profile)\b/i;
  const suggested = metric && !last ? `What changed in ${metric} since the previous complete period? ${check}`
    : !last && perspective ? `Which changes matter most for ${perspective}? ${check}`
    : last?.status === "done" && last.rows.length && preferences && !customReading.test(last.question)
      ? `What drove this result? ${check}` : "";
  const reader = (profile.perspective.trim() || profile.focus.length > 0) && !sheetHere && !sheetsHome ? (
    <div className="flex items-center gap-2 min-w-0">
      <SelectField aria-label="Answer perspective for this conversation" bespoke value={choice}
        title={[perspective, ...focus].filter(Boolean).join(" · ") || "No profile preferences"}
        style={{ maxWidth: "50%", minWidth: 0 }} onChange={e => choose({ key: preferenceKey, value: e.target.value })}>
        <option value="">{profile.perspective || profile.name} · Profile</option>
        <option value="neutral">Neutral</option>
        <option value="Finance">Finance</option>
        <option value="Regional sales">Regional sales</option>
        <option value="Operations">Operations</option>
      </SelectField>
      {!busy && !input && suggested && !access.blocked(suggested) && (
        <Button size="xs" variant="ghost" title={suggested} className="min-w-0"
          onClick={() => { setInput(suggested); textareaRef.current?.focus(); }}>
          <span className="truncate">{last ? "Investigate drivers" : metric ? `Review ${metric}` : "Review changes"}</span>
        </Button>
      )}
    </div>
  ) : null;

  const owner = subject?.kind === "focus" && subject.focus.kind === "metric"
    ? <MetricOwner connectionId={connectionId} metric={subject.focus.id} /> : null;

  const inputBoxProps: InputBoxProps = {
    priorReview: !!priorReview,
    quickNext: quickOnce.current,
    harness,
    plain: inPanel,
    textareaRef,
    input,
    setInput,
    streaming: busy,
    mode,
    setMode,
    onSend: () => sendFromComposer(),
    onLatestSource: !busy && last?.status === "done" && sourcesOf(last) > 0 ? () => {
      const data = sourceOf(last);
      if (data) openResult(data, last.id);
    } : undefined,
    onStop: stop,
    onClear: clear,
    assist,
    attachedFile,
    onAttach: setAttachedFile,
    fileTypes,
    agents,
    agentId,
    setAgentId,
    sheet: !!sheetHere,
    newSheets: !!sheetsHome,
    ...(subject ? { subject: subjectWords(subject), changes: changeable(subject),
      // a subject that says what taking it off means does that (a Briefing part: the whole edition again); else it goes
      onDropSubject: () => (subject?.drop ? subject.drop()
        : subject === pageHere ? setDroppedPage(subjectKey(pageHere)) : setAskSubject(null)) } : {}),
  };

  // How the one conversation answers (2026-11-27): a figure straight away, a why or an open question in depth; /agent
  // always goes deep — there is no Quick/Agent picker.
  // Said under the generic greeting, and under a landing a page brings (a Data Canvas's).
  const howInPanel = (
    <p data-testid="chat-empty-how" className="aug-fs-sm text-center" style={{ color: "var(--t3)" }}>
      {inputBoxProps.changes ? "Changes require your approval." : "Simple questions get a direct answer. Independent checks can run in parallel."}
    </p>
  );

  const forecast = experience.ready && experience.canAnalyze && experience.canWrite && allows("ai-factory")
    && !attachedFile && !busy && input.trim() && !access.blocked(input)
    ? <Suspense fallback={null}><ForecastEntry question={input} /></Suspense> : null;
  const conversationOf = { sessionId: messages.length ? sessionId : undefined, connectionId: connectionId || undefined };
  return (
    <HarnessContext.Provider value={harnessLook}>
    {/* which conversation an answer is in, for "Continue in coworker" under each one (audit R10) */}
    <ConversationOf.Provider value={conversationOf}>
    {reviewAllowed && reviewKey === preferenceKey && <Suspense fallback={null}><ReviewDialog initialId={reviewId} close={() => setReviewKey("")} /></Suspense>}
    {harness && wantsObjects && <MentionObjects connectionId={connectionId} onObjects={setObjects} />}
    <div
      data-testid="chat-drop"
      className="flex-1 flex flex-col min-w-0 overflow-hidden"
      /* The chat's ground is the composer's own dark blue (--bg-3) — the landing block
         took it on 2026-09-28 and the conversation follows, at the user's word
         (2026-09-29): one ground from the first question to the last answer. */
      style={{ background: "var(--bg-3)", position: "relative" }}
      onDragOver={(e) => { e.preventDefault(); if (!dragging) setDragging(true); }}
      onDragLeave={(e) => {
        // Only the drag leaving the PANEL counts — crossing a child's edge fires
        // dragleave too, and clearing on those makes the overlay strobe.
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragging(false);
      }}
      onDrop={onDrop}
    >
      {/* CA-5 — drop a file straight into the conversation. A data file becomes a
          queryable table on this connection; anything else becomes retrieval context. */}
      {dragging && fileTypes && (
        <div
          style={{
            position: "absolute", inset: 0, zIndex: 20,
            display: "flex", alignItems: "center", justifyContent: "center",
            background: "var(--bg-0)", opacity: .94,
            border: "2px dashed var(--blue3)", borderRadius: "var(--r3)",
            pointerEvents: "none",
          }}
        >
          <div style={{ textAlign: "center" }}>
            <div className="aug-fs-md" style={{ color: "var(--t1)", fontWeight: 600 }}>
              Drop to add to this conversation
            </div>
            <div className="aug-fs-sm" style={{ color: "var(--t3)", marginTop: 4 }}>
              {makesSheets ? "Propose a new sheet" : "Supported attachments · " + fileTypes}
            </div>
          </div>
        </div>
      )}

      {/* What actually happened to each attachment — including the failures the old
          path swallowed. */}
      {(uploading || uploads.length > 0) && (
        <div style={{ display: "flex", flexWrap: "wrap", gap: 6, padding: "8px 16px 0" }}>
          {uploading && (
            <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>
              Importing {uploading}…
            </span>
          )}
          {uploads.map((u, i) => (
            <span
              key={`${u.filename}-${i}`}
              className="aug-fs-xs"
              style={{
                display: "inline-flex", alignItems: "center", gap: 5,
                padding: "2px 8px", borderRadius: "var(--r2)",
                background: u.error ? "var(--red1)" : "var(--gray-a3)",
                color: u.error ? "var(--red5)" : "var(--t2)",
                maxWidth: 460,
              }}
              title={u.error || (u.table ? `Imported as ${u.table}` : "Added as context")}
            >
              <span aria-hidden style={{ display: "inline-flex" }}>{u.error ? "⚠" : <Icon name={u.table ? "table" : "brief"} size={12} />}</span>
              <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                {u.error
                  ? `${u.filename} — ${u.error}`
                  : u.table
                    ? `${u.filename} → ${u.table}`
                    : `${u.filename} added as context`}
              </span>
              <Button
                variant="ghost"
                size="icon-xs"
                title="Dismiss"
                aria-label="Dismiss"
                onClick={() => setUploads((prev) => prev.filter((_, j) => j !== i))}
                className="h-auto w-auto p-0 hover:bg-transparent dark:hover:bg-transparent"
                style={{ marginLeft: 2, opacity: .6, lineHeight: 1, color: "inherit" }}
              >
                ×
              </Button>
            </span>
          ))}
        </div>
      )}

      {isEmpty && startPage && !activeAgent && !capabilities && threadRead ? startPage(
        <>{reader}{owner}<InputBox {...inputBoxProps} landing multiline/>{forecast}</>,
        // Coworker picks three after filtering for length and adding approved metrics.
        Array.from(new Set([suggested,...starters.map(s=>s.text)].filter(q=>q && !access.blocked(q)))),
        q=>{setInput(q);textareaRef.current?.focus();}
      ) : isEmpty ? (
        /* ── Empty state ── */
        /* Empty state. `justify-center` alone CLIPS: once the content is taller than the
           pane there is nowhere for it to go and the top becomes unreachable. The scroller
           owns the overflow and the child centres itself with `my-auto`, so a short screen
           still sits centred and a long one scrolls. */
        <div className="flex-1 min-h-0 overflow-y-auto flex flex-col items-center py-10">
          <div className="w-full max-w-[var(--measure-chat)] px-[var(--chat-gutter)] my-auto flex flex-col gap-5">

            {capabilities}
            {capabilities && inPanel && !canvasId && howInPanel}

            {/* Order matters: a canvas's own landing block wins (you are IN that
                canvas), then the agent you came here to talk to, and only then the
                generic greeting. */}
            {!capabilities && activeAgent && (
              <AgentLandingBlock agent={activeAgent} connectionName={agentConnectionName} />
            )}

            {!capabilities && !activeAgent && (
              <div className="text-center">
                <p className="aug-fs-sm font-bold text-zinc-200">Ask your data anything</p>
                <div className="mt-1.5">{howInPanel}</div>
              </div>
            )}

            {sheetDoors && <SheetGrounding doors={sheetDoors} />}
            {reader}
            {owner}
            <InputBox {...inputBoxProps} multiline />

            {forecast}
            {quickReads}
            {!canvasId && <p className="aug-fs-sm text-center" style={{ color: "var(--t3)" }}>Always review the accuracy of responses.</p>}

            {/* Suggestions — the reference form: a plain list, hairline-separated, one
                colour, left aligned. The cards this replaced carried a two-column grid, a
                border per item, an icon per item and three colour treatments (blue for the
                overview starter, green for investigate, grey otherwise), which made a list
                of questions read as a control panel. A question is a line of text. */}
            {!beside && !loadingStarters && suggestionsMissing ? (
              <details className="aug-fs-sm" style={{ color: "var(--t2)" }}>
                <summary style={{ cursor: "pointer" }}>Suggested questions unavailable</summary>
                <p className="mt-1" style={{ overflowWrap: "anywhere" }}>{suggestionsMissing}</p>
              </details>
            ) : !beside && <div className="pt-1">
              <p className="aug-label mb-1">Suggested questions</p>
              {loadingStarters ? (
                <div className="flex flex-col">
                  {Array.from({ length: 4 }).map((_, i) => (
                    <div key={i} className="h-10 flex items-center" style={{ borderBottom: "1px solid var(--b0)" }}><div className="aug-skeleton" style={{ height: 11, width: `${60 - (i % 3) * 12}%`, borderRadius: "var(--r1)" }} /></div>
                  ))}
                </div>
              ) : (
                <div className="flex flex-col">
                  {/* Four at most. A wall of suggestions is a menu to read rather than a
                      prompt to answer, and the composer sits directly above them. */}
                  {[OVERVIEW_STARTER, ...starters.filter(s => s.text !== OVERVIEW_STARTER.text)]
                    .filter(s => !access.blocked(s.text) && !access.blocked(s.label ?? ""))
                    .slice(0, 4)
                    .map((s) => {
                    const isOverview = s.text === OVERVIEW_STARTER.text;
                    return (
                      <button
                        key={s.text}
                        onClick={() => handleSend(
                          s.text,
                          // A starter with a declared route goes through /ask ("auto") so the
                          // backend's deterministic mode override routes it (R13).
                          isOverview || s.requestMode ? "auto" : s.mode,
                          s.requestMode ? { requestMode: s.requestMode, purpose: s.purpose } : undefined,
                        )}
                        data-testid="chat-starter"
                        className="aug-pressable w-full text-left aug-fs-ui leading-snug py-3 transition-colors flex items-center gap-3"
                        style={{ color: "var(--t2)", borderBottom: "1px solid var(--b0)", background: "transparent" }}
                        onMouseEnter={e => { (e.currentTarget as HTMLElement).style.color = "var(--t1)"; }}
                        onMouseLeave={e => { (e.currentTarget as HTMLElement).style.color = "var(--t2)"; }}
                      >
                        <span className="min-w-0 flex-1">{s.label ?? s.text}</span>
                        {/* a starter that runs a deep analysis says so before it is clicked: it takes minutes and spends more */}
                        {s.requestMode && <span className="aug-fs-xs shrink-0" style={{ color: "var(--t3)" }}>Deep analysis</span>}
                      </button>
                    );
                  })}
                </div>
              )}
            </div>}
          </div>
        </div>
      ) : (
        /* ── Active chat ── */
        <div className={(coworkerSubmit ? styles.workspace : "") + " flex flex-1 min-h-0 overflow-hidden"}
          onClickCapture={coworkerSubmit ? openLinkedSource : undefined}>

          {/* ── Chat column (scroll + floating input) ── */}
          <div className={(coworkerSubmit ? "aug-page-surface " : "") + "flex-1 min-w-0 min-h-0 overflow-hidden max-md:flex max-md:flex-col"}
            style={{ position: "relative", background: "inherit", borderRadius: 0 }}>

            {/* Scrollable messages */}
            <div ref={scrollRef} className="flex-1 overflow-y-auto min-h-0 h-full">
              <div className="py-3 md:py-8 w-full max-w-[var(--measure-chat)] px-[var(--chat-gutter)] mx-auto">
                {people && turns.length > 0 && (
                  <ThreadPeople sessionId={sessionId} people={people} onChange={setPeople} onLeft={() => clear()} />
                )}
                {sheetEntriesAfter(0)}
                {turns.map(({ turn, userMsg, assistantMsg }, i) => (
                  <div
                    key={turn.id}
                    data-testid="conversation-turn"
                    className="aug-anim-up"
                    ref={el => {
                      if (el) turnTopRefs.current.set(turn.id, el);
                      else turnTopRefs.current.delete(turn.id);
                    }}
                  >
                    {/* turns read apart by the space between them, no rule (2026-11-20, borders are the exception) */}
                    {i > 0 && <div aria-hidden className="h-6 md:h-16" />}
                    {shared && (
                      <div className="aug-fs-xs" data-testid="turn-asked-by" style={{ color: "var(--t3)", marginBottom: 6 }}>
                        {askedByWords((userMsg?.metadata as { asked_by?: string } | undefined)?.asked_by, people)}
                      </div>
                    )}
                    <DepthBanner
                      turn={turn}
                      onRerun={(depth) => sendQuestion(turn.question, "auto", { depth })}
                    />
                    {turn.status === "done" && (turn.teamRun || turn.route?.engine === "team") && connectionId && allows("chat") &&
                      <Button variant="outline" size="xs" onClick={() => {
                        if (turn.teamRun) {
                          window.location.assign("/team?" + new URLSearchParams({conn:connectionId,run:turn.teamRun}));
                          return;
                        }
                        const draft = crypto.randomUUID();
                        sessionStorage.setItem("team-goal:"+draft, JSON.stringify({connectionId,goal:turn.question.replace(/^\/teams?\s+/i,""),at:Date.now()}));
                        window.location.assign("/team?" + new URLSearchParams({conn:connectionId,draft}));
                      }}>{turn.teamRun ? "Review and save this team plan" : "Review a new team plan for this question"}</Button>}
                    {allows("agentic-ops") && <AgentBadge turn={turn} />}
                    {/* WP-2 — isolate a single answer's render: a throw here (a malformed
                        report, a recovered-report shape mismatch) must not white-screen the
                        conversation or kill the composer. */}
                    <ErrorBoundary label="This answer couldn't be displayed.">
                      <PartsMessage
                        turn={turn}
                        message={assistantMsg}
                        connectionId={connectionId}
                        // Wave 2 / 2.1 — tag the turn so chip adoption is QUERYABLE. A
                        // clicked follow-up was indistinguishable from a typed question,
                        // so "do the suggestions get used" had no answer. `purpose` is
                        // the existing starter-provenance column (investigations.purpose),
                        // so this needs no new store.
                        onFollowUp={(q) => handleSend(q, undefined, { purpose: "followup" })}
                        onRegenerate={i === turns.length - 1 && turn.status !== "loading" && assistantMsg
                          ? () => askAgain(turn.question) : undefined}
                        onRunFresh={(q) => handleSend(q, "investigate", { skipCache: true })}
                        onShowSource={data => openResult(data, turn.id)}
                        onDeeper={(q, insightId) => sendQuestion(q, "investigate", { insightId: insightId ?? undefined, deep: true })}
                        onExploreFact={(q, o) => { recordOverviewDrill(connectionId, { canvasId: canvasId ?? undefined, lens: o.lens, table: o.table }); sendQuestion(q, "investigate", { seedSql: o.seedSql, seedContext: o.seedContext, deep: true }); }}
                        // Wave R4 — the blessed recovery. Routed through the SAME handleSend
                        // the composer uses, so a retry is an ordinary new turn: the failed
                        // one keeps its partial and its error tail, and nothing is mutated in
                        // place. That is what makes "never a dropped or duplicated turn" true
                        // by construction rather than by care.
                        onRetry={(q) => handleSend(q)}
                      />
                    </ErrorBoundary>
                    <SeparateSources turn={turn} names={connNames} />
                    <SheetTurnFoot turn={turn} doors={sheetDoors} asked={sheetAsked.has(i)} onPropose={proposeOnSheet} />
                    {turn.scopeControl && <UpdateAnalysis key={turn.scopeControl} run={turn.scopeControl}
                      closed={!!turn.scopeClosed || turn.status !== "loading"}
                      reviewable={turn.status === "done" && !!turn.deepReport?.rate_change &&
                        !turn.deepReport.stopped && !turn.deepReport.answered_early && !turn.error}
                      followUp={text => sendQuestion(turn.question + " " + text, "auto", { depth: "deep", skipCache: true })} />}
                    {!turn.scopeClosed && answerableRun(turn) && <AnswerNow key={answerableRun(turn)} runId={answerableRun(turn) as string} />}
                    {turn.keepGoing && turn.status !== "loading" && i === turns.length - 1 && (
                      // the turn spent every step: it goes on from where it stopped, with what it already did
                      <Button size="xs" variant="outline" data-testid="keep-going" style={{ marginTop: 8 }}
                        onClick={() => sendQuestion(turn.question, mode, { keepGoing: stepsSaid(turn.converseSteps, turn.keepGoingFound) })}>
                        <Icon name="run" size={13} /> Keep going
                      </Button>
                    )}
                    {turn.answeredEarly && (
                      <p data-testid="answered-early" className="aug-fs-sm" style={{ margin: "6px 0 0", color: "var(--t2)" }}>{turn.answeredEarly}</p>
                    )}
                    {turn.clarify && (
                      <ClarifyCard
                        turn={turn}
                        onClarify={(detail) => sendQuestion(`${turn.question} — ${detail}`, "auto", { skipClarify: true, clarifyReading: detail, clarifySubject: turn.question, clarifySource: turn.clarify?.source })}
                        onAnswerAnyway={() => sendQuestion(turn.question, "auto", { skipClarify: true, clarifySubject: turn.question,
                          clarifySource: turn.clarify?.source, clarifyAsked: turn.clarify?.question, clarifyOptions: turn.clarify?.options })}
                      />
                    )}
                    {turn.escalate && (
                      <EscalateBar
                        turn={turn}
                        onEscalate={() => sendQuestion(turn.question, "auto", { depth: "deep", skipClarify: true })}
                      />
                    )}
                    {/* The answer's sources, its thumbs, copy, PDF and source, and Ask again are the answer's own now: the one
                        answer view (`answer/AnswerView`, drawn by ChatMessage) ends every answer with them, whichever layout
                        the conversation wears (the plan of record, 2026-11-27). "Why this number" is under the source's SQL
                        (`chat/AnswerFoot`'s SourceFoot), and the ONE feedback control (2026-10-22) is still drawn once. */}
                    {reviewAllowed && !busy && i === turns.length - 1 && !access.blocked(turn.question) && (
                      <Suspense fallback={null}><RelatedReviews key={preferenceKey+turn.id} connection={connectionId || ""}
                        question={turn.question} open={id=>{setReviewId(id);setReviewKey(preferenceKey);}} /></Suspense>
                    )}
                    {sheetEntriesAfter(i + 1)}
                  </div>
                ))}
                {/* Spacer so last message clears the floating input — and, beside a sheet, the line of what it reads */}
                <div ref={spacer} className="max-md:hidden" style={{ height: sheetDoors ? 196 : 172 }} />
              </div>
            </div>

            {/* Gradient fade — blends messages into the float */}
            <div className="max-md:hidden" style={{
              position: "absolute", bottom: 0, left: 0, right: 0,
              height: 200, pointerEvents: "none", zIndex: 1,
              background: "linear-gradient(to bottom, transparent 0%, var(--bg-3) 68%)",
            }} />

            {/* Reserve the composer's actual height on phones so it never covers the reply. */}
            <div ref={composer} className="relative shrink-0 py-2 md:absolute md:bottom-5 md:py-0" style={{
              left: 0, right: 0,
              zIndex: 2, pointerEvents: "none",
            }}>
              {/* ── Jump to latest — shown only when the user has scrolled up off
                   the newest content (stick-to-bottom released). ── */}
              {!pinned && (
                <div style={{
                  position: "absolute", bottom: "calc(100% + 8px)", left: 0, right: 0,
                  zIndex: 3, display: "flex", justifyContent: "center", pointerEvents: "none",
                }}>
                  <Button
                    variant="plain"
                    size="sm"
                    onClick={() => scrollToBottom()}
                    title="Jump to latest"
                    className="aug-pressable aug-anim-fade gap-1.5 rounded-[var(--r1)] h-auto"
                    style={{
                      pointerEvents: "all", padding: "5px 12px 5px 9px",
                      fontSize: 12, fontWeight: 500, fontFamily: "var(--font-ui)",
                      color: "var(--t2)", background: "var(--bg-3)", border: "1px solid var(--b2)",
                    }}
                    onMouseEnter={e => { (e.currentTarget as HTMLElement).style.color = "var(--t1)"; (e.currentTarget as HTMLElement).style.borderColor = "var(--b3)"; }}
                    onMouseLeave={e => { (e.currentTarget as HTMLElement).style.color = "var(--t2)"; (e.currentTarget as HTMLElement).style.borderColor = "var(--b2)"; }}
                  >
                    <Icon name="chevd" size={16} />
                    Jump to latest
                  </Button>
                </div>
              )}

              <div className="w-full max-w-[var(--measure-chat)] px-[var(--chat-gutter)] mx-auto space-y-2" style={{ pointerEvents: "all" }}>
                {sheetDoors && <SheetGrounding doors={sheetDoors} />}
                {reader}
                {owner}
                {confirmSource && differentPageSource && (
                  <div role="alert" className="aug-fs-sm p-2">
                    Which source should answer? Your question is still a draft. To use the page source, start a new conversation above.
                    <Button size="xs" variant="outline" onClick={() => sendFromComposer(true)}>
                      Send to this conversation’s source
                    </Button>
                  </div>
                )}
                <InputBox {...inputBoxProps} />
                {forecast}
            {quickReads}
            {!canvasId && <p className="aug-fs-sm text-center" style={{ color: "var(--t3)" }}>Always review the accuracy of responses.</p>}
              </div>
            </div>

          </div>

          {/* Agent trace now renders inline within each assistant turn (ChatMessage). */}

          {coworkerSubmit && <InspectorHost />}
          {sourcePage && <SourceBeside source={sourcePage} cover={narrowSource || (harness && beside)} onClose={() => setSourcePage(null)} />}

          {/* ── Source panel drawer (right side, pushes chat left) ── */}
          {sourcePanel && !sourcePage && (
            <div data-testid="result-source"
              className="flex-shrink-0 flex flex-col border-l border-[var(--divide)]"
              style={narrowSource || (harness && beside) ? { position: "absolute", inset: 0, zIndex: 30 } : { width: 380 }}
            >
              <SourcePanel
                columns={sourcePanel.columns}
                rows={sourcePanel.rows}
                sql={sourcePanel.sql}
                metricSource={sourcePanel.turn?.envelope?.provenance.metricSource}
                title={sourcePanel.title}
                connectionId={connectionId}
                onClose={() => setSourcePanel(null)}
                foot={sourcePanel.turn ? <div key={sourcePanel.turn.publicReceiptId} className="flex flex-col gap-2">
                  {sourcePanel.turn.publicReceiptId && connectionId && (
                    <AnswerSources receiptId={sourcePanel.turn.publicReceiptId} connectionId={connectionId} onOpen={setSourcePage} />
                  )}
                  <SourceFoot turn={sourcePanel.turn} connectionId={connectionId} />
                </div> : undefined}
              />
            </div>
          )}

        </div>
      )}

      {/* ── Debug log drawer ── */}
      {showDebug && (
        <DebugLogDrawer eventLogRef={eventLogRef} onClose={() => setShowDebug(false)} />
      )}
    </div>
    </ConversationOf.Provider>
    </HarnessContext.Provider>
  );
}
