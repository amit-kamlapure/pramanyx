"use client";

/**
 * Arc BC (ROADMAP §3.67, §6 item 59) — the Briefing as an edition the model composes, for one reader.
 *
 * The user, 2026-10-29: "let the LLMs use The Briefing as an open canvas to draw any element … everything with
 * citations and drill down possibilities … it should make sense right away to any user!" So the page holds no
 * sections of its own: after the range and the reader, it draws the blocks the model composed — the answer in a
 * sentence first — each from the sources the server ran. Every cited number opens its source beside the page; a
 * drill redraws its card one level deeper, with the way back to what the model wrote; a question is answered under
 * the page — about the whole edition, or about one part of it, pointed at with that part's "Ask about this" (§6 item
 * 46: "the graphs the charts the numbers everything should be questionable by the user").
 *
 * Opening never spends (§6 item 58): the page READS the edition last written for the range and the reader, and
 * writes one only when a person presses the button.
 */
import { useCallback, useEffect, useMemo, useState } from "react";

import { focusRank } from "@/components/brief/focus";
import { useExperience } from "@/lib/profiles";
import { BriefingGuidePanel } from "@/components/brief/BriefingGuidePanel";
import { BriefingOffNotice } from "@/components/brief/BriefingOff";
import { AccountTally, BusinessLine, Info, RecordLedgers, SectionHead, Storylines } from "@/components/brief/BriefAccount";
import { BriefFrontView, useBriefFront } from "@/components/brief/BriefFront";
import { DecideDialog } from "@/components/brief/DecideDialog";
import { ScorecardLink } from "@/components/brief/BriefTargets";
import { BriefSchedule } from "@/components/brief/BriefSchedule";
import { RangeControl, type RangeChoice } from "@/components/brief/BriefRange";
import { EditionBlocks } from "@/components/brief/blocks/EditionBlocks";
import { EditionEvidence } from "@/components/brief/blocks/EditionEvidence";
import { Button } from "@/components/ui/button";
import { ChromeActions, ChromeFacts, ChromeStatus, ChromeToolbar, useInShell, usePageChrome } from "@/components/shell/PageChrome";
import { Segmented } from "@/components/ui/segmented";
import { toast } from "@/components/ui/toast";
import {
  draftBriefingGuide, drillBriefingEdition, getGroups, giveBriefingDecision, putMyPreference, readBriefingEdition,
  readBriefingGuide, setMetricOwner, writeBriefingEdition,
  type AccessGroup, type BriefingEdition as Edition, type BriefingGuideResponse, type BriefingRange, type EditionBlock,
  type EditionStoryline,
} from "@/lib/api";
import { openAskPanelOn } from "@/lib/askPanel";
import { askInPanel, useOnPage, type AskSubject } from "@/lib/askSubject";
import { forReader } from "@/lib/briefingAccount";
import { countNoun, formatTimestamp, utcDayWords } from "@/lib/format";
import { onBriefScheduleAsked, wantsBriefSchedule } from "@/lib/schedules";
import { ORGANISATION, drillLabel, fromServerReader, partWords, readerOptions, toServerReader, writeLabel, type DrillStep } from "@/lib/briefingEdition";

const PRESETS = ["last_week", "last_month", "last_year"] as const;
// the one rule kept: the edition | side panel split, two panes worked side by side, in --divide (2026-11-20, borders
// are the exception); the panel's head and the withheld note part by space
const RULE = "1px solid var(--divide)";
const NO_TRAILS: Record<string, DrillStep[]> = {};

const when = (iso?: string): string => (iso ? formatTimestamp(iso, "short") : "");

interface EditionProps {
  connectionId: string;
  schema?: string;
  workspaceId?: string;
  /** A Data Canvas: its own edition, reading only the canvas's tables. */
  canvasId?: string;
  /** Hand a question to deep analysis (the Data Canvas). */
  onDeepAnalysis?: (q: string) => void;
}

export function BriefingEdition(props: EditionProps) {
  const { ready, allows, scope } = useExperience();
  if (!ready || !allows("intelligence") || (props.canvasId && !allows("canvases"))) return null;
  return <ReaderEdition key={scope} {...props} />;
}

function ReaderEdition({ connectionId, schema, workspaceId, canvasId, onDeepAnalysis }: EditionProps) {
  const { profile, allows } = useExperience();
  const canAsk = allows("chat");
  const canSchedule = !canvasId && allows("schedules");
  const [range, setRange] = useState<BriefingRange>({ preset: "last_week" });
  /** The reader asked for: undefined = the person's own, which the server resolves. */
  const [asked, setAsked] = useState<string | undefined>(undefined);
  /** The reader on screen — the one asked for, or the one the server said it read for. */
  const [reader, setReader] = useState<string | undefined>(undefined);
  const [groups, setGroups] = useState<AccessGroup[]>([]);
  const [edition, setEdition] = useState<Edition | null>(null);
  const [guide, setGuide] = useState<BriefingGuideResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  // Closed until asked for (the user, 2026-11-12: "Keep the Source/Guide panel in Briefing collapsed by default"): the
  // page takes the whole width, and a cited number, a block's "source" or the Sources & guide button opens it.
  const [side, setSide] = useState<"sources" | "guide" | "">("");
  const [picked, setPicked] = useState<string>("");
  const [drilling, setDrilling] = useState("");
  /** The drills taken, per writing of an edition and per card, oldest first. They are this reader's view: the edition
   *  stays as the model wrote it, and writing it again starts every card clean. */
  const [trails, setTrails] = useState<Record<string, Record<string, DrillStep[]>>>({});
  const [giving, setGiving] = useState("");
  /** The part the one ask is pointed at, by its written block's id — per writing of an edition, since another writing
   *  holds other parts — and ``n``, the clicks that pointed it (§6 item 46). */
  const [asking, setAsking] = useState<{ writing: string; card: string; n: number } | null>(null);
  const [hidden, setHidden] = useState<Set<string>>(new Set());
  // Schedules & alerts' Edit opens the Briefing with its Schedule shown (audit R9)
  const [schedule, setSchedule] = useState(wantsBriefSchedule);
  useEffect(() => onBriefScheduleAsked(setSchedule), []);
  // The running account (2026-11-12): the storyline open, the stage picked on the business line, which of the line's
  // two views is drawn, the storyline a decision is being taken on, and the one whose owner is being written.
  const [openStory, setOpenStory] = useState<string | null>(null);
  const [stage, setStage] = useState("");
  const [lineView, setLineView] = useState<"stages" | "table">("stages");
  const [deciding, setDeciding] = useState<EditionStoryline | null>(null);
  const [owning, setOwning] = useState("");
  /** The control blocks' choices, held here because one edition is drawn in several places (`EditionBlocks.shared`). */
  const [controls, setControls] = useState<Record<string, string>>({});
  // The front's reads — the measured table and the desk — made once and drawn where the page puts each part.
  const front = useBriefFront(connectionId, range, schema, workspaceId, !!canvasId || !!edition?.off);
  // On the Briefing page (not a canvas) the shell draws the masthead's rows; the title says whether an edition is written.
  const shellRows = useInShell() && !canvasId;
  usePageChrome(shellRows ? {
    title: profile.labels.intelligence || "The Briefing",
    status: edition?.off ? { label: "Turned off" }
      : edition?.built ? { label: "Edition written", tone: "success", title: edition.generated_at ? `Written ${formatTimestamp(edition.generated_at, "short")}` : undefined }
      : edition ? { label: "Not written yet" } : undefined,
  } : {});

  useEffect(() => {
    let alive = true;
    getGroups().then(c => { if (alive) setGroups(c.groups); }).catch(() => { /* readers fall back to the organisation */ });
    return () => { alive = false; };
  }, []);

  const loadGuide = useCallback(async () => {
    try { setGuide(await readBriefingGuide(connectionId, schema)); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); }
  }, [connectionId, schema]);
  useEffect(() => { void loadGuide(); }, [loadGuide]);

  // A READ: the edition last written for this range and reader. Never a write.
  useEffect(() => {
    let alive = true;
    setLoading(true);
    setError("");
    setPicked("");
    readBriefingEdition(connectionId, range, asked === undefined ? undefined : toServerReader(asked), schema, workspaceId, canvasId)
      .then(e => {
        if (!alive) return;
        setEdition(e);
        if (asked === undefined) {
          // whose edition the server read — shown, without asking again
          const r = e.reader;
          setReader(fromServerReader(typeof r === "string" ? r : r?.group_id));
        }
      })
      .catch(e => { if (alive) setError(e instanceof Error ? e.message : String(e)); })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [connectionId, schema, workspaceId, canvasId, range, asked]);

  // A deep analysis the edition started finishes in the background: while one runs, the page reads the edition again
  // every 30 seconds (a read — nothing is written or spent) and draws its verdict when it lands.
  const running = useMemo(() => Object.values(edition?.sources ?? {}).some(s => s.kind === "analysis" && s.status === "running"),
    [edition]);
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => {
      readBriefingEdition(connectionId, range, toServerReader(reader ?? ORGANISATION), schema, workspaceId, canvasId)
        .then(e => { if (e.built) setEdition(e); }).catch(() => { /* the next read tries again */ });
    }, 30_000);
    return () => clearInterval(t);
  }, [running, connectionId, range, reader, schema, workspaceId, canvasId]);

  const chooseReader = (v: string) => {
    setReader(v);
    setAsked(v);
    putMyPreference("briefing_reader", toServerReader(v)).catch(() => toast.error("Your reader could not be kept; it holds for this visit"));
  };

  const write = async () => {
    setBusy("write");
    try { setEdition(await writeBriefingEdition(connectionId, range, toServerReader(reader ?? ORGANISATION), schema, workspaceId, canvasId)); }
    catch (e) { toast.error(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(""); }
  };

  const draft = async () => {
    setBusy("draft");
    try { setGuide(await draftBriefingGuide(connectionId, schema)); }
    catch (e) { toast.error(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(""); }
  };

  const onCite = useCallback((id: string) => { setPicked(id); setSide("sources"); }, []);

  // A drill that lands after the range or the reader moved on files under the writing it was asked of, never this one.
  const writing = edition?.generated_at ?? "";
  const onDrill = useCallback(async (card: string, block: EditionBlock, column: string, segment?: unknown) => {
    if (!block.source) return;
    setDrilling(`${block.id}:${column}`);
    try {
      const out = await drillBriefingEdition(connectionId, range, toServerReader(reader ?? ORGANISATION),
        { source_id: block.source, column, segment: segment as string | number | boolean | null | undefined },
        schema, workspaceId, canvasId);
      setTrails(t => ({ ...t, [writing]: { ...t[writing], [card]: [...(t[writing]?.[card] ?? []),
        { block: out.block, source: out.source, label: drillLabel(column, segment) }] } }));
    } catch (e) { toast.error(e instanceof Error ? e.message : String(e)); }
    finally { setDrilling(""); }
  }, [connectionId, range, reader, schema, workspaceId, canvasId, writing]);

  const onDrillBack = useCallback((card: string, keep: number) => {
    setTrails(t => ({ ...t, [writing]: { ...t[writing], [card]: (t[writing]?.[card] ?? []).slice(0, keep) } }));
  }, [writing]);

  // "Ask about this" points the one Ask panel at the part, beside the page (2026-11-30: the edition had a question box of
  // its own, pinned to quick answers, under the page — a second conversation beside the one the canvas and the Ask panel
  // share)
  const onAsk = useCallback((card: string) => {
    setAsking(a => ({ writing, card, n: (a?.n ?? 0) + 1 }));
    openAskPanelOn(connectionId);
  }, [writing, connectionId]);

  const onGive = useCallback(async (block: EditionBlock, groupId: string) => {
    setGiving(`${block.id}:${groupId}`);
    try {
      const got = await giveBriefingDecision(connectionId, range, toServerReader(reader ?? ORGANISATION),
        { block_id: block.id, group_id: groupId }, schema, workspaceId, canvasId);
      setEdition(e => e && ({ ...e, given: [...(e.given ?? []).filter(g => !(g.block === got.block && g.group_id === got.group_id)), got] }));
    } catch (e) { toast.error(e instanceof Error ? e.message : String(e)); }
    finally { setGiving(""); }
  }, [connectionId, range, reader, schema, workspaceId, canvasId]);

  // After an owner is set or a decision is booked: the same READ again, so the storylines say what the stores now hold.
  const reread = useCallback(async () => {
    const e = await readBriefingEdition(connectionId, range, toServerReader(reader ?? ORGANISATION), schema, workspaceId, canvasId);
    if (e.built) setEdition(e);
  }, [connectionId, range, reader, schema, workspaceId, canvasId]);

  const onOwner = useCallback(async (story: EditionStoryline, owner: string) => {
    if (!story.metric) return;
    setOwning(story.id);
    try {
      await setMetricOwner(story.metric, connectionId, owner, schema);
      await reread();
    } catch (e) { toast.error(e instanceof Error ? e.message : String(e)); }
    finally { setOwning(""); }
  }, [connectionId, schema, reread]);

  const period = edition?.period;
  const periodWord = period?.period ?? "week";
  const custom = range.preset === "custom";
  const readerName = readerOptions(groups).find(o => o.value === (reader ?? ORGANISATION))?.label ?? "The organisation";
  const teams = useMemo(() => groups.filter(g => g.kind === "function").map(g => ({ id: g.id, name: g.name }))
    .sort((a, b) => a.name.localeCompare(b.name)), [groups]);
  const hasGuide = !!guide?.available;
  // What the edition did not read, each with why. A row with no reason is one of the guide's own notes for reading the
  // data (LuxExperience's ten, 2026-11-04: "Join on the full id"): the guide panel lists those, and a reader needs neither.
  const notRead = (edition?.not_read ?? []).filter(n => n.reason);
  const ownCanvas = edition?.canvas?.own ? edition.canvas : null;
  const blocks = useMemo(() => (edition?.blocks ?? []).filter(b => !hidden.has(b.id)), [edition, hidden]);
  const drilled = trails[writing] ?? NO_TRAILS;
  // The team the page is read as ("" for the organisation): its own storylines come first and are marked.
  const readerTeam = (reader ?? ORGANISATION) === ORGANISATION ? "" : readerName;
  // An edition read from a server that says nothing of storylines is drawn as it always was: its blocks, in order.
  const account = !!edition?.built && !!edition.storylines;
  const figures = useMemo(() => period?.measured ?? [], [period]);
  // Personalize the reading order only. Preserve the selected reader, written claims and source ids.
  const rank = useMemo(() => focusRank(profile.focus), [profile.focus]);
  const stories = useMemo(() => {
    const ordered = forReader(edition?.storylines ?? [], readerTeam);
    if (!profile.focus.length) return ordered;
    const byId = new Map(figures.map(f => [f.id, f]));
    const priority = (s: EditionStoryline) => rank(s.metric, s.head, s.stage_name,
      ...(s.figures ?? []).flatMap(id => [byId.get(id)?.metric, byId.get(id)?.label]));
    return ordered.sort((a, b) => priority(a) - priority(b));
  }, [edition, readerTeam, figures, profile.focus, rank]);
  const leadMetric = useMemo(() => {
    const guideLead = guide?.guide?.checks?.[0]?.metric;
    const measured = front.measures?.data?.period?.measured ?? [];
    let best = profile.focus.length;
    let lead = guideLead;
    for (const m of measured) {
      if (m.anchored || m.current == null) continue;
      const priority = rank(m.metric, m.name);
      if (priority < best) { best = priority; lead = m.metric; }
    }
    return lead;
  }, [guide, front.measures, profile.focus, rank]);
  const held = useMemo(() => new Set(stories.flatMap(s => s.blocks)), [stories]);
  const shownStory = openStory ?? stories[0]?.id ?? "";
  const pickStage = (id: string) => {
    setStage(id);
    const there = id ? stories.find(s => s.stage === id) : undefined;
    if (there) setOpenStory(there.id);
  };
  const sources = useMemo(() => ({ ...(edition?.sources ?? {}),
    ...Object.fromEntries(Object.values(drilled).flat().map(s => [s.source.id, s.source])) }), [edition, drilled]);
  const used = useMemo(() => {
    const ids = new Set<string>();
    blocks.map(b => drilled[b.id]?.at(-1)?.block ?? b).forEach(b => {
      if (b.source) ids.add(b.source);
      (b.chain ?? []).forEach(c => ids.add(c));
      [b.text, b.sub, b.title].forEach(t => (t ?? "").replace(/\{[^{}|]+\|([A-Za-z0-9_-]+)\}/g, (_m, id: string) => { ids.add(id); return ""; }));
    });
    return [...ids].map(id => sources[id]).filter(Boolean);
  }, [blocks, drilled, sources]);
  // The part as the ask names it, read as the card is drawn NOW: a drill taken after pointing is the one asked about.
  // Gone with the writing it was pointed in, or once its card is put away.
  const about = useMemo(() => {
    const written = asking && asking.writing === writing ? blocks.find(b => b.id === asking.card) : undefined;
    if (!asking || !written) return null;
    const drawn = drilled[written.id]?.at(-1)?.block ?? written;
    return { id: written.id, source: drawn.source, n: asking.n,
             words: partWords(written, drawn, drawn.source ? sources[drawn.source] : undefined) };
  }, [asking, writing, blocks, drilled, sources]);

  // The Briefing on screen is what the one Ask panel asks about while it is open: the edition, by the key its entry is
  // kept under, or the part "Ask about this" pointed at — the same grounding the page's own question box sent.
  const editionKey = period ? `${period.key}@${toServerReader(reader ?? ORGANISATION) || "_organisation"}` : "";
  const subject = useMemo<AskSubject | null>(() => {
    if (!editionKey) return null;
    if (about) return { kind: "editionPart", connectionId, noun: ["part", "parts"], period: editionKey, id: about.id,
                        source: about.source, words: about.words, schema: schema ?? null, drop: () => setAsking(null) };
    return { kind: "edition", connectionId, noun: ["part", "parts"], period: editionKey, covers: period?.covers ?? "",
             schema: schema ?? null };
  }, [editionKey, about, connectionId, schema, period?.covers]);
  useOnPage(canAsk ? subject : null);

  const onDecide = useCallback((action: string, block: EditionBlock) => {
    if (action === "not_now") { setHidden(h => new Set(h).add(block.id)); return; }
    const q = (block.text ?? "").replace(/\{([^{}|]+)\|[A-Za-z0-9_-]+\}/g, "$1");
    if (onDeepAnalysis) onDeepAnalysis(q);
    else if (subject) askInPanel(subject, `/agent ${q}`);   // a deep analysis, in the one conversation beside the page
  }, [onDeepAnalysis, subject]);

  const draw = (list: EditionBlock[], sideBySide = false) => !edition ? null : !sideBySide ? drawn(list) : (
    <div data-testid="edition-grid" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(440px, 1fr))", columnGap: 16, alignItems: "stretch" }}>
      {drawn(list)}
    </div>
  );
  const drawn = (list: EditionBlock[]) => !edition ? null : (
    <EditionBlocks blocks={list} sources={sources} figures={period?.measured ?? []} drillColumns={edition.drill_columns}
      currency={edition.currency_code ?? ""} connectionId={connectionId} schema={schema}
      onCite={onCite} onDrill={(card, b, c, sg) => void onDrill(card, b, c, sg)} onDrillBack={onDrillBack}
      onDecide={onDecide} drilling={drilling} trails={drilled}
      teams={teams} given={edition.given} onGive={(b, g) => void onGive(b, g)} giving={giving}
      onAsk={canAsk && period ? onAsk : undefined} asking={about?.id ?? ""}
      shared={{ controls, setControl: (id, v) => setControls(c => ({ ...c, [id]: v })), all: blocks }} />
  );
  const rangeControl = (
    <RangeControl value={range as RangeChoice} presets={[...PRESETS]}
      onChange={c => { if (c.preset !== "standing") setRange(c as BriefingRange); }} />
  );
  const readingAs = <Segmented label="Reading as" value={reader ?? ORGANISATION} onChange={chooseReader} options={readerOptions(groups)} />;
  // The shell owns the primary action. Standalone editions show it beside the explanation.
  const writeDoor = edition?.off || loading ? null : !hasGuide && guide ? (
    <Button size="sm" data-testid="title-draft-guide" disabled={!!busy} onClick={() => void draft()}
      title="Draft the guide from what the Explorer learned — one model call">
      {busy === "draft" ? "Drafting…" : "Draft the guide · 1 model call"}
    </Button>
  ) : hasGuide || (edition && !edition.built && error) ? (
    <Button size="sm" data-testid="title-write" disabled={!!busy} onClick={() => void write()}
      title="Measure the checks and investigate changes with up to 8 queries. Uses the model for about a minute.">
      {busy === "write" ? "Writing…" : `${edition?.built ? "Write it again" : writeLabel(periodWord, custom)} · uses the model`}
    </Button>
  ) : null;
  const mastheadDoors = (
    <>
      {!canvasId && edition?.off && <ScorecardLink connectionId={connectionId} />}
      {canSchedule && <Button size="sm" variant="ghost" onClick={() => setSchedule(!schedule)}>{schedule ? "Close schedule" : "Schedule"}</Button>}
      {!side && <Button size="sm" variant="ghost" onClick={() => setSide("sources")}>Sources &amp; guide</Button>}
      {shellRows && writeDoor}
    </>
  );

  return (
    // The layer around the Briefing does not scroll (it is overflow: hidden): the edition and the side panel each
    // scroll on their own, the panel staying beside whatever block is in view.
    <div data-testid="briefing-edition" style={{ display: "grid", gridTemplateColumns: side ? "minmax(0,1fr) 380px" : "minmax(0,1fr)",
                                                  height: "100%", minHeight: 0 }}>
      <article style={{ padding: "16px 22px 48px", minWidth: 0, height: "100%", overflowY: "auto" }}>
        <div style={{ width: "100%" }}>
          {/* The masthead. On the Briefing page it FOLDS into the shell's rows (2026-11-10, ROADMAP §6 item 64): the
              period beside the title, the range and the reader in the toolbar row, Schedule and Sources & guide with the
              page's actions. In a Data Canvas, whose title is the canvas's, it stays the page's own two rows. */}
          {shellRows ? (
            <>
              {period && <ChromeFacts><span>{period.covers}</span></ChromeFacts>}
              <ChromeToolbar>
                <div className="aug-toolbar-scope">{rangeControl}</div>
                <div className="aug-toolbar-scope"><span className="aug-fs-xs" style={{ color: "var(--t3)" }}>Reading as</span>{readingAs}</div>
              </ChromeToolbar>
              <ChromeActions>{mastheadDoors}</ChromeActions>
              {edition?.built && edition.generated_at && (
                <ChromeStatus><span>Written {utcDayWords(edition.generated_at, true)}</span></ChromeStatus>
              )}
            </>
          ) : (
            <>
              <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
                <h1 className="aug-fs-h2" style={{ fontWeight: 600, margin: 0, color: "var(--t1)" }}>The Briefing</h1>
                {period && <span className="aug-fs-sm" style={{ color: "var(--t3)" }}>{period.covers}</span>}
                <span style={{ marginLeft: "auto", display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                  {rangeControl}
                  {mastheadDoors}
                </span>
              </div>
              <div style={{ display: "flex", alignItems: "center", gap: 10, padding: "10px 0", flexWrap: "wrap" }}>
                <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>Reading as</span>
                {readingAs}
              </div>
            </>
          )}
          {canSchedule && schedule && <BriefSchedule connId={connectionId} />}
          {!edition?.off && (profile.perspective || profile.focus.length > 0) && (
            <div className="aug-fs-sm" style={{ color: "var(--t2)", marginBottom: 8, overflowWrap: "anywhere" }}>
              <strong>{profile.perspective || "Your focus"}</strong>
              {profile.focus.length > 0 && ` · ${profile.focus.join(" · ")}`}
            </div>
          )}
          {edition?.built && period && (
            <p className="aug-fs-xs" data-testid="edition-dateline" style={{ color: "var(--t3)", margin: "0 0 4px" }}>
              Written for <b style={{ color: "var(--t2)", fontWeight: 500 }}>{readerName}</b>, against {period.compared_with}.
              {edition.guide?.state === "draft" ? " Based on an unpublished guide." : ""}{" "}
              <Info>{`What changed in ${period.covers}. Every underlined number opens where it came from.`}</Info>
            </p>
          )}
          {edition?.built && period && edition.lag_now !== undefined && edition.lag_now !== period.lag_days && (
            <p className="aug-fs-xs" data-testid="edition-lag-moved" style={{ color: "var(--amb4)", margin: "0 0 4px" }}>
              Data lag changed from {countNoun(period.lag_days, "day")} to {countNoun(edition.lag_now, "day")} since writing.
              Write it again to refresh provisional figures.
            </p>
          )}
          {edition?.canvas && (
            <p className="aug-fs-xs" data-testid="edition-canvas"
              style={{ color: "var(--t2)", margin: "6px 0 4px", padding: "6px 10px", borderLeft: "2px solid var(--blue4)", background: "var(--bg-1)" }}>
              {edition.canvas.own
                ? <>This canvas reads <b style={{ color: "var(--t1)", fontWeight: 500 }}>{edition.canvas.tables.join(", ")}</b>, so its
                    edition is its own: {edition.canvas.checks_inside.length} of the guide&apos;s{" "}
                    {edition.canvas.checks_inside.length + edition.canvas.checks_outside.length} checks, and the model looks only at
                    these tables.{edition.built && edition.canvas.checks_outside.length > 0
                      ? ` Left out, because they read other tables: ${edition.canvas.checks_outside.join(", ")}.` : ""}</>
                : <>This canvas reads every table of {edition.canvas.dataset || "this dataset"}, so its Briefing is the dataset&apos;s own
                    edition — the one the Briefing page shows, written once.</>}
            </p>
          )}

          {/* The front: the lead figure, then the evidence ranked — then the written edition, as it was. Not in a canvas: the
              desk and the measured table are the connection's, and a canvas's edition reads only its own tables. */}
          {!canvasId && !edition?.off && (
            <BriefFrontView reads={front} connectionId={connectionId} leadMetric={leadMetric}
              parts={account ? ["alert", "targets"] : undefined} />
          )}
          {!canvasId && edition?.built && !edition.off && !account && (
            <h2 className="aug-fs-ui" data-testid="edition-heading" style={{ margin: "22px 0 4px", color: "var(--t1)", fontWeight: 600 }}>
              The edition
            </h2>
          )}
          {error && <p className="aug-fs-sm" style={{ color: "var(--amb4)" }}>{error}</p>}
          {edition?.off ? <BriefingOffNotice off={edition.off} connectionId={connectionId} />
          : loading ? <p className="aug-fs-sm" style={{ color: "var(--t3)", padding: "22px 0" }}>Reading the edition…</p>
          : !edition && error ? null
          : !hasGuide && guide ? (
            <section data-testid="edition-no-guide" style={{ padding: "16px 0" }}>
              <h2 className="aug-fs-ui" style={{ margin: "0 0 4px", color: "var(--t1)" }}>No Briefing guide yet</h2>
              <p className="aug-fs-sm" style={{ margin: "0 0 8px", color: "var(--t2)" }}>
                A guide sets priorities and readers for each edition.
              </p>
              {!shellRows && writeDoor}
            </section>
          ) : !edition?.built ? (
            <section data-testid="edition-unwritten" style={{ padding: "16px 0" }}>
              <h2 className="aug-fs-ui" style={{ margin: "0 0 4px", color: "var(--t1)" }}>
                {shellRows ? "Edition" : "Not written yet"} for {readerName}
              </h2>
              {ownCanvas && (
                <>
                  <p className="aug-fs-sm" style={{ margin: "0 0 10px" }}>
                    <b style={{ color: "var(--t1)", fontWeight: 500 }}>Measured here:</b> {ownCanvas.checks_inside.join(", ") || "none of the guide's checks"}.
                  </p>
                  {ownCanvas.checks_outside.length > 0 && (
                    <p className="aug-fs-sm" style={{ margin: "0 0 10px" }}>
                      <b style={{ color: "var(--t1)", fontWeight: 500 }}>Left out, because they read other tables:</b> {ownCanvas.checks_outside.join(", ")}.
                    </p>
                  )}
                </>
              )}
              <p className="aug-fs-sm" style={{ margin: "0 0 12px" }}>
                This edition will use {ownCanvas ? countNoun(ownCanvas.checks_inside.length, "check")
                  : guide?.guide ? countNoun(guide.guide.checks.length, "check") : "the guide's checks"} for {period?.covers ?? "this range"}
                {ownCanvas ? " on these tables only" : ""}. About a minute.{" "}
                <Info>{`The model reviews analyses, Explorer findings, decisions, Slack, email and documents. It can run up to 8 queries${ownCanvas ? " on these tables only" : ""} and start one deep analysis of an unexplained change. Every number is checked against its source.`}</Info>
              </p>
              {!shellRows && writeDoor}
            </section>
          ) : (
            <>
              {edition.drawn_by_code && (
                <p className="aug-fs-sm" data-testid="edition-by-code" style={{ color: "var(--amb4)", margin: "8px 0" }}>
                  This edition was drawn by code from what was measured: {edition.drawn_by_code}.
                </p>
              )}
              {!account ? draw(blocks) : (
                <>
                  {/* the opening: the edition's own lead, then what the storylines below amount to */}
                  {draw(blocks.filter(b => b.type === "lead"))}
                  <AccountTally stories={stories} unread={edition.account_unread} />

                  <SectionHead title="The business"
                    info={lineView === "stages"
                      ? "Every measured figure, on the part of the business it reads on. The band is its usual range and the mark is this range: filled when the platform calls the move, a ring when it reads outside but is not called or is still provisional. Green is the better way, amber the worse. Pick a part to open its storyline."
                      : "Measured figures by size of change, with reasons for missing values."}
                    right={!canvasId && (
                      <Segmented label="The business as" value={lineView} onChange={v => setLineView(v as "stages" | "table")}
                        options={[{ value: "stages", label: "By part" }, { value: "table", label: "Measured table" }]} />
                    )} />
                  {lineView === "stages" || canvasId
                    ? <BusinessLine stages={edition.stages ?? []} figures={figures} chosen={stage} onChoose={pickStage} />
                    : <BriefFrontView reads={front} connectionId={connectionId} leadMetric={leadMetric}
                        parts={["short", "lead", "ranked"]} />}

                  <SectionHead title="Storylines"
                    info="One per part of the business where a figure left its usual range, and one per decision of the Record this edition cites. Each says who owns it, what it is worth, the decision on it and when it is checked — or which is missing."
                    right={stage ? <Button size="xs" variant="outline" onClick={() => setStage("")}>Every part</Button> : undefined} />
                  <Storylines stories={stories} figures={figures} period={periodWord} readerName={readerTeam} teams={teams}
                    open={shownStory} onOpen={setOpenStory} stage={stage} onCite={onCite} busy={owning}
                    renderBlocks={ids => draw(blocks.filter(b => ids.includes(b.id)), true)}
                    onOwner={(st, o) => void onOwner(st, o)} onDecide={setDeciding} />

                  {blocks.some(b => b.type !== "lead" && !held.has(b.id)) && (
                    <>
                      <SectionHead title="Also in this edition" info="What the edition wrote that belongs to no storyline." />
                      {draw(blocks.filter(b => b.type !== "lead" && !held.has(b.id)), true)}
                    </>
                  )}

                  <SectionHead title="The record" />
                  <RecordLedgers figures={figures} edition={edition} desk={canvasId ? undefined : front.desk} connectionId={connectionId} notRead={notRead} />
                </>
              )}
              {!account && (!!edition.withheld?.length || !!edition.left_out?.length || notRead.length > 0) && (
                <section data-testid="edition-withheld" className="aug-fs-xs" style={{ color: "var(--t3)", marginTop: 24 }}>
                  {edition.withheld?.map((w, i) => (
                    <div key={`w-${i}`}>Held back{w.sentence ? `: “${w.sentence}”` : " a block"} — {w.why}</div>
                  ))}
                  {edition.left_out?.map((l, i) => <div key={`l-${i}`}>Left out: {l}</div>)}
                  {notRead.map((n, i) => <div key={`n-${i}`}>Not read: {n.label} — {n.reason}</div>)}
                </section>
              )}
              {canAsk && period && (
                <div data-testid="edition-ask" style={{ marginTop: 22 }}>
                  <Button size="sm" variant="secondary" onClick={() => openAskPanelOn(connectionId)}
                    title="Asked in the Ask panel, beside this page: it reads this edition, and goes in depth when a question needs it">
                    Ask about this Briefing
                  </Button>
                </div>
              )}
              <div className="aug-fs-xs" style={{ display: "flex", gap: 10, alignItems: "center", marginTop: 18, color: "var(--t3)" }}>
                <Button size="sm" variant="secondary" disabled={!!busy} onClick={() => void write()}
                  title="Measure again, look again and write again">
                  {busy === "write" ? "Looking into it and writing…" : "Write it again"}
                </Button>
                <span data-testid="edition-written">
                  written {when(edition.generated_at)}{" "}
                  <Info>{`${edition.model_steps ?? 0} model steps · ${edition.queries ?? 0} queries of its own${edition.known ? ` · read ${countNoun(edition.known.analyses, "deep analysis", "deep analyses")}, ${countNoun(edition.known.findings, "finding")}, ${countNoun(edition.known.decisions, "decision")} and ${countNoun(edition.known.discussions ?? 0, "discussion")}` : ""}${edition.known?.started ? " · started a deep analysis" : ""} · guide v${edition.guide?.version ?? "?"}`}</Info>
                </span>
              </div>
            </>
          )}
        </div>
      </article>
      <DecideDialog story={deciding} figure={figures.find(f => f.id === deciding?.anchor)} connectionId={connectionId} schema={schema}
        start={period?.start} end={period?.end} readerName={readerTeam} onClose={() => setDeciding(null)}
        onDone={() => { setDeciding(null); toast.success("Booked in the Record"); void reread(); }} />
      {side && (
        <aside aria-label="Sources and guide" style={{ borderLeft: RULE, background: "var(--bg-1)", height: "100%", minHeight: 0,
                                                       display: "flex", flexDirection: "column" }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8, padding: "10px 14px 6px" }}>
            <Segmented label="Side panel" value={side} onChange={v => setSide(v as "sources" | "guide")}
              options={[{ value: "sources", label: "Sources" }, ...(hasGuide ? [{ value: "guide", label: "Guide" }] : [])]} />
            <Button size="xs" variant="ghost" style={{ marginLeft: "auto" }} onClick={() => setSide("")}>Hide</Button>
          </div>
          <div style={{ flex: 1, minHeight: 0, overflowY: "auto", padding: side === "sources" ? "14px 16px 30px" : 0 }}>
            {side === "guide" && guide ? (
              <BriefingGuidePanel connectionId={connectionId} schema={schema} guide={guide} onChange={setGuide}
                readerId={toServerReader(reader ?? ORGANISATION)} onHide={() => setSide("sources")} />
            ) : (
              <EditionEvidence source={picked ? sources[picked] ?? null : null} used={used} onPick={setPicked} onClose={() => setPicked("")} />
            )}
          </div>
        </aside>
      )}
    </div>
  );
}
