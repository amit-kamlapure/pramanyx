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
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import type { IssuePart } from "./WorkspaceIssue";
import { useEditionDay } from "./useEditionDay";
import { dailyFigures } from "./dailyFigures";
import { Pinned, useHomePins } from "@/components/home/ProfileWidgets";
import { FollowThrough } from "./FollowThrough";
import { EditionApp } from "./EditionApp";
import type { BriefRecipe } from "@/components/dashboards/EditionReport";
import { FormDialog } from "@/components/ui/dialog";
import { DailyFront } from "./DailyFront";
import { focusRank } from "@/components/brief/focus";
import { useExperience } from "@/lib/profiles";
import { BriefingGuidePanel } from "@/components/brief/BriefingGuidePanel";
import { BriefingOffNotice } from "@/components/brief/BriefingOff";
import { Info, RecordLedgers, StoryDecision } from "@/components/brief/BriefAccount";
import { BriefFrontView, useBriefFront } from "@/components/brief/BriefFront";
import { DecideDialog } from "@/components/brief/DecideDialog";
import { ScorecardLink } from "@/components/brief/BriefTargets";
import { BriefSchedule } from "@/components/brief/BriefSchedule";
import { RangeControl, type RangeChoice } from "@/components/brief/BriefRange";
import { ReportModules } from "@/components/dashboards/ReportModules";
import { EditionEvidence } from "@/components/brief/blocks/EditionEvidence";
import { Button } from "@/components/ui/button";
import { ChromeActions, ChromeFacts, ChromeStatus, ChromeToolbar, useInShell, usePageChrome } from "@/components/shell/PageChrome";
import { Segmented } from "@/components/ui/segmented";
import { toast } from "@/components/ui/toast";
import {
  draftBriefingGuide, drillBriefingEdition, getGroups, giveBriefingDecision, putMyPreference, readBriefingEdition,
  readBriefingGuide, setMetricOwner, writeBriefingEdition, writeWorkspaceEdition,
  type AccessGroup, type BriefingEdition as Edition, type BriefingGuideResponse, type EditionBlock,
  type EditionStoryline,
} from "@/lib/api";
import { openAskPanelOn } from "@/lib/askPanel";
import { askInPanel, useOnPage, type AskSubject } from "@/lib/askSubject";
import { forReader } from "@/lib/briefingAccount";
import { countNoun, formatTimestamp, utcDayWords } from "@/lib/format";
import { onBriefScheduleAsked, wantsBriefSchedule } from "@/lib/schedules";
import { ORGANISATION, drillLabel, fromServerReader, partWords, readerOptions, toServerReader, writeLabel, type DrillStep } from "@/lib/briefingEdition";

const PRESETS = ["yesterday", "last_week", "last_month", "last_year"] as const;
// the one rule kept: the edition | side panel split, two panes worked side by side, in --divide (2026-11-20, borders
// are the exception); the panel's head and the withheld note part by space
const RULE = "1px solid var(--divide)";
const NO_TRAILS: Record<string, DrillStep[]> = {};

const when = (iso?: string): string => (iso ? formatTimestamp(iso, "short") : "");

interface EditionProps {
  part?: IssuePart;
  workspaceWide?: boolean;
  connectionId: string;
  schema?: string;
  workspaceId?: string;
  /** A Data Canvas: its own edition, reading only the canvas's tables. */
  canvasId?: string;
  /** Hand a question to deep analysis (the Data Canvas). */
  onDeepAnalysis?: (q: string) => void;
}

export function BriefingEdition(props: EditionProps) {
  const { ready, allows, scope, profile } = useExperience();
  const profileKey = profile?.briefing_group ?? "";
  if (!ready || !allows("intelligence") || (props.canvasId && !allows("canvases"))) return null;
  return <ReaderEdition key={[scope, props.connectionId, props.schema, props.canvasId, profileKey].join("|")} {...props} />;
}

function ReaderEdition({ connectionId, schema, workspaceId, canvasId, onDeepAnalysis, part, workspaceWide }: EditionProps) {
  const { profile, actor, reporting, allows, workspace } = useExperience();
  const pins = useHomePins(!canvasId && !!profile.pins?.length);
  const linked = pins.shown.filter(p => p.conn === connectionId || (!p.conn && p.kind === "agent"));
  const canAsk = allows("chat");
  const canSchedule = !canvasId && allows("schedules");
  const [localRange, setLocalRange] = useState<BriefRecipe["range"]>({ preset: canvasId ? "last_week" : "yesterday" });
  const range = part?.range ?? localRange;
  const setRange = part?.openRange ?? setLocalRange;
  const daily = !canvasId && range.preset === "yesterday";
  const [refresh, setRefresh] = useState(0);
  const day = useEditionDay(!canvasId && !part);
  /** The reader asked for: undefined = the person's own, which the server resolves. */
  const [asked, setAsked] = useState<string | undefined>(undefined);
  /** The reader on screen — the one asked for, or the one the server said it read for. */
  const [reader, setReader] = useState<string | undefined>(part?.reader);
  const [localGroups, setGroups] = useState<AccessGroup[]>([]);
  const groups = part?.groups ?? localGroups;
  const [edition, setEdition] = useState<Edition | null>(part?.edition ?? null);
  const [guide, setGuide] = useState<BriefingGuideResponse | null>(part?.guide ?? null);
  const [loading, setLoading] = useState(!part);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  // Closed until asked for (the user, 2026-11-12: "Keep the Source/Guide panel in Briefing collapsed by default"): the
  // page takes the whole width, and a cited number, a block's "source" or the Sources & guide button opens it.
  const [localSide, changeSide] = useState<"sources" | "guide" | "">("");
  const side = part ? (part.showGuide ? localSide || "sources" : "") : localSide;
  const setSide = (next: "sources" | "guide" | "") => {
    if (!next) part?.closeGuide();
    changeSide(next);
  };
  const joined = !!part;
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
  const [schedule, setSchedule] = useState(() => !joined && wantsBriefSchedule());
  useEffect(() => joined ? undefined : onBriefScheduleAsked(setSchedule), [joined]);
  const [openStory, setOpenStory] = useState("");
  const [deciding, setDeciding] = useState<EditionStoryline | null>(null);
  const [owning, setOwning] = useState("");
  /** The control blocks' choices, held here because one edition is drawn in several places (`ReportModules.shared`). */
  const [controls, setControls] = useState<Record<string, string>>({});
  // The front's reads — the measured table and the desk — made once and drawn where the page puts each part.
  const front = useBriefFront(connectionId, range, schema, workspaceId, !!canvasId || !!edition?.off, refresh + day);
  // On the Briefing page (not a canvas) the shell draws the masthead's rows; the title says whether an edition is written.
  const shellRows = useInShell() && !canvasId && !joined;
  usePageChrome(shellRows ? {
    title: profile.labels.intelligence || "The Briefing",
    status: edition?.off ? { label: "Turned off" }
      : busy === "write" ? { label: "Writing…", tone: "info" }
      : edition?.drawn_by_code ? { label: "Figures only", tone: "warning", title: edition.drawn_by_code }
      : edition?.built ? { label: edition.remit ? "Model driven" : "Edition written", tone: "success", title: edition.generated_at ? `Written ${formatTimestamp(edition.generated_at, "short")}` : undefined }
      : daily ? undefined : edition ? { label: "Not written yet" } : undefined,
  } : {});

  useEffect(() => {
    if (joined) return;
    let alive = true;
    getGroups().then(c => { if (alive) setGroups(c.groups); }).catch(() => { /* readers fall back to the organisation */ });
    return () => { alive = false; };
  }, [joined]);

  const loadGuide = useCallback(async () => {
    try { setGuide(await readBriefingGuide(connectionId, schema)); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); }
  }, [connectionId, schema]);
  useEffect(() => { if (!joined) void loadGuide(); }, [loadGuide, joined]);

  // A READ: the edition last written for this range and reader. Never a write.
  useEffect(() => {
    if (joined) return;
    let alive = true;
    setLoading(true);
    setEdition(null);
    setError("");
    setPicked("");
    setOpenStory("");
    setHidden(new Set());
    setControls({});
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
  }, [connectionId, schema, workspaceId, canvasId, range, asked, refresh, day, joined]);

  // A deep analysis the edition started finishes in the background: while one runs, the page reads the edition again
  // every 30 seconds (a read — nothing is written or spent) and draws its verdict when it lands.
  const running = useMemo(() => Object.values(edition?.sources ?? {}).some(s => s.kind === "analysis" && s.status === "running"),
    [edition]);
  useEffect(() => {
    if (!running || busy === "write") return;
    let active = true;
    const t = setInterval(() => {
      readBriefingEdition(connectionId, range, toServerReader(reader ?? ORGANISATION), schema, workspaceId, canvasId)
        .then(e => { if (active && e.built) setEdition(e); }).catch(() => { /* the next read tries again */ });
    }, 30_000);
    return () => { active = false; clearInterval(t); };
  }, [busy, running, connectionId, range, reader, schema, workspaceId, canvasId]);

  const chooseReader = (v: string) => {
    setReader(v);
    setAsked(v);
    if (!profile.briefing_group) putMyPreference("briefing_reader", toServerReader(v)).catch(() => toast.error("Your reader could not be kept; it holds for this visit"));
  };

  const write = async () => {
    setBusy("write");
    try {
      if (workspaceWide && workspaceId) {
        await writeWorkspaceEdition(workspaceId, range, toServerReader(reader ?? ORGANISATION));
        setRefresh(n => n + 1);
      } else setEdition(await writeBriefingEdition(connectionId, range, toServerReader(reader ?? ORGANISATION), schema, workspaceId, canvasId));
      setHidden(new Set());
      setControls({});
      setPicked("");
      setOpenStory("");
    }
    catch (e) { toast.error(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(""); }
  };

  const draft = async () => {
    setBusy("draft");
    try {
      setGuide(await draftBriefingGuide(connectionId, schema));
      if (part) part.refresh(); else if (daily) setRefresh(n => n + 1);
    }
    catch (e) { toast.error(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(""); }
  };

  const onCite = (id: string) => { part?.openGuide(); setPicked(id); changeSide("sources"); };

  // A drill that lands after the range or the reader moved on files under the writing it was asked of, never this one.
  const writing = edition?.generated_at ?? "";
  const page = useRef<HTMLElement>(null);
  useEffect(() => {
    if (page.current) page.current.scrollTop = 0;
  }, [writing, range, reader]);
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
  const periodWord = period?.period ?? (daily ? "day" : "week");
  const custom = range.preset === "custom";
  const readerName = readerOptions(groups).find(o => o.value === (reader ?? ORGANISATION))?.label ?? "The organisation";
  const teams = useMemo(() => groups.filter(g => g.kind === "function").map(g => ({ id: g.id, name: g.name }))
    .sort((a, b) => a.name.localeCompare(b.name)), [groups]);
  const roleGuide = guide?.guide?.readers?.find(r => r.group_id === toServerReader(reader ?? ORGANISATION));
  const watched = edition?.remit?.checks ?? roleGuide?.check_ids ?? [];
  const watchNames = watched.map(id => period?.measured?.find(f => f.id === id)?.label ??
    guide?.guide?.checks?.find(c => c.id === id)?.label).filter((name): name is string => !!name);
  const hasGuide = !!guide?.available;
  const latestGuideVersion = guide?.published_version ?? guide?.version?.version;
  const guideChanged = edition?.built && edition.guide?.version != null && latestGuideVersion != null
    && edition.guide.version !== latestGuideVersion;
  // What the edition did not read, each with why. A row with no reason is one of the guide's own notes for reading the
  // data (LuxExperience's ten, 2026-11-04: "Join on the full id"): the guide panel lists those, and a reader needs neither.
  // Failed proposals belong to the versioned guide. Keep gaps in actual measurements here.
  const dropped = guideChanged || latestGuideVersion !== guide?.version?.version ? [] : guide?.guide?.dropped ?? [];
  const notRead = (edition?.not_read ?? []).filter(n => n.reason &&
    !dropped.some(d=>d.label===n.label && d.reason===n.reason));
  const ownCanvas = edition?.canvas?.own ? edition.canvas : null;
  const blocks = useMemo(() => (edition?.blocks ?? []).filter(b => !hidden.has(b.id)), [edition, hidden]);
  const drilled = trails[writing] ?? NO_TRAILS;
  // The team the page is read as ("" for the organisation): its own storylines come first and are marked.
  const readerTeam = (reader ?? ORGANISATION) === ORGANISATION ? "" : readerName;
  const showRole = !edition?.off && !!readerTeam && !loading;
  // An edition read from a server that says nothing of storylines is drawn as it always was: its blocks, in order.
  const account = !!edition?.built && !!edition.storylines;
  const figures = useMemo(() => period?.measured ?? [], [period]);
  // Adjust the reading order only. Preserve the selected reader, written claims and source ids.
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
    const guideLead = guide?.guide?.checks?.find(c => c.id === roleGuide?.check_ids[0])?.metric || guide?.guide?.checks?.[0]?.metric;
    const measured = front.measures?.data?.period?.measured ?? [];
    let best = profile.focus.length;
    let lead = guideLead;
    for (const m of measured) {
      if (m.anchored || m.current == null) continue;
      const priority = rank(m.metric, m.name);
      if (priority < best) { best = priority; lead = m.metric; }
    }
    return lead;
  }, [guide, roleGuide, front.measures, profile.focus, rank]);
  const frontRead = daily && !loading && !edition?.off ? front.measures?.data : null;
  const rows = frontRead && !edition?.built ? dailyFigures(frontRead, leadMetric)
    .sort((a,b) => (watched.includes(a.id) ? watched.indexOf(a.id) : watched.length)
      - (watched.includes(b.id) ? watched.indexOf(b.id) : watched.length)) : [];
  const guideOnly = daily && !edition?.built && hasGuide;
  const dailyIssue = daily && rows.length > 0;
  const activeStory = stories.find(s=>s.id===openStory);
  const reportScope = useMemo(()=>({connection:connectionId, workspace:workspaceId || workspace, schema, canvas:canvasId,
    reader:toServerReader(reader ?? ORGANISATION), range}), [connectionId,workspaceId,workspace,schema,canvasId,reader,range]);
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
  useOnPage(canAsk && (!part || part.active) ? subject : null);

  const onDecide = useCallback((action: string, block: EditionBlock) => {
    if (action === "not_now") { setHidden(h => new Set(h).add(block.id)); return; }
    const q = (block.text ?? "").replace(/\{([^{}|]+)\|[A-Za-z0-9_-]+\}/g, "$1");
    if (onDeepAnalysis) onDeepAnalysis(q);
    else if (subject) askInPanel(subject, `/agent ${q}`);   // a deep analysis, in the one conversation beside the page
  }, [onDeepAnalysis, subject]);

  const drawn = (list: EditionBlock[], actions?: React.ReactNode) => !edition ? null : (
    <ReportModules actions={actions} sourceOrder={used.map(s => s.id)} period={periodWord} blocks={list} sources={sources} figures={period?.measured ?? []} drillColumns={edition.drill_columns}
      currency={edition.currency_code ?? ""} connectionId={connectionId} schema={schema}
      onCite={onCite} onDrill={(card, b, c, sg) => void onDrill(card, b, c, sg)} onDrillBack={onDrillBack}
      onDecide={onDecide} drilling={drilling} trails={drilled}
      teams={teams} given={edition.given} onGive={(b, g) => void onGive(b, g)} giving={giving}
      onAsk={canAsk && period ? onAsk : undefined} asking={about?.id ?? ""}
      shared={{ controls, setControl: (id, v) => setControls(c => ({ ...c, [id]: v })), all: blocks }} />
  );

  const rangeControl = (
    <RangeControl value={range as RangeChoice} presets={[...PRESETS]} disabled={!!busy}
      onChange={c => { if (c.preset !== "standing") setRange(c as BriefRecipe["range"]); }} />
  );
  const readingAs = <Segmented label="Reading as" value={reader ?? ORGANISATION} disabled={!!busy} onChange={chooseReader} options={readerOptions(groups)} />;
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
      {!side && <Button size="sm" variant="ghost" onClick={() => setSide(guideOnly ? "guide" : "sources")}>Sources &amp; guide</Button>}
      {shellRows && writeDoor}
    </>
  );

  const application = edition?.built && (
    <EditionApp part={part} edition={edition} scope={reportScope} blocks={blocks} draw={drawn} stories={stories}
                followThrough={(!part || part.follow) && !canvasId && allows("record") && <FollowThrough key={connectionId} connection={connectionId} actor={actor} team={readerTeam}
                reports={reporting?.reports} watch={[...profile.focus, ...watchNames]} revision={edition} />}
                onStory={setOpenStory} openRange={busy ? undefined : (start,end) => setRange({preset:"custom", start, end})} />
  );
  const dialogs = <>
      {activeStory && <FormDialog title="Ownership and decision" open onOpenChange={v=>{if(!v) setOpenStory("")}} width={900}>
        <StoryDecision key={activeStory.id} story={activeStory} figures={figures} period={periodWord} readerName={readerTeam} teams={teams}
          onCite={id=>{setOpenStory("");onCite(id)}} busy={owning}
          onOwner={(st,o)=>void onOwner(st,o)}
          onDecide={st=>{setOpenStory("");setDeciding(st)}} />
      </FormDialog>}
      <DecideDialog story={deciding} figure={figures.find(f => f.id === deciding?.anchor)} connectionId={connectionId} schema={schema}
        start={period?.start} end={period?.end} readerName={readerTeam} onClose={() => setDeciding(null)}
        onDone={() => { setDeciding(null); toast.success("Booked in the Record"); void reread(); }} />
  </>;
  const panel = side && (
        <aside aria-label="Sources and guide" style={{ borderLeft: RULE, background: "var(--bg-1)", height: "100%", minHeight: 0,
                                                       display: "flex", flexDirection: "column" }}>
          {part?.navigation}
          <div style={{ display: "flex", alignItems: "center", gap: 8, padding: "10px 14px 6px" }}>
            {!guideOnly && <Segmented label="Side panel" value={side} onChange={v => setSide(v as "sources" | "guide")}
              options={[{ value: "sources", label: "Sources" }, ...(hasGuide ? [{ value: "guide", label: "Guide" }] : [])]} />}
            <Button size="xs" variant="ghost" style={{ marginLeft: "auto" }} onClick={() => setSide("")}>Hide</Button>
          </div>
          <div style={{ flex: 1, minHeight: 0, overflowY: "auto", padding: !guideOnly && side === "sources" ? "14px 16px 30px" : 0 }}>
            {(side === "guide" || guideOnly || !hasGuide) && (showRole || guideChanged || profile.perspective || profile.focus.length>0) && (
              <div style={{ padding: "12px 16px", borderBottom: RULE, overflowWrap: "anywhere" }}>
                {(profile.perspective || profile.focus.length > 0) && <p>{profile.perspective || "Your focus"} · {profile.focus.join(" · ")}</p>}
                {showRole && <details className="aug-fs-sm" style={{color:"var(--t2)", marginBottom:12}}>
                  <summary>{readerTeam} · {watchNames.join(" · ") || "Shared business checks"}</summary>
                  <p>{edition?.remit?.watches || roleGuide?.watches || "Set priorities in the Briefing guide."}</p>
                  {reporting && <p>{[reporting.title, reporting.manager && "Reports to " + reporting.manager,
                    reporting.reports.length ? reporting.reports.length + " direct reports" : ""].filter(Boolean).join(" · ")}</p>}
                  {!!linked.length && <Pinned {...pins} shown={linked} total={linked.length} />}
                  <p>Major exceptions appear for every team. Switching readers keeps your existing access.</p>
                </details>}
                {guideChanged && <p role="status" className="aug-fs-sm">The guide has changed. Write the edition again to apply the latest priorities.</p>}
              </div>
            )}
            {(side === "guide" || guideOnly) && guide ? (
              <BriefingGuidePanel teams={teams} connectionId={connectionId} schema={schema} guide={guide} onChange={next => { setGuide(next); if (part) part.refresh(); else if (daily) setRefresh(n => n + 1); }}
                readerId={toServerReader(reader ?? ORGANISATION)} />
            ) : (
              <>
              <EditionEvidence source={picked ? sources[picked] ?? null : null} used={used} onPick={setPicked} onClose={() => setPicked("")} />
              {!picked && edition?.built && <>
                {edition.continuity && !edition.continuity.issues?.length &&
                  <p className="aug-fs-sm">{edition.continuity.unavailable ? "Earlier reporting was unavailable." :
                    "No earlier reports informed this edition. Figures were measured directly for the selected period."}</p>}
                {account && <RecordLedgers figures={figures} edition={edition} desk={canvasId ? undefined : front.desk} connectionId={connectionId} notRead={notRead} />}
              {!account && (!!edition.withheld?.length || !!edition.left_out?.length || notRead.length > 0) && (
                <section data-testid="edition-withheld" className="aug-fs-xs" style={{ color: "var(--t3)", marginTop: 24 }}>
                  {edition.withheld?.map((w, i) => (
                    <div key={`w-${i}`}>Held back{w.sentence ? `: “${w.sentence}”` : " a block"} — {w.why}</div>
                  ))}
                  {edition.left_out?.map((l, i) => <div key={`l-${i}`}>Left out: {l}</div>)}
                  {notRead.map((n, i) => <div key={`n-${i}`}>Not read: {n.label} — {n.reason}</div>)}
                </section>
              )}
                {!canvasId && <ScorecardLink connectionId={connectionId} />}
              </>}
              </>
            )}
          </div>
        </aside>
  );

  if (part) return (
    <div onClickCapture={part.activate} onFocusCapture={part.activate}>
      {error && <p role="alert">{error}</p>}
      {application || <>
        <p className="aug-label">{part.source.name} · {schema} · {period?.covers}</p>
        <BriefFrontView reads={front} connectionId={connectionId} leadMetric={leadMetric} parts={["short", "targets", "ranked"]} />
      </>}
      {dialogs}
      {canSchedule && part.schedule && <FormDialog title="Schedule workspace Briefing" open onOpenChange={v => { if (!v) part.closeGuide(); }}>
        <BriefSchedule workspaceId={workspaceId} onGenerated={part.refresh} key={editionKey} connId={connectionId} daily={daily} schema={schema}
          group={toServerReader(reader ?? ORGANISATION)} team={readerName}
          cadence={periodWord === "month" || periodWord === "year" || periodWord === "day" ? periodWord : "week"} />
      </FormDialog>}
      {side && !part.schedule && part.active && <FormDialog title="Sources & guide" open onOpenChange={v => { if (!v) setSide(""); }}>
        {!hasGuide && writeDoor}
        {panel}
      </FormDialog>}
    </div>
  );

  return (
    // The layer around the Briefing does not scroll (it is overflow: hidden): the edition and the side panel each
    // scroll on their own, the panel staying beside whatever block is in view.
    <div data-testid="briefing-edition" style={{ display: "grid", gridTemplateColumns: side ? "minmax(0,1fr) 380px" : "minmax(0,1fr)",
                                                  height: "100%", minHeight: 0 }}>
      <article ref={page} style={{ padding: "16px 22px 48px", minWidth: 0, height: "100%", overflowY: "auto" }}>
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
          {canSchedule && schedule && (!workspaceWide || (!loading && reader !== undefined)) && <BriefSchedule workspaceId={workspaceWide ? workspaceId : undefined}
            onGenerated={() => setRefresh(n => n + 1)} key={editionKey} connId={connectionId} daily={daily} schema={schema}
            group={toServerReader(reader ?? ORGANISATION)} team={readerName}
            cadence={periodWord === "month" || periodWord === "year" || periodWord === "day" ? periodWord : "week"} />}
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

          {!edition?.built && frontRead?.daily_error && <p role="status">{frontRead.daily_error}</p>}
          {frontRead && rows.length > 0 && (
            <DailyFront read={frontRead} rows={rows} key={frontRead.period.start} openGuide={hasGuide ? () => setSide("guide") : undefined} />
          )}
          {frontRead?.daily && !rows.length && !edition?.built && frontRead.daily.missing.map(m =>
            <p key={m.id}>{m.label} unavailable · {m.reason}</p>)}
          {!canvasId && !edition?.built && !edition?.off && (!daily || front.measures) && (
            <BriefFrontView reads={front} connectionId={connectionId} leadMetric={leadMetric}
              parts={dailyIssue ? ["alert", "targets"] : undefined} />
          )}
          {dailyIssue && !edition?.built && !edition?.off &&
            <details className="aug-fs-sm"><summary style={{cursor: "pointer"}}>
              {frontRead?.daily ? "Related findings and decisions" : "Metric details, findings and decisions"}
            </summary>
              <BriefFrontView reads={front} connectionId={connectionId} leadMetric={leadMetric}
                parts={frontRead?.daily ? ["desk"] : ["lead", "ranked", "desk"]} />
            </details>}
          {error && <p className="aug-fs-sm" style={{ color: "var(--amb4)" }}>{error}</p>}
          {edition?.off ? <BriefingOffNotice off={edition.off} connectionId={connectionId} />
          : loading ? <p className="aug-fs-sm" style={{ color: "var(--t3)", padding: "22px 0" }}>Reading the edition…</p>
          : !edition && error ? null
          : daily && !edition?.built && (rows.length > 0 || front.measures === null) ? (
            !front.measures ? <p>Reading the latest figures…</p> : !shellRows && writeDoor
          ) : !hasGuide && guide ? (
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
                  The analysis didn’t finish. Showing measured figures only. <Info>{edition.drawn_by_code}</Info>
                </p>
              )}
              {application}
              {canAsk && period && (
                <div data-testid="edition-ask" style={{ marginTop: 22 }}>
                  <Button size="sm" variant="secondary" onClick={() => openAskPanelOn(connectionId)}
                    title="Asked in the Ask panel, beside this page: it reads this edition, and goes in depth when a question needs it">
                    Ask about this Briefing
                  </Button>
                </div>
              )}
              <div className="aug-fs-xs" style={{ display: "flex", gap: 10, alignItems: "center", marginTop: 18, color: "var(--t3)" }}>
                {!shellRows && <Button size="sm" variant="secondary" disabled={!!busy} onClick={() => void write()}
                  title="Measure again, look again and write again">
                  {busy === "write" ? "Looking into it and writing…" : "Write it again"}
                </Button>}
                <span data-testid="edition-written">
                  {edition.drawn_by_code ? "Measured" : "Written"} {when(edition.generated_at)}{" "}
                  <Info>{`${edition.model_steps ?? 0} model steps · ${edition.queries ?? 0} ${edition.queries === 1 ? "query" : "queries"} of its own${edition.known ? ` · read ${countNoun(edition.known.analyses, "deep analysis", "deep analyses")}, ${countNoun(edition.known.findings, "finding")}, ${countNoun(edition.known.decisions, "decision")} and ${countNoun(edition.known.discussions ?? 0, "discussion")}` : ""}${edition.known?.started ? " · started a deep analysis" : ""} · guide v${edition.guide?.version ?? "?"}`}</Info>
                </span>
              </div>
            </>
          )}
        </div>
      </article>
      {dialogs}
      {panel}
    </div>
  );
}
