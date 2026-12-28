"use client";

/**
 * BriefingDashboards — a person's dashboards, the Dashboards tab beside the Briefing (Arc CT, CT-7 to
 * CT-10; ROADMAP §3.50).
 *
 * The Briefing is the connection's: what the platform found for a period. A dashboard is a
 * person's own: the standing set of cards they keep watching for an area — returns, pricing,
 * marketing — and they may keep as many as they like (§6 item 36(i)–(l)). The user: "The
 * dashboard should be a tab inside the Briefing.. as simple as that" — so it is a tab of the
 * Intelligence workspace, next to the Briefing, and the Briefing's page no longer draws one.
 *
 * Opening it loads no Briefing and asks no model, and it needs no exploration: a dashboard is made
 * of cards, not of findings.
 *
 * What it does, and what each costs:
 *   - draws the chosen dashboard for a period of its own — the latest month when ranges are on,
 *     "As written" otherwise — each figure against the period it is compared with: no model;
 *   - arranges it by hand, each save a version: no model;
 *   - starts "My dashboard" from the cards pinned before dashboards had names: no model;
 *   - moves a dashboard that lived in a Data Canvas here: no model;
 *   - drafts a new dashboard for an area the person names: ONE short model run, said so on the
 *     button. The draft is shown as its outline, can be adjusted, and is kept or discarded.
 *
 * A dashboard opens to be read (Arc AP-1) — the strip, then one bar: its period, its
 * history and Edit — and Edit opens the builder (`DashboardBuilder`): the dashboard between its layout and the setup of
 * what is chosen, the rail folded to its icons until Done. Every change there is drawn at once and kept as one version
 * a moment after a burst of them, with undo and redo. No model; a change asked in words is the one exception, as here.
 */
import { forgetAnswers } from "@/components/dashboards/QueryViewPiece";
import { DASHBOARD_CHANGED } from "@/components/chat/DashboardChangeCard";
import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from "react";

import { NewCardComposer } from "@/components/brief/NewCardComposer";
import type { RangeChoice } from "@/components/brief/BriefRange";
import type { CardState } from "@/components/brief/PinnedCardBody";
import { DashboardArrange, type CardLine } from "@/components/dashboards/DashboardArrange";
import { DashboardBuilder, EditBar, type CanvasTools } from "@/components/dashboards/DashboardBuilder";
import { cardHolds as holdsOf } from "@/lib/dashboards/cardHolds";
import { updateCard, type QueryShown, type QueryShownAs, type StoredCard } from "@/lib/api";
import { copyStoredCard } from "@/lib/dashboards/copyCard";
import { ComposedDashboard, type DashboardDoors, type PeriodDoor, type ReadState } from "@/components/dashboards/ComposedDashboard";
import { CustomAppFrame, CustomAppView } from "@/components/apps/CustomAppView";
import { NewCustomApp } from "@/components/apps/NewCustomApp";
import { FindingPicker } from "@/components/dashboards/FindingPicker";
import { ObjectDashboardStarter } from "@/components/dashboards/ObjectDashboardStarter";
import { PackTemplatePicker } from "@/components/dashboards/PackTemplatePicker";
import { OntologyPieceComposer } from "@/components/dashboards/OntologyPieceComposer";
import { PiecePicker, type HandOff } from "@/components/dashboards/PiecePicker";
import { useKeepPreview } from "@/components/dashboards/useKeepPreview";
import { PLACE_SIZE, PLACE_WORDS, intoBox, madeIn, type PlaceKind, type PlacedBox } from "@/lib/dashboards/placing";
import { QuerySetup } from "@/components/dashboards/QuerySetup";
import { PinStrip, numberOf } from "@/components/dashboards/PinStrip";
import { DashboardHome, useAppStars } from "@/components/dashboards/DashboardHome";
import { homeItems, modifiedWords } from "@/lib/dashboards/homeList";
import { APPS_LIST_EVENT, appOpenInThisTab, askToOpenDashboard, dashboardToOpenKey, keepAppOpenInThisTab } from "@/lib/dashboards/start";
import { METRICS_DASHBOARD, MetricsDashboard } from "@/components/dashboards/MetricsDashboard";
import { QuestionComposer } from "@/components/dashboards/QuestionComposer";
import { FromFile } from "@/components/dashboards/FromFile";
import { requestTab } from "@/lib/navigate";
import { PeriodPicker } from "@/components/dashboards/PeriodPicker";
import { person as personName, type ImageStamp } from "@/components/dashboards/StaticTile";
import { Button } from "@/components/ui/button";
import { Callout } from "@/components/ui/callout";
import { Checkbox } from "@/components/ui/checkbox";
import type { IconName } from "@/components/ui/icon";
import { EmptyState } from "@/components/ui/empty-state";
import { DropdownMenu } from "@radix-ui/themes";
import { brandEdge } from "@/components/ui/brand";
import { DraftBuilding } from "@/components/dashboards/DraftBuilding";
import { finishedWatch, heardFrame, startWatch, type DraftWatch } from "@/lib/dashboards/draftProgress";
import { askAbout, dashboardSubject, useOnPage } from "@/lib/askSubject";
import { ImportDashboard } from "@/components/dashboards/ImportDashboard";
import { SubscribeDashboard } from "@/components/dashboards/SubscribeDashboard";
import { BuiltOnDataset, ChartFromData, DatasetLine, SET_IN_PANEL, followDataset, moveToDataset, withFollowed } from "@/components/dashboards/Datasets";
import { FromSql, FromTables } from "@/components/dashboards/StartFromData";
import { downloadText } from "@/lib/query/csv";
import { Chip } from "@/components/clarity/kit";
import { Icon } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { ChromeActions, ChromeFacts, ChromeStatus, useChromeBack, useInShell, usePageChrome } from "@/components/shell/PageChrome";
import { useMe } from "@/lib/useMe";
import { CertificationMark } from "@/components/govern/CertificationMark";
import { ErrorState, Loading, Refusal } from "@/components/ui/states";
import { Textarea } from "@/components/ui/textarea";
import { RichText } from "@/components/ui/rich-text";
import { NOTE_TEXT } from "@/components/dashboards/NoteProse";
import { toast } from "@/components/ui/toast";
import { accessOf, openPublication, PublicationContext, publishedPieceUrl, type Publication } from "./PublishedVisuals";
import { exportDashboard,
  DashboardRefused, acceptProposal, askDashboard, dashboardAudiences, dashboardImageUrl, copySharedDashboard, draftDashboard, findingOfCard,
  getDeclaredActions,
  getDashboard, getGroups, getProposalById, getSharedDashboard, getSuggestedShapes, keepDashboard, listDashboards, listSharedDashboards, moveCanvasDashboard,
  publishDashboard, rejectProposal, restoreDashboard, retireDashboard, runCard, startMyDashboard, unpublishDashboard,
  uploadDashboardImage,
  type BriefingRange, type DashboardAudience, type DashboardDrafted, type DashboardKept, type DashboardList, type DashboardVersion,
  type PersonDashboard, type ShapeName, type SharedDashboard, type SharedDashboardListed, type StagedProposal,
} from "@/lib/api";
import { dashboardRef, readCertifications, type Certification } from "@/lib/certification";
import { appWords } from "@/lib/dashboards/appVersion";
import { MAX_CAPTION, MAX_NOTE, type Layout } from "@/lib/dashboards/catalog";
import {
  addGlobalFilter, addPage, duplicatePage, removePage, rename, setProps,
  builtOn, cardsPlaced, removeEmptyRows, datasetOfCard, editNote, layOut, moveTo, placeCard, placeImage, placeNote, placePiece, placeQuestion, recaption, regrid, sectionsOf, setFilterWidth, swapCard, takeOff, takeOffCard,
  type DashboardSpec,
  type Box,
} from "@/lib/dashboards/edit";
import { hostStateOf } from "@/lib/dashboards/hostStatus";
import { SHAPES } from "@/lib/dashboards/shapes";
import { emptyDashboardSpec, overdueSegmentOf, processDashboardHolds, processDashboardSpec, startDashboard } from "@/lib/dashboards/start";
import { valuesRead } from "@/lib/dashboards/values";
import { DASHBOARD_PARAM, dashboardInAddress, focusOfCard, useDashboardFocus } from "@/lib/dashboards/focus";
import { useFromAddress } from "@/lib/addressOnce";
import { isOtherKind, tileShape } from "@/components/dashboards/DashboardTile";
import { CardSql, ChartDock, QueryChartEditor, type KeptValueColors } from "@/components/dashboards/CardInspector";
import { formatDateTime, utcDayWords } from "@/lib/format";
import { withUniqueKeys } from "@/lib/listKeys";
import { foldNavFor } from "@/lib/navCollapse";
import { cachedObjectCatalog } from "@/lib/objects";
import { getProcesses, type ProcessDetail } from "@/lib/objectTypes";

/** The name the Briefing gives when it keeps something for a person. The server writes the
 *  signed-in person's own name where there is one. */
const ACTOR = "briefing";

/** Write a dashboard out as a JSON file, named for it. */
async function exportToFile(connectionId: string, dashboardId: string): Promise<void> {
  try {
    const doc = await exportDashboard(connectionId, dashboardId);
    const name = String(doc.title).replace(/[^a-z0-9]+/gi, "-").replace(/^-|-$/g, "").toLowerCase() || "dashboard";
    downloadText(`${name}.dashboard.json`, JSON.stringify(doc, null, 2), "application/json");
  } catch (e) {
    toast.error("The dashboard could not be exported", { description: (e as Error).message.slice(0, 160) });
  }
}

/** A dashboard's title, as its spec says it. */
const titleOfSpec = (spec: unknown): string => {
  const s = spec as { root?: string; elements?: Record<string, { props?: { title?: unknown } }> } | null;
  return String(s?.elements?.[String(s?.root ?? "")]?.props?.title ?? "");
};

/** What an open app is called: a dashboard by its spec's title, a custom app by its own — never its id, unless it has no
 *  title at all (2026-12-10: the Ask panel and the browser tab said a custom app's id, "…-what-if-50b4d0"). */
export const appTitle = (kept: { spec?: unknown; app?: { title?: string } | null } | null | undefined, fallback: string): string =>
  titleOfSpec(kept?.spec) || kept?.app?.title || fallback;

function person(name: string): string {
  return name.replace(/^user:/, "") || "someone";
}

function changed(c: DashboardVersion["changes"]): string {
  const parts = [
    c.added.length ? `${c.added.length} added` : "",
    c.removed.length ? `${c.removed.length} removed` : "",
    c.changed.length ? `${c.changed.length} changed` : "",
  ].filter(Boolean);
  return parts.join(" · ") || "no change to its elements";
}

/** What a card a draft would create will show, in the words the chat's summary uses. */
function shows(card: { kind?: string; from?: string }): string {
  if (card.kind !== "kpi") return "a chart of its rows";
  return card.from === "metric" ? "one figure for the whole connection" : "one figure";
}

/** The dashboard another page asked to be opened on arrival (one just started, one a button was just placed on): read once. */
function askedToOpen(connectionId: string): string {
  try {
    const id = localStorage.getItem(dashboardToOpenKey(connectionId)) ?? "";
    if (id) localStorage.removeItem(dashboardToOpenKey(connectionId));
    return id;
  } catch { return ""; }
}

function Refused({ outcome }: { outcome: DashboardKept }) {
  return (
    <div style={{ marginBottom: 12 }}>
      <Refusal
        kind={outcome.status === "not_checked" ? "Not checked · nothing was kept" : "Refused · nothing was kept"}
        claim="The dashboard was not changed."
        detail={
          <ul data-testid="dashboard-write-refusal" style={{ margin: 0, paddingLeft: 18 }}>
            {outcome.sentences.map((s, i) => <li key={`${i}-${s.slice(0, 24)}`}>{s}</li>)}
          </ul>
        }
      />
    </div>
  );
}

/** A box set down on the canvas (the user, 2026-11-19): what it is, chosen here — a chart's or a filter's kind in one dropdown,
 *  the words of a note, a picture's upload — and the piece made is drawn in the box, where it was set down. */
function BoxSetup({ box, spec, available, onUseCard, connectionId, schema, busy, onCancel, onPlace, onNote, onImage, onHandOff, onChart }: {
  available: { id: string; title: string }[];
  onUseCard: (id: string, title: string) => void;
  box: PlacedBox; spec: DashboardSpec; connectionId: string; schema?: string; busy: boolean; onCancel: () => void;
  onPlace: (next: DashboardSpec, note: string) => void; onNote: (text: string) => void; onImage: (objectId: string, caption: string) => void;
  onHandOff: (kind: HandOff, section: string | null) => void;
  /** A chart built on one of the dashboard's datasets, its card kept: placed in the box, built on that dataset. */
  onChart: (cardId: string, title: string, dataset: string, as: QueryShownAs) => void;
}) {
  // a chart is built on the dashboard's data (the user, 2026-11-19); every other piece a chart box may be is one click away
  // a piece dragged in from the palette opens on that piece; only a chart of the dashboard's data opens on its data
  // a canvas of queries and no data sets: a chart is a view of one of its queries, placed at once (2026-12-03)
  const ofQueries = box.kind === "chart" && !box.piece && Object.keys(spec.queries ?? {}).length > 0 && !Object.keys(spec.datasets ?? {}).length;
  const [others, setOthers] = useState<boolean | "records">(!!box.piece || ofQueries);
  const [chooseCard, setChooseCard] = useState(false);
  const [search, setSearch] = useState("");
  const placed = new Set(cardsPlaced(spec));
  const unused = available.filter(c => !placed.has(c.id));
  const matches = unused.filter(c => c.title.toLowerCase().includes(search.trim().toLowerCase()));
  return (
    <div data-testid="place-setup" data-kind={box.kind} style={{ display: "flex", flexDirection: "column" }}>
      <div style={{ display: "flex", alignItems: "flex-start", gap: 8, padding: "12px 14px 4px" }}>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div className="aug-fs-xs" style={{ color: "var(--accent-11)" }}>{PLACE_WORDS[box.kind]}</div>
          <div className="aug-fs-xs" style={{ color: "var(--t3)", marginTop: 2 }}>
            Column {box.x} · Row {box.y} · {box.w} × {box.h}
          </div>
        </div>
        <Button size="icon-sm" variant="ghost" aria-label="Take the box away" data-testid="place-setup-cancel" onClick={onCancel}><Icon name="close" size={14} /></Button>
      </div>
      {box.kind === "chart" && unused.length > 0 && (
        <div style={{ padding: "6px 14px" }}>
          <Button variant="secondary" size="sm" aria-expanded={chooseCard} onClick={() => setChooseCard(v => !v)}>
            {chooseCard ? "Back to chart setup" : `Use a pinned card (${unused.length})`}
          </Button>
          {chooseCard && <div role="region" aria-label="Pinned cards" style={{ marginTop: 10, display: "grid", gap: 4 }}>
            {unused.length > 5 && <input aria-label="Search pinned cards" placeholder="Search cards" type="search"
              value={search} onChange={e => setSearch(e.target.value)} />}
            <Button size="sm" disabled={busy} onClick={() => onHandOff("card", box.section)}>Create a new card</Button>
            {!matches.length && <span>No matching cards</span>}
            {matches.map(c => <Button key={c.id} disabled={busy} variant="ghost" size="sm"
              style={{ justifyContent: "start", whiteSpace: "normal", height: "auto", textAlign: "left", padding: 8 }}
              onClick={() => onUseCard(c.id, c.title)}>+ {c.title}</Button>)}
          </div>}
        </div>
      )}
      {chooseCard && unused.length > 0 ? null : box.kind === "chart" && !others ? (
        <>
          <ChartFromData section={box.section} key={`${box.section}:${box.x}:${box.y}`} spec={spec} connectionId={connectionId} busy={busy}
            onChange={onPlace} onMade={onChart} onCancel={onCancel} />
          <div style={{ padding: "8px 14px 12px" }}>
            <Button size="xs" variant="outline" onClick={() => setOthers("records")}>
              <Icon name="table" size={12} /> Live records
            </Button>
            <Button size="xs" variant="ghost" data-testid="place-other-pieces" onClick={() => setOthers(true)} style={{ marginTop: 8 }}>
              More options <Icon name="chevr" size={12} />
            </Button>
          </div>
        </>
      ) : box.kind === "chart" || box.kind === "filter" ? (
        <>
          {box.kind === "chart" && (
            <div style={{ padding: "4px 14px 0" }}>
              <Button size="xs" variant="ghost" data-testid="place-from-data" onClick={() => setOthers(false)}>
                <Icon name="chevl" size={12} /> A chart of the dashboard&rsquo;s data
              </Button>
            </div>
          )}
          <PiecePicker key={`${box.section}:${box.x}:${box.y}:${box.kind}:${box.piece ?? ""}`} spec={spec} section={box.section} only={box.piece ? "all" : box.kind}
            start={others === "records" ? "AddRow" : box.piece ?? (ofQueries ? "QueryView" : undefined)}
            connectionId={connectionId} schema={schema} onPlace={onPlace} onHandOff={(kind, section) => {
              if (kind === "card" && unused.length) setChooseCard(true);
              else onHandOff(kind, section);
            }} onClose={onCancel} />
        </>
      ) : (
        <div style={{ padding: "8px 14px" }}>
          {box.kind === "text"
            ? <NoteComposer busy={busy} onPlace={onNote} onClose={onCancel} />
            : <ImageComposer connectionId={connectionId} busy={busy} onPlace={onImage} onClose={onCancel} />}
        </div>
      )}
    </div>
  );
}

/** A note, typed by the person — the one element of a dashboard a model never writes (the canvas,
 *  2026-10-08). Its author and date are the server's to stamp when it is kept. */
function NoteComposer({ busy, onPlace, onClose }: { busy: boolean; onPlace: (text: string) => void; onClose: () => void }) {
  const [text, setText] = useState("");
  return (
    <div data-testid="dashboard-note-composer" style={{ background: "var(--bg-2)", borderRadius: "var(--r3)", padding: 14, marginBottom: 16, display: "flex", flexDirection: "column", gap: 8 }}>
      <div className="aug-fs-sm" style={{ color: "var(--t3)" }}>
        Your words, as a reminder to yourself or your readers: bold, italics, lists and links, up to {MAX_NOTE} characters.
        Pramanyx never reads a note, cites it or learns from it; a model may move it, never write it.
      </div>
      {/* written as it reads (the user, 2026-11-23), kept as the Markdown a note is drawn from */}
      <RichText kind={NOTE_TEXT} label="The note's words" placeholder="Target for Q4: return rate under 10%…" value={text}
        onChange={setText} max={MAX_NOTE} autoFocus minHeight={96} testId="note-composer-editor" />
      <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
        <Button size="sm" disabled={busy || !text.trim() || text.length > MAX_NOTE} onClick={() => onPlace(text)}>Place the note</Button>
        <Button size="sm" variant="ghost" disabled={busy} onClick={onClose}>Cancel</Button>
      </div>
    </div>
  );
}

/** An image, chosen and uploaded by the person — the other element a model never makes. */
function ImageComposer({ connectionId, busy, onPlace, onClose }: {
  connectionId: string; busy: boolean; onPlace: (objectId: string, caption: string) => void; onClose: () => void;
}) {
  const [caption, setCaption] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [refused, setRefused] = useState("");
  const upload = async () => {
    if (!file) return;
    setUploading(true); setRefused("");
    try {
      const stamp = await uploadDashboardImage(connectionId, file);
      onPlace(stamp.object, caption.trim() || file.name);
    } catch (e) {
      setRefused((e as Error).message);
    } finally { setUploading(false); }
  };
  return (
    <div data-testid="dashboard-image-composer" style={{ background: "var(--bg-2)", borderRadius: "var(--r3)", padding: 14, marginBottom: 16, display: "flex", flexDirection: "column", gap: 8 }}>
      <div className="aug-fs-sm" style={{ color: "var(--t3)" }}>
        PNG, JPEG, GIF, WebP or SVG, up to 5 MB, into this connection&apos;s dashboard volume. It shows who uploaded it and when,
        and no period or comparison: a static thing says it is static.
      </div>
      <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
        <input type="file" aria-label="The image file" accept="image/png,image/jpeg,image/gif,image/webp,image/svg+xml"
          disabled={busy || uploading} onChange={e => { setFile(e.target.files?.[0] ?? null); setRefused(""); }} />
        <Input aria-label="Caption" placeholder="Caption" value={caption} maxLength={MAX_CAPTION} disabled={busy || uploading}
          onChange={e => setCaption(e.target.value)} style={{ maxWidth: 320, flex: 1 }} />
      </div>
      {refused && <div className="aug-fs-sm" data-testid="dashboard-image-refused" style={{ color: "var(--red4)" }}>{refused}</div>}
      <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
        <Button size="sm" disabled={busy || uploading || !file} onClick={() => void upload()}>{uploading ? "Uploading…" : "Upload and place"}</Button>
        <Button size="sm" variant="ghost" disabled={busy || uploading} onClick={onClose}>Cancel</Button>
      </div>
    </div>
  );
}

/** What a staged proposal places, by card id — the titles of cards the person already has, read
 *  from the draft's outline, and the cards it would create. */
function linesOf(proposal: StagedProposal | null, held: Map<string, CardLine> = new Map()): Map<string, CardLine> {
  const m = new Map<string, CardLine>(held);
  const drafted = proposal?.params?.spec as DashboardSpec | undefined;
  // The draft's outline names every element it places, in the order its spec places them: the
  // titles of cards the person already has are read from it, one section at a time.
  const outlined = ((proposal?.detail?.outline ?? []) as { sections: { cards: { title: string; static?: string }[] }[] }[])
    .flatMap(t => t.sections);
  if (drafted) {
    sectionsOf(drafted).forEach((sec, i) => {
      drafted.elements[sec.key].children.forEach((k, j) => {
        const id = String(drafted.elements[k]?.props.card ?? "");
        const line = outlined[i]?.cards[j];
        if (id && line?.title && !line.static) m.set(id, { title: line.title });
      });
    });
  }
  for (const c of ((proposal?.params?.cards ?? []) as { id: string; title: string; kind?: string; from?: string }[])) {
    m.set(c.id, { title: c.title, shows: shows(c), isNew: true });
  }
  return m;
}

/** A staged proposal, read before it is kept: a draft or an edit as its outline, which the person
 *  may adjust by hand first; a publish as who it reaches. Kept whole or discarded whole. */
function DraftReview({ connectionId, dashboardId, result, proposal, held, onKept, onDiscarded }: {
  connectionId: string;
  /** The dashboard the proposal is for: a new one's id from the draft, or the one that stands. */
  dashboardId: string;
  result: DashboardDrafted;
  proposal: StagedProposal;
  held?: Map<string, CardLine>;
  onKept: (dashboardId: string) => void;
  onDiscarded: () => void;
}) {
  const proposed = proposal.params?.spec as DashboardSpec | undefined;
  const [spec, setSpec] = useState<DashboardSpec | null>(proposed ? structuredClone(proposed) : null);
  const [busy, setBusy] = useState(false);
  const detail = (proposal.detail ?? {}) as { mode?: string; to?: string[]; taken_off?: { what: string; title: string; from: string }[] };
  const publish = detail.mode === "publish";
  const adjusted = spec !== null && proposed !== undefined && JSON.stringify(spec) !== JSON.stringify(proposed);
  const lines = useMemo(() => linesOf(proposal, held), [proposal, held]);

  const keep = async () => {
    setBusy(true);
    try {
      await acceptProposal(proposal.id, ACTOR);
      // Adjusted before keeping: the draft is one version, the person's changes the next — one act,
      // and the history says which was whose (§6 item 36, the builder's third choice).
      if (adjusted && spec) await keepDashboard(connectionId, dashboardId, spec, "adjusted before keeping");
      toast.success(publish ? "Published." : adjusted ? "Kept, with your changes." : "Kept.");
      onKept(dashboardId);
    } catch (e) {
      const why = e instanceof DashboardRefused ? e.outcome.sentences.join(" ") : (e as Error).message;
      toast.error("It was not kept", { description: why.slice(0, 200) });
    } finally { setBusy(false); }
  };

  const discard = async () => {
    setBusy(true);
    try { await rejectProposal(proposal.id, ACTOR); } finally { setBusy(false); }
    onDiscarded();
  };

  return (
    <div data-testid="dashboard-draft" style={{ marginTop: 14 }}>
      <div className="aug-fs-sm" style={{ color: "var(--t2)", marginBottom: 8 }}>{result.summary}</div>
      {proposal.reasoning && (
        <div className="aug-fs-sm" style={{ color: "var(--t3)", marginBottom: 8 }}>Why it is arranged this way: {proposal.reasoning}</div>
      )}
      {publish ? (
        <div className="aug-fs-sm" data-testid="dashboard-publish-proposal" style={{ color: "var(--t1)" }}>
          Publish this app, as it stands, to {(detail.to ?? []).join(", ")} — read-only for its readers, under your name.
          Your notes and images travel marked as yours.
        </div>
      ) : spec ? (
        <DashboardArrange spec={spec} lines={lines} onChange={setSpec} disabled={busy} />
      ) : null}
      {!!detail.taken_off?.length && (
        <div className="aug-fs-sm" data-testid="dashboard-taken-off" style={{ color: "var(--t2)", marginTop: 8 }}>
          Taken off: {detail.taken_off.map(t => `${t.title}${t.from ? ` (from ${t.from})` : ""}`).join("; ")}.
        </div>
      )}
      <div style={{ display: "flex", gap: 8, marginTop: 12, alignItems: "center", flexWrap: "wrap" }}>
        <Button size="sm" disabled={busy} onClick={() => void keep()}>{adjusted ? "Keep, with my changes" : "Keep it"}</Button>
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => void discard()}>Discard</Button>
        {adjusted && <span className="aug-fs-sm" style={{ color: "var(--t3)" }}>Kept as proposed, then your changes as the next version.</span>}
        <span className="aug-fs-xs" style={{ marginLeft: "auto", color: "var(--t3)" }}>Words never write: kept whole or discarded whole, against the version on screen.</span>
      </div>
    </div>
  );
}

/** A new dashboard, three ways (2026-10-09): empty — its name and a first note in the person's words, since a dashboard
 *  holding nothing is refused; for a declared process — its board, its open-and-overdue objects and one beside them;
 *  or drafted by a model for an area, the one way here that asks one. The walk-through found only the last. */
/** The box a new dashboard is described in: the one place on this page the brand's colours stand. */
const ASK_BOX: CSSProperties = { ...brandEdge("var(--bg-2)"), position: "relative", width: "100%", borderRadius: 12, padding: "12px 52px 12px 14px" };

/** The most a new dashboard is described in: the server reads no more (`dashboards.ask.MAX_AREA`). */
const MAX_DESCRIBED = 1500;

/** One step Undo takes back: the dashboard's spec as it was, or a chart's own card as it was and as it became. */
type Step = DashboardSpec | { card: { before: StoredCard; after: StoredCard } };
const isCardStep = (st: Step): st is { card: { before: StoredCard; after: StoredCard } } =>
  !!st && typeof st === "object" && "card" in st && !("elements" in st);

type NewWay = "draft" | "tables" | "sql" | "file" | "object" | "pack" | "process" | "empty";
/** The ways to start other than describing it, along the foot of the new dashboard's page. */
const WAYS: { way: Exclude<NewWay, "draft">; label: string; icon: IconName }[] = [
  { way: "tables", label: "From tables", icon: "table" }, { way: "sql", label: "From SQL", icon: "sql" }, { way: "file", label: "From a file", icon: "upload" },
  { way: "object", label: "From an object", icon: "graph" }, { way: "pack", label: "From a pack template", icon: "layers" },
  { way: "process", label: "For a process", icon: "process" }, { way: "empty", label: "Start empty", icon: "plus" },
];

/** A new dashboard opens as a blank page of its own (the user, 2026-11-18): describe it, or start another way. */
function NewDashboard({ connectionId, schema, sym, onKept, onClose, onBusy, onWritePage }: {
  connectionId: string; schema?: string; onClose: () => void;
  /** Start a page written from a description instead (a custom app) — one of the ways to start, under the one door. */
  onWritePage?: () => void;
  /** The dashboard made, opened; in the editor when it starts with nothing on it but its data. */
  onKept: (dashboardId: string, edit?: boolean) => void;
  sym: string;
  /** Told while a draft or a start is in flight, so the dialog around it is held open with its Close disabled. */
  onBusy?: (busy: boolean) => void;
}) {
  const [way, setWay] = useState<NewWay>("draft");
  const [types, setTypes] = useState<{ object_type: string; display_name: string }[] | null>(null);
  const [entity, setEntity] = useState("");
  // Arc AP-5 — what each object suggests a dashboard be
  const [suggested, setSuggested] = useState<{ entity: string; name: string; shape: ShapeName; short: string }[] | null>(null);
  useEffect(() => {
    if (way !== "object" || types) return;
    let live = true;
    cachedObjectCatalog(connectionId)
      .then(c => { if (live) setTypes(c?.object_types ?? []); })
      .catch(() => { if (live) setTypes([]); });
    return () => { live = false; };
  }, [way, types, connectionId]);
  // read on its own: the catalog answering first re-runs the read above, and must not drop these on the way
  useEffect(() => {
    if (way !== "object" || suggested) return;
    let live = true;
    getSuggestedShapes(connectionId, schema).then(s => { if (live) setSuggested(s); }).catch(() => { /* none suggested: a choice is still made by hand */ });
    return () => { live = false; };
  }, [way, suggested, connectionId, schema]);
  const [name, setName] = useState("");
  const [purpose, setPurpose] = useState("");
  const [processes, setProcesses] = useState<ProcessDetail[] | null>(null);
  const [processId, setProcessId] = useState("");
  const [starting, setStarting] = useState(false);
  useEffect(() => {
    if (way !== "process" || processes) return;
    let live = true;
    getProcesses(connectionId, schema).then(r => { if (live) setProcesses(r.processes); }).catch(() => { if (live) setProcesses([]); });
    return () => { live = false; };
  }, [way, processes, connectionId, schema]);
  const process = processes?.find(p => p.id === processId);
  const start = async (title: string, spec: unknown, note: string) => {
    setStarting(true);
    try {
      onKept(await startDashboard(connectionId, title, spec, note));
    } catch (e) {
      toast.error("The dashboard was not made", { description: (e as Error).message.slice(0, 200) });
    } finally { setStarting(false); }
  };
  const [area, setArea] = useState("");
  const [drafting, setDrafting] = useState(false);
  const [result, setResult] = useState<DashboardDrafted | null>(null);
  const [proposal, setProposal] = useState<StagedProposal | null>(null);
  // The draft being watched, from the moment it is asked for; none while the request is still being written.
  const [watch, setWatch] = useState<DraftWatch | null>(null);
  const [stopped, setStopped] = useState(false);
  const running = useRef<AbortController | null>(null);
  useEffect(() => () => running.current?.abort(), []);

  useEffect(() => { onBusy?.(drafting || starting); }, [drafting, starting, onBusy]);

  const draft = async () => {
    const run = new AbortController();
    running.current = run;
    setDrafting(true); setResult(null); setProposal(null); setStopped(false); setWatch(startWatch());
    try {
      const out = await draftDashboard(connectionId, area, schema, { signal: run.signal, hear: frame => setWatch(w => w && heardFrame(w, frame)) });
      if (out.staged) setProposal(await getProposalById(out.proposal_id));
      setResult(out);
      setWatch(w => w && finishedWatch(w, out));
    } catch (e) {
      setWatch(null);
      if (run.signal.aborted) setStopped(true);
      else toast.error("The draft did not go through", { description: (e as Error).message.slice(0, 160) });
    } finally { setDrafting(false); }
  };
  const backToTheRequest = () => { setWatch(null); setResult(null); setProposal(null); };

  // What came back, from a description or a pack's template: the draft to review, or why there is none.
  const cameBack = result && !result.staged ? (
    <div style={{ display: "flex", flexDirection: "column", alignItems: "flex-start", gap: 12 }}>
      <Refusal kind="Not drafted" claim="No dashboard was drafted for this."
        detail={<ul data-testid="dashboard-not-drafted" style={{ margin: 0, paddingLeft: 18 }}>
          {result.sentences.map((s, i) => <li key={`${i}-${s.slice(0, 24)}`}>{s}</li>)}
        </ul>} />
      <Button size="sm" variant="secondary" data-testid="dashboard-draft-change" onClick={backToTheRequest}>Change the request</Button>
    </div>
  ) : result?.staged && proposal ? (
    <DraftReview connectionId={connectionId} dashboardId={result.cockpit_id} result={result} proposal={proposal}
      onKept={onKept} onDiscarded={backToTheRequest} />
  ) : undefined;

  if (watch) {
    return (
      <div data-testid="dashboard-new" style={{ flex: 1, minHeight: "100%", display: "flex" }}>
        <DraftBuilding asked={area} watch={watch} onStop={() => running.current?.abort()}>{cameBack}</DraftBuilding>
      </div>
    );
  }

  return (
    <div data-testid="dashboard-new" style={{ flex: 1, minHeight: "100%", display: "flex", flexDirection: "column", alignItems: "center", gap: 20, padding: "32px 24px 20px",
      backgroundImage: "radial-gradient(circle at 1px 1px, color-mix(in srgb, var(--b1) 75%, transparent) 1px, transparent 1.4px)", backgroundSize: "40px 40px" }}>
      <div style={{ flex: 1, width: "100%", display: "flex", flexDirection: "column", alignItems: "center", gap: 14, justifyContent: way === "draft" ? "center" : "flex-start" }}>
      {way === "draft" ? (
        <div data-testid="dashboard-new-ask" style={{ width: "min(720px, 100%)", display: "flex", flexDirection: "column", alignItems: "center", gap: 8, textAlign: "center" }}>
          <div className="aug-fs-display" style={{ color: "var(--t1)", fontWeight: 600 }}>New app</div>
          <div className="aug-fs-ui" style={{ color: "var(--t2)", marginBottom: 12 }}>Describe what you want to see, and a model drafts it for you to review.</div>
          <div className="aug-ring-frame" style={ASK_BOX}>
            <textarea autoFocus rows={3} maxLength={MAX_DESCRIBED} aria-label="What this dashboard is for" placeholder="Returns by category, what they cost, and which products drive them" className="aug-focus-frame aug-fs-ui"
              value={area} onChange={e => setArea(e.target.value)}
              style={{ display: "block", width: "100%", background: "transparent", border: "none", outline: "none", resize: "none", color: "var(--t1)", fontFamily: "inherit", textAlign: "left" }}
              onKeyDown={e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); if (area.trim()) void draft(); } }} />
            <Button size="icon-sm" aria-label="Draft it" title="Draft it" disabled={!area.trim()} onClick={() => void draft()}
              style={{ position: "absolute", right: 10, bottom: 10 }}><Icon name="send" size={15} /></Button>
          </div>
          <div className="aug-fs-sm" data-testid="dashboard-new-ask-says" style={{ color: "var(--t3)", marginTop: 4 }}>
            {stopped ? "Stopped. Nothing was kept." : "Asks a model once. Nothing is kept until you keep it."}
          </div>
        </div>
      ) : (
        <section aria-label={WAYS.find(w => w.way === way)?.label} data-testid="dashboard-new-way"
          style={{ width: "min(960px, 100%)", background: "var(--bg-2)", border: "1px solid var(--card-edge)", borderRadius: "var(--r3)", padding: 16, display: "flex", flexDirection: "column", gap: 12 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <Button size="xs" variant="ghost" data-testid="dashboard-new-draft" disabled={starting || !!proposal} onClick={() => setWay("draft")}>
              <Icon name="chevl" size={13} /> Describe it instead
            </Button>
            <span className="aug-fs-ui" style={{ color: "var(--t1)", fontWeight: 600 }}>{WAYS.find(w => w.way === way)?.label}</span>
          </div>
      {way === "tables" && <FromTables connectionId={connectionId} onKept={id => onKept(id, true)} onBusy={onBusy} />}
      {way === "sql" && <FromSql connectionId={connectionId} onKept={id => onKept(id, true)} />}
      {way === "file" && (
        <FromFile onKept={(id, connection) => {
          // a file's dashboard lives on the Sheets connection: opened there, whichever connection this page was on
          if (connection === connectionId) { onKept(id); return; }
          askToOpenDashboard(connection, id);
          onClose();
          requestTab("dashboards", { conn: connection });
        }} />
      )}
      {way === "empty" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 6, maxWidth: 560 }}>
          <Input aria-label="The dashboard's name" placeholder="Carrier performance" value={name} disabled={starting}
            onChange={e => setName(e.target.value)} />
          <Textarea aria-label="What this dashboard is for — its first note" rows={2} value={purpose} disabled={starting}
            placeholder="Which carriers miss pickups, and what we do about it." onChange={e => setPurpose(e.target.value)} />
          <span style={{ display: "flex", gap: 8, alignItems: "center" }}>
            <Button size="sm" data-testid="dashboard-start-empty" disabled={!name.trim() || !purpose.trim() || starting}
              onClick={() => void start(name, emptyDashboardSpec(name, purpose), "Started empty")}>
              {starting ? "Starting…" : "Start it"}
            </Button>
            <span className="aug-fs-sm" style={{ color: "var(--t3)" }}>
              {!name.trim() ? "Name it." : !purpose.trim() ? "Say what it is for — it becomes the dashboard's first note."
                : "Then add cards, findings and modules from the toolbar. No model is asked."}
            </span>
          </span>
        </div>
      )}

      {way === "object" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 10, maxWidth: 760 }}>
          {types === null ? <span className="aug-fs-sm" style={{ color: "var(--t3)" }}>Reading the objects…</span>
            : types.length === 0 ? (
              <span className="aug-fs-sm" style={{ color: "var(--t3)" }}>No object is built for this connection yet.</span>
            ) : (
              <SelectField value={entity} aria-label="The object" onChange={e => setEntity(e.target.value)} style={{ maxWidth: 320 }}>
                <option value="">Choose an object…</option>
                {types.map(t => <option key={t.object_type} value={t.object_type}>{t.display_name || t.object_type}</option>)}
              </SelectField>
            )}
          {!entity && suggested && suggested.length > 0 && (
            <div data-testid="dashboard-new-suggested">
              <div className="aug-label" style={{ margin: "2px 0 6px" }}>What each object suggests</div>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(220px, 1fr))", gap: 6 }}>
                {withUniqueKeys(suggested, x => x.entity).map(([k, x]) => (
                  <Button key={k} variant="outline" data-testid="dashboard-new-suggestion" data-shape={x.shape} onClick={() => setEntity(x.entity)}
                    style={{ height: "auto", justifyContent: "flex-start", textAlign: "left", whiteSpace: "normal", padding: "8px 10px" }}>
                    <span style={{ display: "flex", flexDirection: "column", gap: 2, minWidth: 0 }}>
                      <span style={{ display: "flex", alignItems: "baseline", gap: 6 }}>
                        <span className="aug-fs-chrome" style={{ color: "var(--t1)", fontWeight: 500 }}>{x.name}</span>
                        <span className="aug-fs-xs" style={{ color: "var(--accent-11)" }}>{SHAPES[x.shape].label}</span>
                      </span>
                      <span className="aug-fs-sm" style={{ color: "var(--t3)" }}>{x.short}</span>
                    </span>
                  </Button>
                ))}
              </div>
            </div>
          )}
          {entity && (
            <ObjectDashboardStarter connectionId={connectionId} schema={schema} entity={entity} sym={sym}
              onKept={onKept} onCancel={() => setEntity("")} />
          )}
        </div>
      )}

      {way === "pack" && (
        <PackTemplatePicker connectionId={connectionId} schema={schema} disabled={!!proposal}
          onDrafted={async out => {
            setResult(out); setProposal(null);
            if (out.staged) setProposal(await getProposalById(out.proposal_id));
          }} />
      )}

      {way === "process" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 6, maxWidth: 560 }}>
          {processes === null ? <span className="aug-fs-sm" style={{ color: "var(--t3)" }}>Reading the declared processes…</span>
            : processes.length === 0 ? (
              <span className="aug-fs-sm" style={{ color: "var(--t3)" }} data-testid="dashboard-new-no-process">
                No process is declared on this connection yet. Design one in the Ontology, with New process.
              </span>
            ) : (
              <>
                <SelectField value={processId} aria-label="The process" disabled={starting} onChange={e => setProcessId(e.target.value)}>
                  <option value="">Choose a process…</option>
                  {processes.map(p => <option key={p.id} value={p.id}>{p.display_name} · {p.entity}</option>)}
                </SelectField>
                <span style={{ display: "flex", gap: 8, alignItems: "center" }}>
                  <Button size="sm" data-testid="dashboard-start-process" disabled={!process || starting}
                    onClick={() => process && void start(process.display_name,
                      processDashboardSpec(process.display_name, process.id, process.entity_id, overdueSegmentOf(process)),
                      `Started from the process ${process.display_name}`)}>
                    {starting ? "Starting…" : "Start it"}
                  </Button>
                  <span className="aug-fs-sm" style={{ color: "var(--t3)" }}>
                    {!process ? "Choose the process it is for." : processDashboardHolds(process)}
                  </span>
                </span>
              </>
            )}
        </div>
      )}

        </section>
      )}

      {cameBack && <div style={{ width: "min(1100px, 100%)" }}>{cameBack}</div>}
      </div>

      <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 6, maxWidth: "100%" }}>
        <span className="aug-label">Or start another way</span>
        <div role="group" aria-label="Other ways to start" data-testid="dashboard-new-ways"
          style={{ display: "flex", flexWrap: "wrap", justifyContent: "center", gap: 2, padding: 6, background: "var(--bg-2)", border: "1px solid var(--card-edge)", borderRadius: "var(--r3)", boxShadow: "var(--shadow-lg)" }}>
          {WAYS.map(w => (
            <Button key={w.way} size="sm" variant={way === w.way ? "secondary" : "ghost"} aria-pressed={way === w.way} data-testid={`dashboard-new-${w.way}`}
              disabled={starting || !!proposal} onClick={() => setWay(w.way)}>
              <Icon name={w.icon} size={14} /> {w.label}
            </Button>
          ))}
          {onWritePage && (
            <Button size="sm" variant="ghost" data-testid="custom-app-new-open" disabled={starting || !!proposal} onClick={onWritePage}
              title="Describe it; a page is written from the platform's own components, each editable afterwards">
              <Icon name="wand" size={14} /> A page written for you
            </Button>
          )}
        </div>
      </div>
    </div>
  );
}

/** A change to the dashboard that stands, asked for in words (the canvas, §2.5): one short model
 *  run, bound to this dashboard; what comes back is a proposal to keep or not. Writing a note or
 *  choosing an image is never asked of it — those doors are by hand. */
function AskChange({ connectionId, dashboardId, schema, held, onKept }: {
  connectionId: string; dashboardId: string; schema?: string; held: Map<string, CardLine>; onKept: () => void;
}) {
  const [words, setWords] = useState("");
  const [asking, setAsking] = useState(false);
  const [result, setResult] = useState<DashboardDrafted | null>(null);
  const [proposal, setProposal] = useState<StagedProposal | null>(null);

  const ask = async () => {
    if (!words.trim()) return;
    setAsking(true); setResult(null); setProposal(null);
    try {
      const out = await askDashboard(connectionId, dashboardId, words, schema);
      setResult(out);
      if (out.staged) setProposal(await getProposalById(out.proposal_id));
    } catch (e) {
      toast.error("The change could not be drafted", { description: (e as Error).message.slice(0, 160) });
    } finally { setAsking(false); }
  };

  return (
    <div data-testid="dashboard-ask" style={{ marginBottom: 12 }}>
      <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
        <Input aria-label="Ask for a change in words" placeholder="In words: “add the finding about returns by category”, “make the net sales card bigger”, “share this with the sales team”"
          value={words} onChange={e => setWords(e.target.value)} disabled={asking || !!proposal}
          onKeyDown={e => { if (e.key === "Enter" && words.trim() && !asking) void ask(); }}
          style={{ flex: 1, minWidth: 280 }} />
        <Button size="sm" variant="secondary" disabled={!words.trim() || asking || !!proposal} onClick={() => void ask()}>
          {asking ? "Drafting…" : "Propose"}
        </Button>
      </div>
      <div className="aug-fs-xs" style={{ color: "var(--t3)", marginTop: 4 }}>
        {asking ? "A model is reading the dashboard and drafting the change. This can take a minute."
          : "Asks a model once; it may arrange, add a finding or share — never write a note or pick an image. Nothing changes until you keep it."}
      </div>
      {result && !result.staged && (
        <div style={{ marginTop: 10 }}>
          <Refusal kind="Not proposed" claim="No change was drafted for this."
            detail={<ul data-testid="dashboard-not-proposed" style={{ margin: 0, paddingLeft: 18 }}>
              {result.sentences.map((s, i) => <li key={`${i}-${s.slice(0, 24)}`}>{s}</li>)}
            </ul>} />
        </div>
      )}
      {result?.staged && proposal && (
        <DraftReview connectionId={connectionId} dashboardId={dashboardId} result={result} proposal={proposal} held={held}
          onKept={() => { setResult(null); setProposal(null); setWords(""); onKept(); }}
          onDiscarded={() => { setResult(null); setProposal(null); }} />
      )}
    </div>
  );
}

/** Who a dashboard is published to (the canvas, B5): the groups the person belongs to and the roles
 *  they may publish to, picked by hand; publishing and unpublishing are each a version. With App versions
 *  on (ED-4) a change kept since the version its readers read is a draft, published to the same audience. */
function PublishPanel({ connectionId, dashboardId, publishedTo, draft = false, readersSee = null, busy, onDone, onClose }: {
  connectionId: string; dashboardId: string; publishedTo: DashboardAudience[]; busy: boolean;
  draft?: boolean; readersSee?: number | null;
  onDone: (act: () => Promise<DashboardKept>, said: (k: DashboardKept) => string) => Promise<boolean>; onClose: () => void;
}) {
  const [audiences, setAudiences] = useState<{ groups: DashboardAudience[]; roles: DashboardAudience[] } | null>(null);
  const [problem, setProblem] = useState("");
  const [chosen, setChosen] = useState<DashboardAudience[]>(publishedTo);
  useEffect(() => {
    let alive = true;
    dashboardAudiences(connectionId).then(a => { if (alive) setAudiences(a); }).catch(e => { if (alive) setProblem((e as Error).message); });
    return () => { alive = false; };
  }, [connectionId]);
  const same = JSON.stringify(chosen.map(c => `${c.kind}:${c.id}`).sort()) === JSON.stringify(publishedTo.map(c => `${c.kind}:${c.id}`).sort());
  const toggle = (a: DashboardAudience, on: boolean) =>
    setChosen(cs => (on ? [...cs.filter(c => !(c.kind === a.kind && c.id === a.id)), a] : cs.filter(c => !(c.kind === a.kind && c.id === a.id))));
  const all = [...(audiences?.groups ?? []), ...(audiences?.roles ?? [])];
  return (
    <div data-testid="dashboard-publish" style={{ background: "var(--bg-2)", borderRadius: "var(--r3)", padding: 14, marginBottom: 16, display: "flex", flexDirection: "column", gap: 8 }}>
      <div className="aug-label">Publish as an App to</div>
      {problem ? <div className="aug-fs-sm" style={{ color: "var(--t2)" }}>Who you may publish to could not be read: {problem}</div>
        : !audiences ? <Loading what="who you may publish to" style={{ padding: "4px 0" }} />
        : !all.length ? <div className="aug-fs-sm" style={{ color: "var(--t2)" }}>You belong to no group and hold no role a dashboard can be published to.</div>
        : (
          <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "flex", flexDirection: "column", gap: 4 }}>
            {all.map(a => (
              <li key={`${a.kind}:${a.id}`} className="aug-fs-chrome" style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <Checkbox checked={chosen.some(c => c.kind === a.kind && c.id === a.id)} disabled={busy}
                  aria-label={`Publish to ${a.name}`} onChange={e => toggle(a, e.target.checked)} />
                <span>{a.name}</span>
                <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>{a.kind === "group" ? "a group you belong to" : "a role you hold"}</span>
              </li>
            ))}
          </ul>
        )}
      <div className="aug-fs-xs" style={{ color: "var(--t3)" }}>
        Readers find it under “Apps shared with you”, read-only, under your name, for the period they choose. A card they may not read stands and says so.
        Your notes and images travel marked as yours. It reads the ontology release it was pinned to and says when one since changes what it reads.
        Publishing is a version; so is unpublishing.
      </div>
      {draft && readersSee !== null && (
        <div className="aug-fs-sm" data-testid="dashboard-publish-draft" style={{ color: "var(--t1)" }}>
          Its readers read version {readersSee}. What you kept since is a draft until you publish it.
        </div>
      )}
      <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
        <Button size="sm" disabled={busy || (same && !draft) || !chosen.length} data-testid="dashboard-publish-go"
          onClick={() => void onDone(() => publishDashboard(connectionId, dashboardId, chosen), k => `Published as an App, as version ${k.version}.`).then(ok => { if (ok) onClose(); })}>
          {same && draft ? "Publish your changes" : "Publish the App"}
        </Button>
        {publishedTo.length > 0 && (
          <Button size="sm" variant="secondary" disabled={busy}
            onClick={() => void onDone(() => unpublishDashboard(connectionId, dashboardId), k => `Unpublished, as version ${k.version}.`).then(ok => { if (ok) onClose(); })}>
            Unpublish the App
          </Button>
        )}
        <Button size="sm" variant="ghost" disabled={busy} onClick={onClose}>Close</Button>
      </div>
    </div>
  );
}

/** A dashboard someone else published to a group the person is in or a role they hold: read as it
 *  stands, for the reader's own period, with no door that changes it — and a door to start a
 *  dashboard of their own from it. */
/** v15 — whether a dashboard holds its period as a piece (`Period`): then it is chosen there, not above the dashboard. */
function holdsPeriod(spec: unknown): boolean {
  const els = (spec as DashboardSpec | null | undefined)?.elements;
  return !!els && Object.values(els).some(e => e?.type === "Period");
}

/** The period a dashboard's Period piece says it opens on, or null. */
function periodOpensOn(spec: unknown): string | null {
  const els = (spec as DashboardSpec | null | undefined)?.elements;
  const piece = els ? Object.values(els).find(e => e?.type === "Period") : undefined;
  const o = piece?.props?.opens_on;
  return typeof o === "string" && o ? o : null;
}

type SharedProps = {
  connectionId: string; schema?: string; owner: string; dashboardId: string;
  range: BriefingRange | null; chosenRange: RangeChoice; onRange: (c: RangeChoice) => void;
  onStarted: (dashboardId: string) => void;
  /** Its owner's way back from the version their readers read to their own draft. */
  onDraft?: () => void;
};

function SharedDashboardView({ initialScope, ...props }: SharedProps & { initialScope?: string }) {
  // A different reader in the same browser must not inherit marks or saved
  // values. Remount before applying a filter from storage to any card.
  const [scope, setScope] = useState(initialScope);
  return <SharedReading key={scope} {...props} scope={scope} onScope={setScope} />;
}

function SharedReading({ connectionId, schema, owner, dashboardId, range, chosenRange, onRange, onStarted, onDraft, scope, onScope }: SharedProps & {
  scope?: string; onScope: (next: string) => void;
}) {
  const canCertify = useMe()?.permissions.includes("admin.manage_org") === true;
  const [opened, setOpened] = useState<{ data: SharedDashboard; publication: Publication } | null>(null);
  const data = opened?.data;
  const [cards, setCards] = useState<CardState[]>([]);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const rangeKey = JSON.stringify(range ?? null);
  // the board study — what this reader chose by clicking a mark, kept in their browser for this dashboard
  const fx = useDashboardFocus(scope ? `${connectionId}:shared:${owner}:${dashboardId}:${scope}` : null);
  const preview = !!onDraft;
  const [revision, setRevision] = useState(0);
  const recheck = useCallback(() => {
    setOpened(null);
    setCards([]);
    setRevision(n => n + 1);
  }, []);
  // The owner can still read old versions after withdrawal. Check the current
  // publication separately before allowing any of its cards to run.
  const publishedVersion = useCallback(async (scope?: string) => {
    if (preview) {
      const read = await getSharedDashboard(connectionId, owner, dashboardId);
      return scope && accessOf(read)?.scope !== scope ? null : read.cockpit.version;
    }
    const shared = await listSharedDashboards(connectionId);
    const row = shared.find(item => item.owner === owner && item.cockpit_id === dashboardId);
    return row && (!scope || accessOf(row)?.scope === scope) ? row.version : null;
  }, [connectionId, dashboardId, owner, preview]);
  useEffect(() => {
    const resume = () => { if (!document.hidden) recheck(); };
    const restore = (event: PageTransitionEvent) => { if (event.persisted) resume(); };
    window.addEventListener("focus", resume);
    window.addEventListener("pageshow", restore);
    document.addEventListener("visibilitychange", resume);
    return () => {
      window.removeEventListener("focus", resume);
      window.removeEventListener("pageshow", restore);
      document.removeEventListener("visibilitychange", resume);
    };
  }, [recheck]);
  // A reader can stay foregrounded while a publisher works in another session.
  // Only check the publication here. Don't rerun queries on a timer.
  useEffect(() => {
    if (!opened) return;
    const timer = window.setInterval(() => {
      if (!document.hidden) void opened.publication.check().catch(() => {});
    }, 20000);
    return () => window.clearInterval(timer);
  }, [opened]);
  useEffect(() => {
    let cancelled = false;
    setOpened(null);
    setProblem("");
    (async () => {
      try {
        if (!preview && await publishedVersion() == null) throw new Error("This app is no longer published to you.");
        if (cancelled) return;
        const read = await getSharedDashboard(connectionId, owner, dashboardId, range);
        if (cancelled) return;
        const dashboard = read.cockpit;
        const access = accessOf(read);
        if (!access?.scope || !access.reader) throw new Error("The dashboard reader could not be verified.");
        if (access.scope !== scope) {
          onScope(access.scope);
          return;
        }
        let displayed = false;
        const publication = openPublication(
          { connection: connectionId, owner, dashboard: dashboardId, version: dashboard.version }, access,
          async () => !cancelled && await publishedVersion(access.scope) === dashboard.version,
          () => { if (displayed && !cancelled) recheck(); });
        const placed = new Set(dashboard.spec ? cardsPlaced(dashboard.spec) : []);
        const runs = await Promise.all(read.cards.filter(c => placed.has(c.id)).map(async (card): Promise<CardState> => {
          // Arc AP-8 — a query reading the dashboard's values is run by its own cell, with them
          if (valuesRead(card.sql).length) return { card };
          try { return { card, run: await runCard(card.id, range, { publication: publication.card, compare: true, focus: focusOfCard(dashboard.spec, fx.focus, card.id) }) }; }
          catch { return { card, failed: true }; }
        }));
        if (cancelled) return;
        await publication.check();
        if (cancelled) return;
        displayed = true;
        setOpened({ data: read, publication }); setCards(runs);
      } catch (e) {
        if (!cancelled) {
          setOpened(null);
          setCards([]);
          setProblem((e as Error).message || "The dashboard could not be read.");
        }
      }
    })();
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the range and the focus are read through their keys
  }, [connectionId, owner, dashboardId, rangeKey, fx.key, revision, preview, publishedVersion, recheck, scope, onScope]);
  const doors = useMemo<DashboardDoors>(() => ({ onRefresh: recheck }), [recheck]);
  const host = useMemo(() => hostStateOf(data?.range.status ?? "standing", cards), [data?.range.status, cards]);
  const images = useMemo<Record<string, ImageStamp>>(() => opened ? Object.fromEntries(
    Object.entries(opened.data.images ?? {}).map(([id, s]) => [id, { ...s, url: publishedPieceUrl(opened.publication, "images", id) }])) : {}, [opened]);
  const start = async () => {
    setBusy(true);
    try {
      const out = await copySharedDashboard(connectionId, owner, dashboardId);
      toast.success(`“${out.title ?? "The dashboard"}” is yours now, as version ${out.version}. The published one is unchanged.`);
      if (out.cockpit_id) onStarted(out.cockpit_id);
    } catch (e) {
      const why = e instanceof DashboardRefused ? e.outcome.sentences.join(" ") : (e as Error).message;
      toast.error("No dashboard was started", { description: why.slice(0, 200) });
    } finally { setBusy(false); }
  };
  const sharedSpec = data?.cockpit.spec as DashboardSpec | undefined;
  // what the Ask panel asks about here, and what "Ask about this dashboard" hands it: the shared dashboard open
  const subject = data && sharedSpec
    ? dashboardSubject(connectionId, `shared:${owner}:${dashboardId}`, titleOfSpec(sharedSpec) || dashboardId, data.range) : null;
  useOnPage(subject);
  if (problem) return <ErrorState kind="Not read" what="This shared dashboard could not be read." means={problem}
    doors={[{ label: "Check again", onClick: recheck }, ...(onDraft ? [{ label: "Back to your draft", onClick: onDraft }] : [])]} />;
  const page = data?.cockpit.kind === "custom_app" ? data.cockpit.app : null;
  if (!opened || !data) return <div className="aug-fs-sm" data-testid="dashboard-loading" style={{ color: "var(--t3)" }}>Reading the shared dashboard…</div>;
  if (!sharedSpec && !page?.html) return <ErrorState kind="Not read" what="This publication has no readable page."
    means="Ask the owner to check the published version." doors={[{ label: "Check again", onClick: recheck }]} />;
  return (
    <div data-testid="dashboard-shared" data-owner={owner} data-dashboard={dashboardId}>
      <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap", marginBottom: 8 }}>

        <span className="aug-fs-sm" data-testid="dashboard-shared-by" style={{ color: "var(--t2)" }}>
          An App by {personName(data.published_by)}, for {data.published_to.map(t => t.name).join(", ")} · version {data.cockpit.version}
          {data.ontology?.current ? ` · ontology release ${numberOf(data.ontology.current)}` : ""} · read-only · Reading as {opened.publication.reader} · Live queries use your permissions
        </span>
        <CertificationMark compact menu={!canCertify} target={{ kind: "dashboard", ref: dashboardRef(connectionId, owner, dashboardId), connectionId }} />
        {subject && <Button size="xs" variant="ghost" data-testid="ask-about-dashboard" style={{ marginLeft: "auto" }} onClick={() => {
          if (subject) askAbout(subject);
        }}>Ask about this app</Button>}
        {onDraft ? (
          <Button size="xs" variant="secondary" data-testid="dashboard-back-to-draft" onClick={onDraft}>Back to your draft</Button>
        ) : (
          sharedSpec && <Button size="xs" variant="secondary" disabled={busy} onClick={() => void start()}>
            Start my dashboard from this
          </Button>
        )}
      </div>
      {data.ontology && sharedSpec && <PinStrip pin={data.ontology} spec={sharedSpec} />}
      <PublicationContext.Provider value={opened.publication}>
      {page?.html ? (
        <CustomAppFrame readOnly key={JSON.stringify([connectionId, owner, dashboardId, scope, data.cockpit.version])}
          appId={dashboardId} connectionId={connectionId} html={page.html} title={page.title} />
      ) : sharedSpec && <ComposedDashboard spec={sharedSpec} cards={cards} host={host} doors={doors} sym={data.currency_symbol || "$"}
        period={null}
        images={images} range={range} schema={schema} connectionId={connectionId} dashboardId={`shared:${owner}:${dashboardId}`}
        focus={fx.focus} onFocus={fx.setFocus} />}
      </PublicationContext.Provider>
    </div>
  );
}

/** How long after the last step of a resize it is kept: a burst of steps is ONE version (Arc AP-1). */
const KEEP_AFTER_MS = 900;

/** What the object door says when a row policy or a mask holds something back from a reader (pramanyx/ontology/security.py):
 *  a listing's "only the … objects … may see are shown", a count's "counted over only the … objects", a masked property,
 *  and a group or a person in none of the policy's groups. A preview says these in its banner. */
const WITHHELD = /may see are shown|counted over only the|masked for|sees no |none of its groups/;

/** Arc AP-8c — the cards of the person's own query a dashboard places, by id and title: what a value may read. */
export function placedQueries(spec: { elements?: Record<string, { type?: string; props?: Record<string, unknown> } | undefined> } | null | undefined,
  cards: { id: string; title?: string; sql?: string; render?: Record<string, unknown> }[]): { id: string; title: string }[] {
  const placed = new Set(Object.values(spec?.elements ?? {}).filter(el => el?.type === "Card").map(el => String(el?.props?.card ?? "")));
  // a query of the person's own carries how it is shown (Arc AP-7, `render.shown`)
  return cards.filter(c => placed.has(c.id) && (c.sql ?? "").trim() && c.render?.shown != null)
    .map(c => ({ id: c.id, title: c.title || "A query of yours" }));
}

/** When an open dashboard was last kept, after "Updated": "3 hours ago", "yesterday", "Nov 3". */
const keptWords = (iso: string) => { const w = modifiedWords(iso); return /^(Yesterday|Just now)$/.test(w) ? w.toLowerCase() : w; };

export function BriefingDashboards({ connectionId, schema, onOpenSource, onEvidence }: {
  connectionId: string;
  schema?: string;
  onOpenSource?: (iid: string) => void;
  onEvidence?: (iid: string) => void;
}) {
  const canCertify = useMe()?.permissions.includes("admin.manage_org") === true;
  // The period the cards are read for: the person's pick, else the latest complete month — a
  // dashboard is watched month by month, as the mock showed it.
  const [picked, setChosenRange] = useState<RangeChoice | null>(null);
  const [list, setList] = useState<DashboardList | null>(null);
  const [certified, setCertified] = useState<Record<string, Certification>>({});
  const [chosen, setChosen] = useState("");
  const [data, setData] = useState<PersonDashboard | null>(null);
  const [cards, setCards] = useState<CardState[]>([]);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const [refusal, setRefusal] = useState<DashboardKept | null>(null);
  const [showHistory, setShowHistory] = useState(false);
  // Arc CA — a custom app's Inspect, beside its page
  const [inspecting, setInspecting] = useState(false);
  const [newAppOpen, setNewAppOpen] = useState(false);
  // Arc CA — a custom app's Edit: pick a part on the page and say what to change
  const [appEditing, setAppEditing] = useState(false);
  // Arc AP-6 — building safely: what each element read (the checks chip), the group the builder previews the dashboard
  // as, the groups it may preview as, and what the object door said a preview withholds
  const [checks, setChecks] = useState<Record<string, ReadState>>({});
  const onReadState = useCallback((key: string, state: ReadState | null) => setChecks(c => {
    if (!state) { if (!(key in c)) return c; const rest = { ...c }; delete rest[key]; return rest; }
    return c[key]?.status === state.status && c[key]?.reason === state.reason ? c : { ...c, [key]: state };
  }), []);
  // a preview lasts while this dashboard is built: leaving the builder, or opening another, reads as the person again
  const [previewing, setPreviewing] = useState("");
  const [groups, setGroups] = useState<{ id: string; name: string }[]>([]);
  const [heldBack, setHeldBack] = useState<string[]>([]);
  /** Preview as a group, or as the person again with "" — what an earlier preview was told withheld goes with it. */
  const previewAsGroup = (group: string) => { setHeldBack([]); setPreviewing(group); };
  const onSaid = useCallback((line: string) => {
    // what a row policy or a mask holds back is said; a compiler's other notes are the pieces' own
    if (WITHHELD.test(line)) setHeldBack(w => (w.includes(line) ? w : [...w, line]));
  }, []);
  // Retire is on the toolbar (2026-10-09): inside History it read as absent — the usability walk-through's finding.
  const [retiring, setRetiring] = useState(false);
  // A new dashboard is made in a dialog over the page, opened only by New dashboard (the user, 2026-11-07: "a pop-up
  // overlay where I enter the details — at the moment everything is adjusted on the same plane"). While a draft or a
  // start is in flight the dialog is held: its Close drawn disabled, Escape and the scrim ignored.
  const [newOpen, setNewOpen] = useState(false);
  const [newBusy, setNewBusy] = useState(false);
  const openNew = () => { setNewBusy(false); setNewOpen(true); };
  // what a dashboard file was refused for, said above the home's list until the next one is read in
  const [importSaid, setImportSaid] = useState<string[]>([]);
  const [subscribing, setSubscribing] = useState(false);
  const [composing, setComposing] = useState(false);
  // The two doors by hand only: a note's words and an image are the person's, never a model's.
  const [noting, setNoting] = useState(false);
  const [imaging, setImaging] = useState(false);
  // Any recorded finding of the connection, as a card (B3); who the dashboard is published to (B5).
  const [picking, setPicking] = useState(false);
  // PENDING 54 — a question the agent answers on a rhythm
  const [questioning, setQuestioning] = useState(false);
  // Arc AP-7 — a query of the person's own, written for a section
  const [writing, setWriting] = useState<{ section: string | null } | null>(null);
  // the picker open, for a section (none: the first that holds pieces); and where a card, a note, an image or a finding
  // handed off from it lands
  // the user, 2026-11-19: the strip's chart, filter, words or picture is placed as a box first, then chosen in the panel
  const [placeKind, setPlaceKind] = useState<PlaceKind | null>(null);
  const [box, setBox] = useState<PlacedBox | null>(null);
  const [justPlaced, setJustPlaced] = useState<string | null>(null);
  const boxRef = useRef<PlacedBox | null>(null);
  boxRef.current = box;
  /** The piece a change made, set where the box waiting for it was set down — whichever door made it; the box is then done. */
  const boxed = useCallback((before: DashboardSpec, after: DashboardSpec): DashboardSpec => {
    const b = boxRef.current;
    if (!b) return after;
    const placed = intoBox(before, after, b);
    if (!placed) return after;
    boxRef.current = null;
    setBox(null);
    // the piece made is chosen, so its own setup — a filter's field, a chart's look — opens in the panel at once
    setJustPlaced(madeIn(before, after, b.section));
    return placed;
  }, []);
  // the canvas toolbar's Ask (2026-11-18): the change asked in words, drawn above the canvas while it is open
  const [asking, setAsking] = useState(false);
  const target = useRef<string | null>(null);
  const [editing, setEditing] = useState(false);
  useEffect(() => {
    if (!editing) return;
    let alive = true;
    getGroups().then(g => { if (alive) setGroups(g.groups.map(x => ({ id: x.id, name: x.name }))); }).catch(() => { /* no group to preview as */ });
    return () => { alive = false; };
  }, [editing]);
  const [placing, setPlacing] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [shared, setShared] = useState<SharedDashboardListed[]>([]);
  const [tick, setTick] = useState(0);
  // The dashboard is being read for a period while the cards on screen are still the period before.
  const [reading, setReading] = useState(false);
  // the ⋯ menu's "Certify or deprecate…": each asking opens the certification form beside the dashboard's facts
  const [certifying, setCertifying] = useState(0);
  const known = useRef<Set<string>>(new Set());
  const adopt = useRef(false);
  // what the version that places the adopted card says it did — a pinned card, or a query of the person's own (Arc AP-7)
  const adoptNote = useRef("");
  // Arc AP-1 — a change in the builder, or a resize, drawn at once (`draft`) and kept as one version per burst (`burst`)
  const [draft, setDraft] = useState<DashboardSpec | null>(null);
  const openId = data?.cockpit_id ?? "";
  const kept = data?.cockpit;
  const current = (draft ?? kept?.spec ?? null) as DashboardSpec | null;
  const compacted = useMemo(() => current && editing ? removeEmptyRows(current) : null, [current, editing]);
  // v15 — a dashboard that holds its period as a piece opens on the period that piece says
  const opensOn = periodOpensOn(current);
  const chosenRange: RangeChoice = picked ?? (opensOn ? { preset: opensOn } as RangeChoice : { preset: "previous_month" });
  // A dashboard is read as its cards are written, and cut only by its filters (the user, 2026-11-19: "Remove Period part as
  // dashboard filters alone should drive it"); a date filter's days are the cards' window (`focus.without_own_window`). The
  // Metrics page keeps its period: it is a ledger of measures, with no filters of its own.
  const range: BriefingRange | null = chosen === METRICS_DASHBOARD && chosenRange.preset !== "standing" ? chosenRange : null;
  // when this browser last saw a burst kept, and whether one is waiting or on its way — the builder's "saved" says them
  const [savedAt, setSavedAt] = useState<number | null>(null);
  const [pending, setPending] = useState(false);
  // the dashboard open now, by its id and its title
  const heldTitle = appTitle(kept, openId);
  // the Ask panel asks about the dashboard open here, for the period on screen
  useOnPage(data && chosen && chosen !== METRICS_DASHBOARD && !chosen.startsWith("shared:") && !editing
    ? dashboardSubject(connectionId, `${connectionId}:${openId}`, heldTitle, data.range.status === "standing" ? null : data.range)
    : null);
  // the builder's undo and redo: the specs before and after, in this sitting — each step back is kept as a version too
  const NO_STEPS = { past: [] as Step[], future: [] as Step[] };
  const [stacks, setStacks] = useState(NO_STEPS);
  const readAfterKeep = useRef(false);
  const burst = useRef<{ spec: DashboardSpec | null; dashboardId: string; note: string; timer: ReturnType<typeof setTimeout> | null;
    chain: Promise<void>; since: boolean }>({ spec: null, dashboardId: "", note: "", timer: null, chain: Promise.resolve(), since: false });

  const rangeKey = JSON.stringify(range ?? null);
  /** When the open dashboard's cards were last read — the title row's "last read". */
  const [readAt, setReadAt] = useState<string | undefined>(undefined);
  const reload = useCallback(() => setTick(t => t + 1), []);
  // a change allowed in the Ask panel's conversation reaches the dashboard on screen without a refresh
  useEffect(() => {
    window.addEventListener(DASHBOARD_CHANGED, reload);
    return () => window.removeEventListener(DASHBOARD_CHANGED, reload);
  }, [reload]);

  // The person's dashboards. Not before the page knows its connection: a list read for none held no dashboard, so it took
  // back the one a link had asked for, and the page landed on its home (seen live, 2026-11-24).
  useEffect(() => {
    if (!connectionId) return;
    let cancelled = false;
    listDashboards(connectionId).then(l => {
      if (cancelled) return;
      setList(l);
      const live = l.cockpits.filter(c => !c.retired);
      // Dashboards opens on its home (the user, 2026-11-18), unless another page asked for one or this tab has one open.
      const asked = askedToOpen(connectionId) || dashboardInAddress();
      setChosen(prev => {
        const want = asked || prev || appOpenInThisTab(connectionId);
        return want === METRICS_DASHBOARD || live.some(c => c.cockpit_id === want) || want.startsWith("shared:") ? want : "";
      });
    }).catch(e => { if (!cancelled) setProblem((e as Error).message); });
    // What others published to a group the person is in or a role they hold (B5). Nothing to
    // show is nothing to say: the strip simply has no such heading.
    listSharedDashboards(connectionId).then(s => { if (!cancelled) setShared(s); }).catch(() => { if (!cancelled) setShared([]); });
    // The organisation's word on each, for the home's marks and its Certified filter.
    readCertifications("dashboard", connectionId).then(m => { if (!cancelled) setCertified(m); }).catch(() => { if (!cancelled) setCertified({}); });
    return () => { cancelled = true; };
  }, [connectionId, tick]);

  // back on the home from an app, its list is read again: what changed while the app was open — its picture, its name, a
  // new version — is what its card shows (2026-12-03: a picture taken a moment before showed the layout still)
  const wasOpen = useRef("");
  useEffect(() => {
    if (wasOpen.current && !chosen) reload();
    wasOpen.current = chosen;
  }, [chosen, reload]);

  // the board study — what this reader chose by clicking a mark, kept in their browser for the dashboard open
  const fx = useDashboardFocus(chosen && chosen !== METRICS_DASHBOARD && !chosen.startsWith("shared:") ? `${connectionId}:${chosen}` : null);

  // The chosen dashboard, read for the page's range, each card it places run through the guards.
  useEffect(() => {
    if (!chosen || chosen === METRICS_DASHBOARD || chosen.startsWith("shared:")) { setData(null); return; }
    // a dashboard asked for by a link is read once the connection is known — read for none, it was refused (a 422)
    if (!connectionId) return;
    let cancelled = false;
    setReading(true);
    (async () => {
      try {
        const read = await getDashboard(connectionId, chosen, range);
        const dashboard = read.cockpit;
        const placed = new Set(dashboard.spec ? cardsPlaced(dashboard.spec) : []);
        const runs = await Promise.all(read.cards.filter(c => placed.has(c.id)).map(async (card): Promise<CardState> => {
          // Arc AP-8 — a query reading the dashboard's values is run by its own cell, with them
          if (valuesRead(card.sql).length) return { card };
          try { return { card, run: await runCard(card.id, range, { compare: true, focus: focusOfCard(dashboard.spec, fx.focus, card.id) }) }; }
          catch { return { card, failed: true }; }
        }));
        if (cancelled) return;
        // A card pinned from here lands on the dashboard in view (§6 item 36(k)).
        if (adopt.current && dashboard.spec && !dashboard.retired) {
          adopt.current = false;
          const fresh = read.cards.filter(c => !known.current.has(c.id) && !placed.has(c.id));
          if (fresh.length) {
            let spec = dashboard.spec as DashboardSpec;
            for (const c of fresh) spec = placeCard(spec, c.id, target.current ?? undefined);
            target.current = null;
            const note = adoptNote.current || "a card pinned from the Briefing";
            adoptNote.current = "";
            try { await keepDashboard(connectionId, chosen, spec, note); reload(); return; }
            catch (e) { if (e instanceof DashboardRefused) setRefusal(e.outcome); }
          }
        }
        known.current = new Set(read.cards.map(c => c.id));
        setData(read); setCards(runs); setProblem(""); setReadAt(new Date().toISOString());
      } catch (e) {
        if (!cancelled) setProblem((e as Error).message || "The dashboard could not be read.");
      } finally {
        if (!cancelled) setReading(false);
      }
    })();
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the range and the focus are read through their keys
  }, [connectionId, chosen, rangeKey, tick, fx.key]);

  const write = useCallback(async (act: () => Promise<DashboardKept>, done: (k: DashboardKept) => string) => {
    setBusy(true); setRefusal(null);
    try {
      const kept = await act();
      toast.success(done(kept));
      reload();
      return true;
    } catch (e) {
      if (e instanceof DashboardRefused) setRefusal(e.outcome);
      else toast.error("That did not go through", { description: (e as Error).message.slice(0, 160) });
      return false;
    } finally { setBusy(false); }
  }, [reload]);

  /** Open another dashboard. From the builder's own picker it opens in the builder; anywhere else, to be read. */
  const choose = (id: string, keepEditing = false) => {
    if (burst.current.timer) sendBurst();
    setDraft(null);
    setChosen(id); if (connectionId) keepAppOpenInThisTab(connectionId, id); setShowHistory(false); setRefusal(null); setProblem("");
    setPicking(false); setPublishing(false); setNoting(false); setImaging(false); setComposing(false); setQuestioning(false);
    setEditing(keepEditing); setStacks(NO_STEPS); previewAsGroup("");
  };

  // The rail's Apps chosen from another page opens the list (audit 2026-12-08, A15) — an app being built stays in its builder
  const toList = useRef(() => {});
  useEffect(() => { toList.current = () => { if (!editing) choose(""); }; });
  useEffect(() => {
    const go = () => toList.current();
    window.addEventListener(APPS_LIST_EVENT, go);
    return () => window.removeEventListener(APPS_LIST_EVENT, go);
  }, []);

  // A link that names a dashboard while this page is open (Discover's, `lib/addressOnce.ts`) opens it here; on arrival the
  // list's own read takes the word (`dashboardInAddress`), so a cold load opens it exactly as before.
  useFromAddress([DASHBOARD_PARAM], ({ [DASHBOARD_PARAM]: id }) => choose(id));

  const refreshOne = useCallback(async (id: string) => {
    try {
      const run = await runCard(id, range, { compare: true, focus: focusOfCard(kept?.spec, fx.focus, id) });
      setCards(cs => cs.map(c => (c.card.id === id ? { ...c, run, failed: false } : c)));
    } catch {
      setCards(cs => cs.map(c => (c.card.id === id ? { ...c, failed: true } : c)));
      toast.error("Couldn't refresh card", { description: "The query failed the trust guards or the source is unavailable." });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the range and the focus are read through their keys
  }, [rangeKey, fx.key]);

  // One edit of the spec by hand, kept as the next version: what every door on a tile comes to. It is made on the newest
  // spec — a burst still waiting is folded into it, not kept after it — and kept after any keep already on its way, so
  // a resize landing late never takes back a note just placed (Arc AP-1).
  const edit = useCallback((change: (s: DashboardSpec) => DashboardSpec, note: string, said: string) => {
    if (!kept?.spec) return;
    const b = burst.current;
    const base = (b.spec && b.dashboardId === openId ? b.spec : kept.spec) as DashboardSpec;
    if (b.timer) { clearTimeout(b.timer); b.timer = null; }
    if (b.spec) { b.spec = null; setDraft(null); setPending(false); }
    b.chain = b.chain.then(() => write(() => keepDashboard(connectionId, openId, boxed(base, change(base)), note), () => said).then(() => undefined));
  }, [connectionId, data, write, boxed]);

  // Arc AP-1 — a resize is drawn at once and kept as ONE version per burst of steps, a moment after the last. The cards
  // are not read again: the room changed, and nothing measured did. Keeps go one after another, never two at once, and
  // a newer burst is never undone by an older one landing.
  const sendBurst = useCallback(() => {
    const b = burst.current;
    if (b.timer) { clearTimeout(b.timer); b.timer = null; }
    const sent = b.spec, dashboardId = b.dashboardId, note = b.note;
    if (!sent || !dashboardId) return;
    b.chain = b.chain.then(async () => {
      try {
        const k = await keepDashboard(connectionId, dashboardId, sent, note);
        setData(d => (d && d.cockpit_id === dashboardId ? { ...d, cockpit: { ...d.cockpit, spec: sent, version: k.version ?? d.cockpit.version } } : d));
        burst.current.since = true;
        setSavedAt(Date.now());
        // a duplicate placed a card made for it: read the cards again, now the dashboard places it
        if (readAfterKeep.current) { readAfterKeep.current = false; reload(); }
        // what a refused keep said is no longer so once a later one is kept
        setRefusal(null);
      } catch (e) {
        if (e instanceof DashboardRefused) setRefusal(e.outcome);
        else toast.error("The new size was not kept", { description: (e as Error).message.slice(0, 160) });
      } finally {
        if (burst.current.spec === sent) { burst.current.spec = null; setDraft(null); setPending(false); }
      }
    });
  }, [connectionId]);
  const keepSoon = useCallback((change: (s: DashboardSpec) => DashboardSpec, note: string) => {
    if (!kept?.spec) return;
    const b = burst.current;
    const same = b.spec && b.dashboardId === openId;
    const prev = (same ? b.spec : kept.spec) as DashboardSpec;
    const next = boxed(prev, change(prev));
    b.spec = next; b.dashboardId = openId; b.note = note;
    setDraft(next); setPending(true);
    if (b.timer) clearTimeout(b.timer);
    b.timer = setTimeout(sendBurst, KEEP_AFTER_MS);
  }, [data, sendBurst, boxed]);
  // a burst still waiting is kept before the page leaves it
  useEffect(() => () => { if (burst.current.timer) sendBurst(); }, [sendBurst]);

  // Arc AP-1 — in the builder every change goes through here: drawn at once, kept with the burst, and undoable.
  // v15 — the period, for the Period piece: what the cards are read for, and the reader's choice of another
  const periodDoor: PeriodDoor | null = data && chosen === METRICS_DASHBOARD ? {
    value: chosenRange, onChange: setChosenRange, reading, disabled: busy,
    showing: data.range.status === "standing" || reading ? null : data.range,
  } : null;
  // where the dashboard holds its period as a piece, the period above it goes: it is chosen on the dashboard itself
  const periodPlaced = holdsPeriod(current);
  const change = useCallback((next: DashboardSpec, note: string) => {
    if (!current) return;
    setStacks(st => ({ past: [...st.past.slice(-49), current], future: [] }));
    keepSoon(() => next, note);
  }, [current, keepSoon]);
  // A chart's own settings live on its card, not in the spec: each kept change of one is a step of its own, so Undo takes
  // a viz back as it takes a move back (audit 2026-12-08, R7a: Undo reverted the duplicate and the title, never the viz).
  const cardChanged = useCallback((before: StoredCard, after: StoredCard) => {
    setStacks(st => ({ past: [...st.past.slice(-49), { card: { before, after } }], future: [] }));
  }, []);
  const putCard = (c: StoredCard) => {
    updateCard(c.id, c).then(reload).catch(e =>
      toast.error("That did not go through", { description: (e as Error).message.slice(0, 160) }));
  };
  const undo = () => {
    const prev = stacks.past.at(-1);
    if (!prev || !current) return;
    if (isCardStep(prev)) {
      setStacks({ past: stacks.past.slice(0, -1), future: [...stacks.future, prev] });
      putCard(prev.card.before);
      return;
    }
    setStacks({ past: stacks.past.slice(0, -1), future: [...stacks.future, current] });
    keepSoon(() => prev, "undone by hand");
  };
  const redo = () => {
    const next = stacks.future.at(-1);
    if (!next || !current) return;
    if (isCardStep(next)) {
      setStacks({ past: [...stacks.past, next], future: stacks.future.slice(0, -1) });
      putCard(next.card.after);
      return;
    }
    setStacks({ past: [...stacks.past, current], future: stacks.future.slice(0, -1) });
    keepSoon(() => next, "redone by hand");
  };
  const done = () => {
    if (burst.current.timer) sendBurst();
    setEditing(false); setShowHistory(false); setRetiring(false); setPublishing(false);
    setStacks(NO_STEPS); previewAsGroup("");
  };
  // the rail folds to its icons while the builder is open, and comes back as the person keeps it
  useEffect(() => (editing ? foldNavFor() : undefined), [editing]);

  // Arc AP-1 — read first: a dashboard being read offers its reader's own doors only, and the builder all of them, each
  // change kept through `change` so that it can be undone
  // what each piece read is counted as the page is read too: its picture is taken once all have (`useKeepPreview`)
  const readDoors = useMemo<DashboardDoors>(() => ({ onRefresh: refreshOne, onOpenSource, onEvidence, onReadState }),
    [refreshOne, onOpenSource, onEvidence, onReadState]);
  const editDoors = useMemo<DashboardDoors>(() => {
    const on = (fn: (s: DashboardSpec) => DashboardSpec, note: string) => { if (current) change(fn(current), note); };
    return {
      onRefresh: refreshOne, onOpenSource, onEvidence,
      onRemove: (id: string) => on(s => takeOffCard(s, id), "a card taken off"),
      onTakeOff: (key: string) => on(s => takeOff(s, key), "taken off by hand"),
      onEditNote: (key: string, text: string) => on(s => editNote(s, key, text), "a note's words changed by hand"),
      onRecaption: (key: string, caption: string) => on(s => recaption(s, key, caption), "an image's caption changed by hand"),
      onPlaceTable: (entity: string, segment: string) => on(s => placePiece(s, "ObjectTable", { entity, segment, size: "wide" }).spec,
        "an objects table placed from a process board"),
      // a size, a place on the grid, or both (free placement, v14): the version says which
      onRegrid: (key: string, box: Box, measured: Record<string, Box>) => {
        const was = current?.elements[key]?.props ?? {};
        const sized = box.w !== was.w || box.h !== was.h;
        on(s => regrid(s, key, box, measured), sized ? "resized by hand" : "placed on the grid by hand");
      },
      // the board study — a piece dragged by its header, or Alt+Shift+arrows, lands beside another
      onMove: (key: string, target: string, place: "before" | "after") => on(s => moveTo(s, key, target, place), "moved by hand"),
      onFilterWidth: (grades: number) => on(s => setFilterWidth(s, grades), "the filter column resized by hand"),
      // as the peer product does: the filters panel open or put away when the dashboard is edited is what readers first see
      onFiltersShut: (shut: boolean) => on(s => setProps(s, s.root, { filters_shut: shut || null }),
        shut ? "the filters panel put away by hand" : "the filters panel opened by hand"),
      onAddGlobalFilter: () => { if (!current) return null; const made = addGlobalFilter(current); if (made.key) change(made.spec, "a global filter added by hand"); return made.key; },
      // Arc AP-4 — an empty section's offer: the piece picker for it, or sections of its own
      // an empty section's "Add a piece": a chart's box set down across its top, chosen in the panel
      onAddPiece: (section: string) => { setPlaceKind(null); setBox({ kind: "chart", section, x: 1, y: 1, w: 12, h: PLACE_SIZE.chart.h, measured: {} }); },
      onLayOut: (section: string, layout: Layout) => on(s => layOut(s, section, layout), `laid out in ${layout} by hand`),
      // the study's R18 — pages, made and changed on the canvas
      pages: {
        add: () => { if (!current) return null; const made = addPage(current); change(made.spec, "a page added by hand"); return made.name; },
        rename: (key: string, label: string) => on(s => rename(s, key, label), "a page renamed by hand"),
        duplicate: (key: string) => { if (!current) return null; const made = duplicatePage(current, key); if (made.name) change(made.spec, "a page copied by hand"); return made.name; },
        remove: (key: string) => on(s => removePage(s, key), "a page taken off by hand"),
        hide: (key: string, hidden: boolean) => on(s => setProps(s, key, { hidden: hidden || null }), hidden ? "a page hidden from readers by hand" : "a page shown to readers by hand"),
      },
    };
  }, [current, change, refreshOne, onOpenSource, onEvidence]);
  const host = useMemo(() => hostStateOf(data?.range.status ?? "standing", cards), [data?.range.status, cards]);
  // Where each image's bytes are read from: the API, with this reader's own access.
  const images = useMemo<Record<string, ImageStamp>>(() => Object.fromEntries(
    Object.entries(data?.images ?? {}).map(([id, s]) => [id, { ...s, url: dashboardImageUrl(connectionId, id) }])),
  [data?.images, connectionId]);

  // The shell's title row (2026-11-10, ROADMAP §6 item 64; the dashboard mockup): the open dashboard is the title, and
  // its state the chip — Editing while it is built, Published or a draft its readers do not see yet, Shared with you.
  const inShell = useInShell();
  const appNow = appWords(kept ?? { version: 0, published_to: [] });
  // the dashboard read is the one chosen (not the one before it, still on screen while the next is read)
  const ownOpen = !!kept && openId === chosen;
  const sharedNow = chosen.startsWith("shared:") ? shared.find(x => `shared:${x.owner}/${x.cockpit_id}` === chosen) : undefined;
  // The builder is a work surface (the user, 2026-11-10: "no header banners, no breadcrumbs"): while a dashboard is
  // built the shell draws no breadcrumb or title row — the builder's own bar says what is open, Editing, and its doors.
  const openTitle = chosen === METRICS_DASHBOARD ? "Metrics"
    : sharedNow ? (sharedNow.title || sharedNow.cockpit_id)
    : (list?.cockpits.find(c => c.cockpit_id === chosen)?.title || undefined);
  // An open dashboard's way back to the home, named by where it goes: "‹ Dashboards" before its title.
  useChromeBack(newOpen ? () => { if (!newBusy) setNewOpen(false); } : chosen && !editing ? () => choose("") : null);
  usePageChrome(editing && inShell ? { bare: true, noScope: true } : {
    title: newOpen || newAppOpen ? "New app" : chosen ? openTitle : "Apps",
    // an open dashboard takes the row under its title; the Metrics page keeps its period there
    ...(chosen && chosen !== METRICS_DASHBOARD ? { noScope: true } : {}),
    // an open app's title row is "‹ Apps", its name, when it was kept, Edit, Publish and ⋯ (the user, 2026-11-19, with the
    // way back added by the 2026-12-08 audit, A15: a person can always get back — the rail's row alone was not seen as one);
    // its draft or published state said by Publish and the status strip
    ...(chosen ? { trail: [openTitle ?? chosen] } : {}),
    status: editing ? { label: "Editing", tone: "info" }
      : sharedNow ? { label: `Shared by ${person(sharedNow.published_by || sharedNow.owner)}` }
      : ownOpen && kept?.published_to?.length && appNow.draft
        ? { label: `Draft · readers see version ${appNow.readersSee}`, tone: "warning", title: appNow.title }
        : undefined,
  });

  // a favourite, as the Apps list keeps it (`useAppStars`)
  const { stars: starredApps, toggleStar } = useAppStars(connectionId);
  const appName = appTitle(kept, chosen);
  const starred = !!chosen && starredApps.includes(chosen);
  // a favourite, as in the Apps list — the reference's star beside the name, on a canvas and on a written page alike
  const starDoor = (
    <Button size="icon-xs" variant="ghost" data-testid="dashboard-star" aria-pressed={starred}
      aria-label={starred ? `Take ${appName} off your favorites` : `Add ${appName} to your favorites`}
      title={starred ? "In your favorites" : "Add to your favorites"} onClick={() => toggleStar(chosen)}>
      <Icon name={starred ? "starred" : "star"} size={14} />
    </Button>
  );
  // the person's picture of this app as they see it, once every piece has read and nothing is chosen (2026-12-03) — what
  // its card in the Apps list shows, to them alone
  const viewed = useRef<HTMLDivElement>(null);
  const settled = !!data && !editing && !draft && !reading && !(fx.focus?.length) && Object.keys(checks).length > 0
    && Object.values(checks).every(c => c.status !== "reading");
  useKeepPreview(viewed, connectionId, openId, kept?.version ?? null, settled);

  if (list === null) {
    return <div className="aug-fs-sm" data-testid="dashboards-loading" style={{ color: "var(--t3)", padding: "24px 32px" }}>Reading your apps…</div>;
  }

  const live = list.cockpits.filter(c => !c.retired);
  const drawn = kept && !kept.retired && kept.spec != null;
  // Arc ED-4 — which version an App's readers read, and whether a change since is a draft
  const app = appWords(kept ?? { version: 0, published_to: [] });
  const pinned = list.shared_cards + list.own_cards;
  const lines = new Map<string, CardLine>((data?.cards ?? []).map(c => [c.id, { title: c.title }]));

  const noneYet = (
        <EmptyState icon="gauge" variant="inline"
          title={list.cockpits.length ? "You have no dashboards in use" : "You have no dashboards yet"}
          action={pinned > 0 ? (
            <Button variant="secondary" size="sm" disabled={busy}
              onClick={() => void write(() => startMyDashboard(connectionId), () => "“My dashboard” started from your pinned cards.")}>
              Start “My dashboard” from {pinned} pinned {pinned === 1 ? "card" : "cards"}
            </Button>
          ) : (
            <Button variant="secondary" size="sm" onClick={openNew}>New dashboard</Button>
          )}>
          Start with pinned cards or create a private dashboard for a business area.
        </EmptyState>
  );

  // a dashboard's versions, newest first, each one a person may go back to
  const historyPanel = kept && data ? (
    <div style={{ margin: "8px 0 12px" }}>
      <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 6 }}>
        <span className="aug-fs-sm" data-testid="dashboard-version" style={{ color: "var(--t3)" }}>
          Version {kept.version} · {kept.written_by_model ? "drafted, kept" : "kept"} by {person(kept.approved_by)} · {formatDateTime(kept.kept_at)}
        </span>
      </div>
      <ol data-testid="dashboard-history" style={{ listStyle: "none", margin: 0, padding: 0 }}>
        {data.history.map(v => (
          <li key={v.artifact_id} className="aug-fs-chrome" style={{ display: "flex", alignItems: "baseline", gap: 12, padding: "7px 0", borderBottom: "1px solid var(--b0)", color: "var(--t2)", flexWrap: "wrap" }}>
            <span style={{ color: "var(--t1)", fontWeight: 500, minWidth: 74 }}>Version {v.version}</span>
            <span className="aug-fs-sm" style={{ flex: 1, minWidth: 0 }}>
              {/* Arc AP-6 — what it changed, in words; a server before the words says its counts, as before */}
              {v.said ? (v.said.length > 0 && (
                <span data-testid="dashboard-history-said" style={{ display: "block", color: "var(--t1)" }}>{v.said.join(" · ")}</span>
              )) : <>{v.retired ? "Retired" : changed(v.changes)} · </>}
              {person(v.approved_by)} · {formatDateTime(v.kept_at)}
              {v.source ? ` · ${v.source}` : ""}{v.note ? ` · ${v.note}` : ""}
              {kept.published_version === v.version && (
                <span data-testid="dashboard-history-read" style={{ color: "var(--t1)" }}> · what its readers read</span>
              )}
            </span>
            {v.current ? <span style={{ color: "var(--t3)" }}>current</span> : v.retired ? null : (
              <Button variant="ghost" size="xs" disabled={busy}
                onClick={() => void write(() => restoreDashboard(connectionId, openId, v.version),
                  k => (k.status === "unchanged" ? "That is the version you are on." : `Back to version ${v.version}, kept as version ${k.version}.`))}>
                Go back to this
              </Button>
            )}
          </li>
        ))}
      </ol>
    </div>
  ) : null;

  // what may be added by hand, each in its own composer — placed by `edit`, kept at once
  const composers = kept && data ? (
    <>
      {composing && (
        <div style={{ marginTop: 8 }}>
          <NewCardComposer connectionId={connectionId} schema={schema} startOpen
            onClose={() => setComposing(false)}
            onCreated={() => { adopt.current = true; reload(); }} />
        </div>
      )}
      {noting && (
        <NoteComposer busy={busy} onClose={() => setNoting(false)}
          onPlace={text => { const at = target.current ?? undefined; target.current = null;
            edit(s => placeNote(s, text, at), "a note written by hand", "Placed. Its author and date are stamped as it is kept."); setNoting(false); }} />
      )}
      {questioning && (
        <QuestionComposer connectionId={connectionId} schema={schema} busy={busy} onClose={() => setQuestioning(false)}
          onKept={(automation, first, rhythm) => { const at = target.current ?? undefined; target.current = null;
            edit(s => placeQuestion(s, automation, first || undefined, at), "a question kept by hand",
              rhythm === "ask" ? "Placed. It is asked only when you ask." : "Placed. Its first answer comes on its rhythm.");
            setQuestioning(false); }} />
      )}
      {imaging && (
        <ImageComposer connectionId={connectionId} busy={busy} onClose={() => setImaging(false)}
          onPlace={(objectId, caption) => { const at = target.current ?? undefined; target.current = null;
            edit(s => placeImage(s, objectId, caption, at), "an image uploaded by hand", "Placed. The upload is stamped with your name and the date."); setImaging(false); }} />
      )}
      {placing && (
        <OntologyPieceComposer connectionId={connectionId} schema={schema} spec={(current ?? kept.spec) as DashboardSpec} busy={busy}
          onClose={() => setPlacing(false)}
          onPlace={(change, note, said) => { edit(change, note, said); setPlacing(false); }} />
      )}
      {picking && (
        <FindingPicker connectionId={connectionId} schema={schema} busy={busy}
          placed={new Set(cards.map(c => findingOfCard(c.card)).filter(Boolean))}
          onPlaced={() => { adopt.current = true; reload(); }} onClose={() => setPicking(false)} />
      )}
      {publishing && (
        <PublishPanel connectionId={connectionId} dashboardId={openId} busy={busy}
          publishedTo={(kept.published_to ?? []) as DashboardAudience[]} draft={app.draft} readersSee={app.readersSee}
          onDone={write} onClose={() => setPublishing(false)} />
      )}
    </>
  ) : null;

  // Retire, asked once more before it is done — from the builder's bar or the view's ⋯.
  const retireConfirm = retiring && data && (
    <Callout tone="amber" style={{ margin: "0 0 10px" }} data-testid="dashboard-retire-confirm">
    <span className="aug-fs-sm" style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
      Retire this app? It leaves your apps for good and cannot be brought back; its history stays in the record.
      <Button size="xs" disabled={busy} onClick={() => {
        setRetiring(false); setEditing(false); previewAsGroup("");
        void write(() => retireDashboard(connectionId, openId), () => "App retired. Its history stays.");
      }}>Retire it</Button>
      <Button size="xs" variant="ghost" onClick={() => setRetiring(false)}>Keep it</Button>
    </span>
  </Callout>
  );
  // Arc AP-1 — the builder: the dashboard between its layout and the setup of what is chosen, in place of the strip
  if (editing && drawn && data && current && chosen !== METRICS_DASHBOARD && !chosen.startsWith("shared:")) {
    const at = savedAt ?? (kept.kept_at ? Date.parse(kept.kept_at) : NaN);
    const saved = pending ? "Saving…"
      : `saved ${Number.isNaN(at) ? "" : new Date(at).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })} · version ${kept.version}`;
    const shut = () => { setComposing(false); setNoting(false); setImaging(false); setPicking(false); setPlacing(false); setQuestioning(false); };
    // every door of the canvas toolbar puts away what another opened, so one thing is open at a time
    const only = (open: () => void) => () => { shut(); setPlaceKind(null); setBox(null); setAsking(false); open(); };
    const placeButtons = async () => {
      try {
        const declared = Object.values(await getDeclaredActions(connectionId, schema));
        if (!declared.length) { toast.error("No action is declared here", { description: "Declare one in Ontology ▸ Actions, then place its button." }); return; }
        const placed = placePiece(current, "ActionButtons", { buttons: [{ action: declared[0].id }] });
        if (placed.key) change(placed.spec, "action buttons placed by hand");
      } catch (e) {
        toast.error("The declared actions could not be read", { description: (e as Error).message.slice(0, 160) });
      }
    };
    const tools: CanvasTools = {
      active: asking ? "ask" : placeKind ?? box?.kind
        ?? (noting ? "text" : imaging ? "image" : composing || picking || placing || questioning ? "chart" : null),
      onChoose: only(() => {}),
      onAsk: asking ? only(() => {}) : only(() => setAsking(true)),
      onText: only(() => setPlaceKind("text")),
      onImage: only(() => setPlaceKind("image")),
      onButtons: only(() => { void placeButtons(); }),
      busy,
    };
    return (
      <div data-testid="briefing-dashboards" style={{ flex: 1, minHeight: 0, display: "flex", flexDirection: "column", overflow: "hidden" }}>
        <DashboardBuilder spec={current} onChange={change} cardTitle={id => lines.get(id)?.title} connectionId={connectionId} schema={schema}
          copyCard={async id => {
            const made = await copyStoredCard(id);
            if (made.shared) {
              toast.info("The copy reads the same governed metric's card", {
                description: "A dashboard shows a governed metric once, so a change to this chart changes both pieces." });
              return id;
            }
            readAfterKeep.current = true;
            return made.id;
          }}
          onFollow={async (name, def) => {
            // a dataset's statement changed (the user, 2026-11-19: "link them"): every chart built on it follows, or none does
            const out = await followDataset(connectionId, current, name, def, id => data.cards.find(c => c.id === id));
            if ("refused" in out) return out.refused;
            edit(s => withFollowed(s, name, def, out.swaps), "a dataset's statement changed by hand, and the charts built on it",
              `Kept. ${out.charts} ${out.charts === 1 ? "chart reads" : "charts read"} the new statement.`);
            return [];
          }}
          release={data.ontology?.current && data.ontology.pinned === data.ontology.current ? numberOf(data.ontology.current) : null}
          onAddPiece={(_section, what) => { shut(); setAsking(false); setBox(null); setPlaceKind(what === "filter" ? "filter" : "chart"); }}
          placing={{ kind: placeKind, box, chosen: justPlaced, onPlaced: b => { setPlaceKind(null); setBox(b); }, onCancel: () => setPlaceKind(null), onBox: () => {},
            onArm: k => { shut(); setAsking(false); setBox(null); setPlaceKind(k); } }}
          checks={checks} tools={tools}
          cardReads={id => valuesRead(data.cards.find(c => c.id === id)?.sql)}
          queryCards={placedQueries(current, data.cards)}
          cardDates={() => {
            const placed = new Set(Object.values(current.elements).filter(e => e.type === "Card").map(e => String(e.props.card ?? "")));
            return cards.filter(c => placed.has(c.card.id)).map(c => ({
              id: c.card.id, title: c.card.title, date: c.run?.scoped?.grain ?? null, standing: !!c.run?.scoped?.standing,
            }));
          }}
          cardHolds={cardId => {
            // v17 — what the card's last run offers to draw: number columns of its table, fields whose values it colours
            const cs = cards.find(c => c.card.id === cardId);
            const render = (cs?.card.render ?? {}) as { shown?: Partial<QueryShown>; chartType?: string | null;
              viz?: { type?: string; metric?: string | null; colorField?: string; colorScale?: string } };
            const holds = holdsOf(cs?.run as Parameters<typeof holdsOf>[0], render.shown, {
              type: render.viz?.type && render.viz.type !== "auto" ? render.viz.type : render.chartType ?? null,
              measure: render.viz?.metric ?? null, colorField: render.viz?.colorField ?? null, colorScale: render.viz?.colorScale ?? null });
            // a query's own chart colours its values in its editor's Color, beside the field that colours them — not again below
            return render.shown && !isOtherKind(render.viz?.type) ? { ...holds, fields: [] } : holds;
          }}
          onUndo={stacks.past.length > 0 ? undo : undefined} onRedo={stacks.future.length > 0 ? redo : undefined}
          bar={(
            <EditBar saved={saved} onDone={done}
              picker={(
                // the app's name as its title, as the app screens' reference titles an app being built (2026-12-03) — still
                // the way to another app, opened from the name itself
                <SelectField bespoke aria-label="The dashboard being edited" value={chosen} onChange={e => choose(e.target.value, true)}
                  style={{ maxWidth: 420, fontSize: 18, fontWeight: 600, background: "transparent", boxShadow: "none", paddingLeft: 4, height: 34 }}>
                  {live.map(c => <option key={c.cockpit_id} value={c.cockpit_id}>{c.title || c.cockpit_id}</option>)}
                </SelectField>
              )}
              actions={(
                <>
                  {groups.length > 0 && (
                    <SelectField aria-label="Preview as" data-testid="builder-preview-as" value={previewing}
                      onChange={e => previewAsGroup(e.target.value)} style={{ maxWidth: 260 }}>
                      <option value="">Preview as · you</option>
                      {withUniqueKeys(groups, g => g.id).map(([k, g]) => <option key={k} value={g.id}>Preview as {g.name}</option>)}
                    </SelectField>
                  )}
                  {compacted && <Button size="xs" variant="secondary" disabled={busy}
                    title="Close empty rows across the dashboard. Keep card sizes and columns."
                    onClick={() => change(compacted, "Removed empty grid rows")}>Remove gaps</Button>}
                  <Button size="xs" variant="ghost" aria-expanded={showHistory} data-testid="builder-history" onClick={() => {
                    if (!showHistory && burst.current.since) { burst.current.since = false; reload(); }
                    setShowHistory(h => !h);
                  }}><Icon name="history" /> History</Button>
                  <Button size="xs" variant={kept.published_to?.length ? "secondary" : "ghost"} disabled={busy} data-testid="dashboard-publish-open"
                    aria-expanded={publishing} title={app.title || "Share this app, as it stands, with a group you belong to or a role you hold."}
                    onClick={() => setPublishing(p => !p)}>
                    <Icon name="send" /> {app.label}
                  </Button>
                  <Button size="xs" variant="ghost" disabled={busy} data-testid="dashboard-retire-open" aria-expanded={retiring}
                    title="Take this app off your apps for good. Its history stays in the record."
                    onClick={() => setRetiring(r => !r)}><Icon name="close" /> Retire</Button>
                </>
              )} />
          )}
          // the board study — the card's own chart editor held in the panel, and the statement it ran
          cardChart={cardId => {
            const cs = cards.find(c => c.card.id === cardId);
            const own = !!(cs?.card.render as { shown?: unknown } | undefined)?.shown;
            // a person's own query: the one chart editor, driving its setup and its chart settings alike
            if (cs && own) {
              const root = current.root;
              const colors: KeptValueColors = {
                kept: (current.elements[root]?.props.colors ?? {}) as KeptValueColors["kept"],
                choose: (field, value, slot) => {
                  const keptNow = (current.elements[root]?.props.colors ?? {}) as KeptValueColors["kept"];
                  const forField = { ...(keptNow[field] ?? {}) };
                  if (slot) forField[value] = slot; else delete forField[value];
                  const next = { ...keptNow };
                  if (Object.keys(forField).length) next[field] = forField; else delete next[field];
                  change(setProps(current, root, { colors: Object.keys(next).length ? next : null }),
                    slot ? "a value's colour kept on the dashboard by hand" : "a value's colour let go by hand");
                },
              };
              // what it is built on, under its Visualization: the dataset, opened in the Data pane, and the way to another
              const dataset = (
                <DatasetLine spec={current} cardId={cardId} onMove={async to => {
                  const out = await moveToDataset(connectionId, current, cs.card, to);
                  if ("refused" in out) return out.refused;
                  const label = current.datasets?.[to]?.label ?? to;
                  edit(s => builtOn(swapCard(s, cardId, out.cardId), out.cardId, to), "a chart built on another dataset by hand",
                    out.reset ? `Now built on ${label}. Its fields were set again from the columns of ${label}.` : `Now built on ${label}.`);
                  return [];
                }} />
              );
              return <QueryChartEditor key={cardId} cs={cs} onKept={reload} onChanged={cardChanged} colors={colors} dataset={dataset} />;
            }
            return <ChartDock key={cardId} cardKey={cardId} charted={!!cs && tileShape(cs) === "rows"} />;
          }}
          cardSql={cardId => {
            const cs = cards.find(c => c.card.id === cardId);
            return <CardSql cs={cs} readsValues={!!cs && valuesRead(cs.card.sql).length > 0} />;
          }}
          cardSetup={cardId => {
            // Arc AP-7 — a card of the person's own query is set up here: its SQL, how it is shown, and Keep
            const held = data.cards.find(c => c.id === cardId);
            if (!held || !held.own || !(held.render as { shown?: unknown })?.shown) return null;
            // a chart built on a dataset reads the dataset's statement: changed in the Data pane, for every chart on it
            const on = datasetOfCard(current, cardId);
            const dataset = on ? current.datasets?.[on] : undefined;
            if (on && dataset) {
              return <BuiltOnDataset label={dataset.label} table={dataset.table ?? null}
                onOwnSql={() => change(builtOn(current, cardId, null), "a chart given its own query by hand, on no dataset now")} />;
            }
            return (
              <QuerySetup key={held.id} connectionId={connectionId} card={held} values={current.values ?? {}} shapeElsewhere
                onKept={(kept, replaced) => replaced
                  && edit(s => swapCard(s, replaced, kept.id), "a query of your own changed by hand", `Kept the change to “${kept.title}”.`)} />
            );
          }}
          aside={showHistory ? (
            <div data-testid="builder-history-panel" style={{ padding: "4px 14px" }}>
              <div style={{ display: "flex", alignItems: "center", padding: "8px 0" }}>
                <span className="aug-label">History</span>
                <Button size="xs" variant="ghost" style={{ marginLeft: "auto" }} onClick={() => setShowHistory(false)}>Back to the setup</Button>
              </div>
              {historyPanel}
            </div>
          ) : writing ? (
            <QuerySetup connectionId={connectionId} onClose={() => setWriting(null)} values={current.values ?? {}}
              onKept={() => {
                target.current = writing.section; adopt.current = true; adoptNote.current = "a query of your own placed by hand";
                setWriting(null); reload();
              }} />
          ) : box ? (
            // a box set down on the canvas, waiting for what it is: chosen here, and the piece made is drawn in the box
            <BoxSetup box={box} spec={current} available={data.cards.filter(card => !card.not_offered)}
              onUseCard={(id, title) => edit(s => placeCard(s, id, box.section), "Added pinned card", `Added “${title}”.`)}
              connectionId={connectionId} schema={schema} busy={busy}
              onCancel={() => setBox(null)}
              onPlace={change}
              onChart={(cardId, title, dataset, as) => edit(s => builtOn(placeCard(s, cardId, box.section), cardId, dataset), "a chart built on a dataset by hand",
                `Placed “${title}”. ${SET_IN_PANEL[as === "figure" || as === "table" ? as : "chart"]}`)}
              onNote={text => edit(s => placeNote(s, text, box.section), "a note written by hand", "Placed. Its author and date are stamped as it is kept.")}
              onImage={(objectId, caption) => edit(s => placeImage(s, objectId, caption, box.section), "an image uploaded by hand",
                "Placed. The upload is stamped with your name and the date.")}
              onHandOff={(kind, section) => {
                shut(); target.current = section;
                if (kind === "query") { setShowHistory(false); setWriting({ section }); return; }
                if (kind === "card") setComposing(true); else if (kind === "note") setNoting(true);
                else if (kind === "image") setImaging(true); else if (kind === "question") setQuestioning(true);
                else if (kind === "ontology") setPlacing(true); else setPicking(true);
              }} />
          ) : undefined}
          above={(
            <>
              {previewing && (
                <Callout tone="blue" style={{ margin: "0 0 10px" }} data-testid="dashboard-preview-banner">
                  <span className="aug-fs-sm" style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                    <span style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                      <b style={{ fontWeight: 600 }}>Previewing as {groups.find(g => g.id === previewing)?.name ?? previewing}.</b>
                      Each module reads what you and a member of it may both see; nothing is run or changed.
                      <Button size="xs" variant="ghost" onClick={() => previewAsGroup("")}>Stop previewing</Button>
                    </span>
                    {heldBack.length ? withUniqueKeys(heldBack, w => w).map(([k, w]) => (
                      <span key={k} className="aug-fs-xs" data-testid="dashboard-preview-withheld" style={{ color: "var(--t2)" }}>Withheld — {w}.</span>
                    )) : (
                      <span className="aug-fs-xs" data-testid="dashboard-preview-nothing" style={{ color: "var(--t3)" }}>
                        No row policy or mask holds back what these pieces read from this group.
                      </span>
                    )}
                  </span>
                </Callout>
              )}
              {refusal && <Refused outcome={refusal} />}
              {retireConfirm}
              {composers}
              {asking && (
                <AskChange connectionId={connectionId} dashboardId={openId} schema={schema} held={lines}
                  onKept={() => { setPublishing(false); setAsking(false); reload(); }} />
              )}
              {data.ontology && (
                <PinStrip pin={data.ontology} spec={current} busy={busy}
                  onRepin={() => void write(() => keepDashboard(connectionId, openId, kept.spec, `re-pinned to ${data.ontology?.current}`, true),
                    k => (k.status === "unchanged" ? "Already pinned there." : `Re-pinned, as version ${k.version}.`))} />
              )}
            </>
          )}>
          {({ selected, onSelect, handle, reads }) => (previewing ? (
            // Arc AP-6 — read as the person and a member of the group, with no door that changes the dashboard
            <ComposedDashboard key={`preview:${previewing}`} spec={current} cards={cards} host={host} period={periodDoor}
              doors={{ onRefresh: editDoors.onRefresh, onReadState }} sym={data.currency_symbol || "$"} images={images} range={range}
              schema={schema} connectionId={connectionId} dashboardId={`${connectionId}:${chosen}:preview`} asGroup={previewing} onSaid={onSaid} />
          ) : (
            <ComposedDashboard spec={current} cards={cards} host={host} doors={{ ...editDoors, onSelect, onReadState }} sym={data.currency_symbol || "$"} period={periodDoor}
              images={images} range={range} schema={schema} connectionId={connectionId} dashboardId={`${connectionId}:${chosen}`}
              selected={selected} handle={handle} reads={reads} focus={fx.focus} onFocus={fx.setFocus} />
          ))}
        </DashboardBuilder>
      </div>
    );
  }

  const newDoor = (
    <span style={{ display: "inline-flex", gap: 6 }}>
      <ImportDashboard connectionId={connectionId} onRefused={setImportSaid}
        onImported={(id, title) => { setImportSaid([]); toast.success(`“${title}” read in.`); choose(id); reload(); }} />
      {/* ONE door, one word (audit 2026-12-08, R7a): "New app" and a primary "Create dashboard" sat side by side. Every
          way to start is inside it — described, from tables, SQL, a file, an object, a pack, a process, empty — and a page
          written from a description is one of them. */}
      <Button size="sm" variant="outline" data-testid="dashboard-new-open" onClick={openNew}><Icon name="plus" size={14} /> New app</Button>
    </span>
  );
  const periodPicker = data && chosen === METRICS_DASHBOARD && !periodPlaced && !cards.every(c => (c.card.render as { standing?: boolean } | undefined)?.standing === true) ? (
    <PeriodPicker value={chosenRange} onChange={setChosenRange} disabled={busy} reading={reading}
      showing={data.range.status === "standing" || reading ? null : data.range} />
  ) : null;
  // The organisation's word on this dashboard — Certified or Deprecated — set by a curator (the ontology plan, Phase 1;
  // punch list 81). Named by connection, owner and id: two people's dashboards may share an id's words.
  // The ontology release the pieces read, said once beside the period (a dashboard's own strip speaks only to warn).
  const releaseChip = data?.ontology?.current ? (
    <Chip title={data.ontology.pinned && data.ontology.pinned !== data.ontology.current
      ? `Its modules read release ${numberOf(data.ontology.current)}; it was composed against ${numberOf(data.ontology.pinned)}`
      : "The ontology release its modules read, the one it was composed against"}>
      Ontology release {numberOf(data.ontology.current)}
      {data.ontology.pinned && data.ontology.pinned !== data.ontology.current ? ` · pinned ${numberOf(data.ontology.pinned)}` : ""}
    </Chip>
  ) : null;
  const certMark = ownOpen && data ? (
    <CertificationMark compact menu openRequest={certifying} target={{ kind: "dashboard", ref: dashboardRef(connectionId, data.owner, chosen), connectionId }} />
  ) : null;
  // The title row's doors in view (the user, 2026-11-19): Edit, Publish (the primary) and ⋯ for the rest. Reading needs no
  // "View" door, and the Ask panel's own icon asks about the dashboard open.
  const viewDoors = (
    <>
      <Button size="xs" variant="ghost" data-testid="dashboard-edit" disabled={busy || reading}
        title="Build this app in place: its layout, each module's setup, and sizes one grade at a time."
        onClick={() => { setShowHistory(false); setRefusal(null); setEditing(true); }}>
        <Icon name="edit" /> Edit
      </Button>
      <Button size="xs" variant="default" disabled={busy} data-testid="dashboard-publish-view" aria-expanded={publishing}
        title={app.title || "Share this app, as it stands, with a group you belong to or a role you hold."}
        onClick={() => setPublishing(p => !p)}>
        <Icon name="send" /> {(kept?.published_to?.length ?? 0) > 0 ? "Published…" : "Publish…"}
      </Button>
      <DropdownMenu.Root>
        <DropdownMenu.Trigger>
          <Button size="icon-xs" variant="ghost" aria-label="More for this app" data-testid="dashboard-more">
            <Icon name="morev" size={14} />
          </Button>
        </DropdownMenu.Trigger>
        <DropdownMenu.Content size="1" align="end">
          <DropdownMenu.Item data-testid="dashboard-history-open" onSelect={() => {
            // a resize kept since the page was read is not in its history yet: read it again once
            if (!showHistory && burst.current.since) { burst.current.since = false; reload(); }
            setShowHistory(s => !s);
          }}>{showHistory ? "Hide history" : "History"}</DropdownMenu.Item>
          {canCertify && certMark && <DropdownMenu.Item data-testid="dashboard-certify" onSelect={() => setCertifying(n => n + 1)}>Certify or deprecate…</DropdownMenu.Item>}
          <DropdownMenu.Item data-testid="dashboard-read-again" disabled={busy || reading} onSelect={reload}>Read again</DropdownMenu.Item>
          <DropdownMenu.Item data-testid="dashboard-subscribe-open" disabled={!(kept?.published_to?.length)} onSelect={() => setSubscribing(true)}>
            {/* Said plainly (audit R9): a subscription sends what its readers read — the published version. */}
            {(kept?.published_to?.length ?? 0) > 0 ? "Subscribe…" : "Subscribe… — publish it first: a subscription sends the published version"}
          </DropdownMenu.Item>
          <DropdownMenu.Item data-testid="dashboard-export" onSelect={() => { if (data) void exportToFile(connectionId, openId); }}>Export as JSON</DropdownMenu.Item>
          <DropdownMenu.Separator />
          <DropdownMenu.Item onSelect={() => setRetiring(true)} data-testid="dashboard-retire-open-view">Retire this app…</DropdownMenu.Item>
        </DropdownMenu.Content>
      </DropdownMenu.Root>
    </>
  );

  // Arc CA — a custom app's title-row doors: Inspect, Publish, and ⋯ for History, Read again and Retire. It has no Edit: its
  // page is written whole by a model, and changed by asking for it again.
  const customDoors = (
    <>
      <Button size="xs" variant={appEditing ? "secondary" : "ghost"} data-testid="custom-app-edit-open" aria-pressed={appEditing}
        title="Change the app: click a part of it, or say what to change about the whole of it"
        onClick={() => { setAppEditing(v => !v); setInspecting(false); }}>
        <Icon name="edit" /> Edit
      </Button>
      <Button size="xs" variant={inspecting ? "secondary" : "ghost"} data-testid="custom-app-inspect-open" aria-pressed={inspecting}
        title="What the page asks the platform, its parts, its test and the prompt it was written from"
        onClick={() => { setInspecting(v => !v); setAppEditing(false); }}>
        <Icon name="viewdetail" /> Inspect
      </Button>
      <Button size="xs" variant="default" disabled={busy} data-testid="dashboard-publish-view" aria-expanded={publishing}
        title={app.title || "Share this app, as it stands, with a group you belong to or a role you hold. It must have passed its test."}
        onClick={() => setPublishing(p => !p)}>
        <Icon name="send" /> {(kept?.published_to?.length ?? 0) > 0 ? "Published…" : "Publish…"}
      </Button>
      <DropdownMenu.Root>
        <DropdownMenu.Trigger>
          <Button size="icon-xs" variant="ghost" aria-label="More for this app" data-testid="dashboard-more">
            <Icon name="morev" size={14} />
          </Button>
        </DropdownMenu.Trigger>
        <DropdownMenu.Content size="1" align="end">
          <DropdownMenu.Item data-testid="dashboard-read-again" disabled={busy} onSelect={reload}>Read again</DropdownMenu.Item>
          <DropdownMenu.Separator />
          <DropdownMenu.Item onSelect={() => setRetiring(true)} data-testid="dashboard-retire-open-view">Retire this app…</DropdownMenu.Item>
        </DropdownMenu.Content>
      </DropdownMenu.Root>
    </>
  );

  if (newAppOpen) {
    return (
      <div data-testid="briefing-dashboards" data-dashboard-ground="" style={{ flex: 1, minHeight: 0, overflow: "auto", background: "var(--bg-0)" }}>
        <NewCustomApp connectionId={connectionId} schema={schema} onClose={() => setNewAppOpen(false)}
          onBuilt={id => { setNewAppOpen(false); choose(id); reload(); }} />
      </div>
    );
  }

  if (newOpen) {
    return (
      <div data-testid="briefing-dashboards" data-dashboard-ground="" style={{ flex: 1, minHeight: 0, overflow: "auto", display: "flex", flexDirection: "column", background: "var(--bg-0)" }}>
        {!inShell && (
          <Button size="xs" variant="ghost" data-testid="dashboard-new-back" disabled={newBusy} style={{ alignSelf: "flex-start", margin: "10px 0 0 12px" }} onClick={() => setNewOpen(false)}>
            <Icon name="chevl" size={13} /> Apps
          </Button>
        )}
        <NewDashboard connectionId={connectionId} schema={schema} onClose={() => setNewOpen(false)} onBusy={setNewBusy}
          onWritePage={() => { setNewOpen(false); setNewAppOpen(true); }}
          sym={data?.currency_symbol || "$"}
          onKept={(id, edit) => { setNewOpen(false); choose(id, !!edit); reload(); }} />
      </div>
    );
  }

  return (
    <div data-testid="briefing-dashboards" data-dashboard-ground="" style={{ flex: 1, minHeight: 0, overflow: "auto", padding: "8px 16px 24px", background: "var(--bg-0)" }}>
      {/* On the home, the page's one action. Inside the app it sits in the title row; outside it, above the list. */}
      {data && subscribing && (
        <SubscribeDashboard open onClose={() => setSubscribing(false)} connectionId={connectionId} dashboardId={openId}
          title={kept?.published_title || (app.draft ? openId : heldTitle)} />
      )}
      {!chosen && (inShell ? <ChromeActions>{newDoor}</ChromeActions> : <div style={{ display: "flex", justifyContent: "flex-end", marginBottom: 12 }}>{newDoor}</div>)}
      {/* Outside the app there is no title row to carry the way back. */}
      {chosen && !inShell && (
        <Button size="xs" variant="ghost" data-testid="dashboards-back" style={{ marginBottom: 10 }} onClick={() => choose("")}>
          <Icon name="chevl" size={13} /> Apps
        </Button>
      )}

      {/* Dashboards that lived in a Data Canvas, offered here once (CT-10). */}
      {!chosen && list.from_canvases.map(c => (
        <div key={c.canvas_id} data-testid="dashboard-move-offer" className="aug-fs-sm"
          style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 10, color: "var(--t2)" }}>
          <span>“{c.title}” was kept in a Data Canvas, which is for questions and deep analysis now. Move it here, with its cards?</span>
          <Button size="xs" variant="secondary" disabled={busy} onClick={async () => {
            setBusy(true);
            try {
              const out = await moveCanvasDashboard(connectionId, c.canvas_id);
              if (out.moved) { toast.success(`Moved “${out.title}” here.`); if (out.cockpit_id) choose(out.cockpit_id); reload(); }
              else toast.error("It was not moved", { description: out.sentences.join(" ").slice(0, 200) });
            } finally { setBusy(false); }
          }}>Move it here</Button>
        </div>
      ))}

      {refusal && <Refused outcome={refusal} />}
      {problem && (
        <ErrorState kind="Failed" what="Your dashboard could not be read." means={problem}
          doors={[{ label: "Try again", onClick: reload, primary: true }]} />
      )}

      {!chosen ? (
        <>
          {importSaid.length > 0 && (
            <div style={{ marginBottom: 12 }}>
              <Refusal kind="Not read in" claim="Nothing was made from this file."
                detail={<ul data-testid="dashboard-import-refused" style={{ margin: 0, paddingLeft: 18 }}>
                  {importSaid.map((s, i) => <li key={`${i}-${s.slice(0, 24)}`}>{s}</li>)}
                </ul>} />
            </div>
          )}
          <DashboardHome connectionId={connectionId} onOpen={choose}
            items={homeItems(connectionId, list.person, live, shared, certified, METRICS_DASHBOARD, list.previews ?? {})}>
            {live.length === 0 && <div style={{ marginTop: 14 }}>{noneYet}</div>}
          </DashboardHome>
        </>
      ) : chosen === METRICS_DASHBOARD ? (
        <MetricsDashboard connectionId={connectionId} schema={schema}
          value={chosenRange} onChange={setChosenRange} />
      ) : chosen.startsWith("shared:") ? (
        <SharedDashboardView key={JSON.stringify([connectionId, chosen])} connectionId={connectionId} schema={schema}
          initialScope={sharedNow && accessOf(sharedNow)?.scope}
          owner={chosen.slice("shared:".length, chosen.lastIndexOf("/"))} dashboardId={chosen.slice(chosen.lastIndexOf("/") + 1)}
          range={null} chosenRange={chosenRange} onRange={setChosenRange}
          onStarted={id => { choose(id); reload(); }}
          onDraft={list && chosen.slice("shared:".length, chosen.lastIndexOf("/")) === list.person
            ? () => choose(chosen.slice(chosen.lastIndexOf("/") + 1)) : undefined} />
      ) : data && kept && kept.kind === "custom_app" && !kept.retired && openId === chosen ? (
        <>
          {inShell ? (
            <>
              <ChromeFacts>
                {starDoor}
                <span data-testid="dashboard-facts" title={`Version ${kept.version}`}>Custom app · updated {keptWords(kept.kept_at)}</span>
              </ChromeFacts>
              <ChromeActions>{customDoors}</ChromeActions>
            </>
          ) : (
            <div style={{ display: "flex", justifyContent: "flex-end", gap: 4, marginBottom: 6 }}>{customDoors}</div>
          )}
          {retireConfirm}
          {composers}
          <CustomAppView connectionId={connectionId} appId={chosen} kept={kept} history={data.history ?? []}
            inspecting={inspecting} onCloseInspect={() => setInspecting(false)} onChanged={reload}
            editing={appEditing} onCloseEdit={() => setAppEditing(false)} />
        </>
      ) : drawn && data ? (
        <>
          {/* The dashboard's own bar: its period, then History and Edit. Inside the app they all go to the title row, so the
              dashboard starts right under it (the user, 2026-11-19); outside it, one row. */}
          {inShell ? (
            <>
              <ChromeFacts>
                {starDoor}
                <span data-testid="dashboard-facts"
                  title={`Owner ${data.owner === "default" || data.owner === "local" ? "you" : person(data.owner)} · version ${kept.version}${readAt ? ` · last read ${utcDayWords(readAt, true)}` : ""}`}>
                  Updated {keptWords(kept.kept_at)}
                </span>
                {/* the app screens' reference (2026-12-03): when its data was read, and a door to read it again; and, once
                    published, the version its readers read — opened as they read it */}
                {readAt && (
                  <Button size="xs" variant="ghost" data-testid="dashboard-read-at" disabled={busy || reading}
                    onClick={() => { forgetAnswers(); void reload(); }}
                    title="Read every module again, now">
                    <Icon name="refresh" size={12} /> Read {keptWords(readAt)}
                  </Button>
                )}
                {app.readersSee !== null && (
                  <Button size="xs" variant="ghost" data-testid="dashboard-view-published"
                    title={`Version ${app.readersSee}, as its readers read it${app.draft ? " — what you kept since is a draft" : ""}`}
                    onClick={() => choose(`shared:${data.owner}/${chosen}`)}>
                    View published
                  </Button>
                )}
                {certMark}
              </ChromeFacts>
              <ChromeActions>{viewDoors}</ChromeActions>
              <ChromeStatus>
                <span>App {(kept.published_to?.length ?? 0) > 0 ? (app.draft ? "draft" : "published") : "draft"} · version {kept.version} · saved</span>
                {data.ontology?.current && (
                  <span>Ontology release {numberOf(data.ontology.current)}{data.ontology.pinned ? ` (pinned ${numberOf(data.ontology.pinned)})` : ""}</span>
                )}
                <span>Run as: you</span>
              </ChromeStatus>
            </>
          ) : (
            <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap", marginBottom: 4 }}>
              {periodPicker}
              {releaseChip}
              {certMark}
              <span style={{ marginLeft: "auto", display: "flex", gap: 4 }}>{viewDoors}</span>
            </div>
          )}

          {retireConfirm}

          {composers}
          {data.ontology && (
            <PinStrip pin={data.ontology} spec={kept.spec} busy={busy}
              onRepin={() => void write(() => keepDashboard(connectionId, openId, kept.spec,
                `re-pinned to ${data.ontology?.current}`, true),
              k => (k.status === "unchanged" ? "Already pinned there." : `Re-pinned, as version ${k.version}.`))} />
          )}
          {data.range.edge_note && (
            <div className="aug-fs-sm" data-testid="dashboard-edge-note" style={{ color: "var(--t2)", margin: "4px 0 8px" }}>{data.range.edge_note}</div>
          )}
          {/* While the cards are read again nothing moves (seen live 2026-11-19: a line pushed the page down under a reader's
              pointer, and a second tick in a filter landed on Select all). The note floats over the cards, the cards alone dim
              and wait, and the filters stay in reach for the next choice. */}
          <div style={{ display: "flex", gap: 16, alignItems: "flex-start", minWidth: 0 }}>
          <div ref={viewed} aria-busy={reading || undefined} data-reading={reading || undefined} style={{ position: "relative", flex: 1, minWidth: 0 }}>
            {reading && (
              <Loading what="the cards"
                style={{ position: "absolute", top: 6, left: "50%", transform: "translateX(-50%)", zIndex: 5, padding: "4px 10px",
                  background: "var(--bg-2)", border: "1px solid var(--card-edge)", borderRadius: "var(--r3)", boxShadow: "var(--shadow-lg)" }} />
            )}
            <ComposedDashboard spec={draft ?? kept.spec} cards={cards} host={host} doors={readDoors} sym={data.currency_symbol || "$"} period={periodDoor}
              images={images} range={range} schema={schema} connectionId={connectionId} dashboardId={`${connectionId}:${chosen}`}
              focus={fx.focus} onFocus={fx.setFocus} />
          </div>
          {/* History beside the cards, for as long as it is wanted (the user, 2026-11-19: "a temporary panel, not covering
              the entire page") */}
          {showHistory && historyPanel && (
            <aside data-testid="dashboard-history-panel" aria-label="History"
              style={{ flex: "none", width: 340, position: "sticky", top: 8, maxHeight: "calc(100vh - 160px)", overflowY: "auto",
                background: "var(--bg-2)", border: "1px solid var(--card-edge)", borderRadius: "var(--r3)", padding: "8px 12px" }}>
              <div style={{ display: "flex", alignItems: "center", marginBottom: 6 }}>
                <span className="aug-fs-ui" style={{ color: "var(--t1)", fontWeight: 600 }}>History</span>
                <Button size="icon-xs" variant="ghost" aria-label="Close the history" data-testid="dashboard-history-close"
                  style={{ marginLeft: "auto" }} onClick={() => setShowHistory(false)}><Icon name="close" size={13} /></Button>
              </div>
              {historyPanel}
            </aside>
          )}
          </div>
        </>
      ) : !problem ? (
        <div className="aug-fs-sm" data-testid="dashboard-loading" style={{ color: "var(--t3)" }}>Reading the app…</div>
      ) : null}
    </div>
  );
}
