"use client";

/**
 * The Atlas, by Area — the organisation's map, where the Ontology page opens (2026-11-25, the Atlas-by-Area plan's A4a;
 * `docs/AREA_MAP_PLAN_2026-11-25.md` §3.1, the mockup's first screen). Every Area in view is a bubble, its glyph and its
 * name, sized by how many of the month's answers drew on it; the model's suggested Areas dotted; what sits in no Area
 * and the Areas that hold nothing said apart. The side panel tells the month: the answers, the share that drew on
 * governed knowledge, the share placed in an Area, who answers for the Areas, what is used most — and, on its Review tab,
 * what waits in each Area. A bubble chosen turns the panel into that Area's. One colour, as every tile on the platform.
 */
import { Popover } from "@radix-ui/themes";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { MUTED, ROW } from "@/components/clarity/kit";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { IconSquare } from "@/components/ui/icon-square";
import { Segmented } from "@/components/ui/segmented";
import { AreaCircle } from "@/components/ontology/AreaCircle";
import { AreaRelationships } from "@/components/ontology/AreaRelationships";
import { PromotedFindings, WhereItLives } from "@/components/ontology/AtlasKnows";
import { Loading, ReadFailed } from "@/components/ui/states";
import {
  AreaFan, AreaRail, areaOpened, entityOpened, RailHead, readLearnedIn, ReviewList, withOpened, type AreaLike, type LearnedHere, type Opened,
} from "@/components/ontology/AreaDrill";
import { OpenPanel, subjectOf, type OpenedContext } from "@/components/ontology/OpenedPages";
import { useInShell } from "@/components/shell/PageChrome";
import { useInspector } from "@/components/shell/Inspector";
import { ResizeGrip, useKeptWidth } from "@/components/ui/resize-grip";
import { areaIcon } from "@/lib/areaIcons";
import {
  areaTone, bounds, changeWords, fanOf, packBubbles, radiusFor, R_MIN, share, waiting, waitingWords, type Atlas, type AtlasArea, type FanKey,
} from "@/lib/areaMap";
import { AREA_CHANGED_EVENT, readAtlas, readDiscoverArea, usageLine, type DiscoverArea, type DiscoverAreaPage } from "@/lib/discover";
import { countNoun, formatCount } from "@/lib/format";
import { getActiveWorkspace, WORKSPACE_EVENT } from "@/lib/workspace";

const SUGGESTED = "suggested:";
/** The left panel's width: as it was (about 360px) until dragged, never so narrow a row's name cannot read. */
const RAIL_MIN = 260, RAIL_MAX = 640, RAIL_DEFAULT = 360;
const PAD = 24;

function Figure({ value, label, sub, testId }: { value: string; label: string; sub?: string; testId?: string }) {
  return (
    <div data-testid={testId} style={{ display: "flex", flexDirection: "column", gap: 2, minWidth: 0 }}>
      <span className="aug-fs-chrome" style={{ color: "var(--t1)", fontWeight: 600 }}>{value}</span>
      <span className="aug-fs-sm" style={{ color: "var(--t1)" }}>{label}</span>
      {sub && <span className="aug-fs-xs" style={MUTED}>{sub}</span>}
    </div>
  );
}

/** The month, then where what the platform knows lives and what was promoted to the organisation — the Brain map and
 *  Org, pages of their own until 2026-11-25 (the plan's §7, decision 1). */
function Overview({ atlas, standing, workspaceId }: { atlas: Atlas; standing?: string | null; workspaceId?: string }) {
  const f = atlas.figures;
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <div style={{ display: "flex", flexDirection: "column", gap: 12, padding: 14, borderRadius: "var(--r3)", background: "var(--bg-0)" }}>
        <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
          <span data-testid="atlas-answers" style={{ display: "flex", alignItems: "baseline", gap: 8 }}>
            <span className="aug-fs-display" style={{ color: "var(--t1)", fontWeight: 700 }}>{formatCount(f.answers)}</span>
            <span className="aug-fs-sm" style={{ color: "var(--t2)" }}>{`SQL answers · last ${f.window_days} days`}</span>
          </span>
          {changeWords(f.answers, f.previous, f.window_days) && (
            <span className="aug-fs-xs" style={MUTED}>{changeWords(f.answers, f.previous, f.window_days)}</span>
          )}
        </div>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(2, minmax(0, 1fr))", gap: 12 }}>
          <Figure testId="atlas-governed" value={share(f.governed, f.answers)} label="Governed reach"
            sub={`${f.governed} used trusted knowledge. Definitions counted since ${f.given_since}`} />
          <Figure testId="atlas-coverage" value={share(f.in_an_area, f.answers)} label="Area coverage"
            sub={`${f.in_an_area} used mapped tables`} />
        </div>
      </div>
      <section style={{ display: "flex", flexDirection: "column", gap: 4 }}>
        <span className="aug-fs-xs" style={MUTED}>Ownership</span>
        <span className="aug-fs-sm" data-testid="atlas-contacts"
          style={{ color: atlas.contacts.named ? "var(--t1)" : "var(--amb4)" }}>
          {`${atlas.contacts.named} of ${atlas.contacts.of} areas have a named contact`}
        </span>
      </section>
      <section style={{ display: "flex", flexDirection: "column", gap: 8 }}>
        <span className="aug-fs-xs" style={MUTED}>Used most this month</span>
        {atlas.most_used.length === 0 ? (
          <span className="aug-fs-sm" style={MUTED}>Nothing was opened or used in an answer this month.</span>
        ) : atlas.most_used.map((i) => (
          <a key={`${i.kind}:${i.id}`} href={i.href || undefined} style={{ display: "flex", flexDirection: "column", gap: 1, color: "var(--t1)" }}>
            <span className="aug-fs-sm">{i.name}</span>
            <span className="aug-fs-xs" style={MUTED}>{[i.kind, usageLine(i.use)].filter(Boolean).join(" · ")}</span>
          </a>
        ))}
      </section>
      <WhereItLives connections={atlas.connections} standing={standing} workspaceId={workspaceId} />
      <PromotedFindings />
    </div>
  );
}

function Review({ atlas, onPick }: { atlas: Atlas; onPick: (id: string) => void }) {
  const [unplaced, setUnplaced] = useState(false);
  if (unplaced) return <ReviewList area="none" onBack={() => setUnplaced(false)} backWords="By Area" />;
  if (!atlas.review) {
    return <span className="aug-fs-sm" style={MUTED}>{atlas.said[0] ?? "What waits for review is being read."}</span>;
  }
  const rows = [...atlas.areas].filter((a) => waiting(a.review) || a.learned).sort((a, b) => waiting(b.review) - waiting(a.review));
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <span className="aug-fs-sm" data-testid="atlas-review-total" style={{ color: "var(--t2)" }}>
        {`${formatCount(atlas.review.total)} wait for review, ${formatCount(atlas.review.unplaced)} in no Area`}
        {atlas.read_at && ` · read at ${new Date(atlas.read_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`}
      </span>
      <div role="list" style={{ display: "flex", flexDirection: "column", gap: 2, margin: "0 -8px" }}>
        {atlas.review.unplaced > 0 && (
          <Button role="listitem" variant="ghost" size="sm" data-testid="atlas-review-unplaced" onClick={() => setUnplaced(true)}
            style={{ justifyContent: "flex-start", gap: 10, height: "auto", padding: "6px 8px", textAlign: "left" }}>
            <IconSquare name={areaIcon("")} size={22} />
            <span style={{ display: "flex", flexDirection: "column", gap: 1, minWidth: 0 }}>
              <span className="aug-fs-sm" style={{ color: "var(--t1)" }}>In no Area</span>
              <span className="aug-fs-xs" style={MUTED}>{`${formatCount(atlas.review.unplaced)} wait, placed in no Area`}</span>
            </span>
          </Button>
        )}
        {rows.map((a) => (
          <Button key={a.id} role="listitem" variant="ghost" size="sm" onClick={() => onPick(a.id)}
            style={{ justifyContent: "flex-start", gap: 10, height: "auto", padding: "6px 8px", textAlign: "left" }}>
            <IconSquare name={areaIcon(a.icon)} size={22} tone={areaTone(a.id)} />
            <span style={{ display: "flex", flexDirection: "column", gap: 1, minWidth: 0 }}>
              <span className="aug-fs-sm" style={{ color: "var(--t1)" }}>{a.name}</span>
              <span className="aug-fs-xs" style={MUTED}>{waitingWords(a.review, a.learned)}</span>
            </span>
          </Button>
        ))}
      </div>
    </div>
  );
}

export function AreaMap({ connectionId, ask }: {
  ask?: (question:string,connection:string)=>void;
  /** The connection the page stands on (the bar above): its stores are counted first on the Overview. */
  connectionId?: string | null;
} = {}) {
  const [atlas, setAtlas] = useState<Atlas | null>(null);
  const [failed, setFailed] = useState("");
  const [tab, setTab] = useState<"overview" | "review">("overview");
  const [picked, setPicked] = useState<string | null>(null);
  const [zoom, setZoom] = useState(1);
  const [size, setSize] = useState({ w: 900, h: 640 });
  const frame = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState<number | null>(null);
  const [pane, setPane] = useState<"map" | "details" | "open">("map");
  const canvas = useRef<HTMLDivElement>(null);
  // an Area opened (A4b): its page, the kind whose list is open, what was learned in it, the things open on the right
  const [page, setPage] = useState<DiscoverAreaPage | null>(null);
  const [pageFailed, setPageFailed] = useState("");
  const [kind, setKind] = useState<FanKey | null>(null);
  const [learned, setLearned] = useState<{ items: LearnedHere[]; unread: string[] } | null | "failed">(null);
  const [open, setOpen] = useState<Opened[]>([]);
  const [active, setActive] = useState<string | null>(null);
  const [children, setChildren] = useState<Map<string, DiscoverArea>>(new Map());
  // an opened Area's canvas: what it holds, fanned out by kind — or its Relationships, the Business Atlas inside it (A6)
  const [view, setView] = useState<"holds" | "relationships">("holds");
  const workspaceId = getActiveWorkspace() || undefined;
  const inShell = useInShell();
  const inspector = useInspector();
  const [railWidth, keepRailWidth] = useKeptWidth("pramanyx_areas_rail_width", RAIL_DEFAULT, RAIL_MIN, RAIL_MAX);
  const closeAll = inspector.closeAll;

  const load = useCallback((fresh = false) => {
    readAtlas<Atlas>(getActiveWorkspace() || undefined, fresh).then((a) => { setAtlas(a); setFailed(""); })
      .catch((e) => setFailed(e instanceof Error ? e.message : String(e)));
  }, []);
  useEffect(() => { load(); }, [load]);
  // the workspace chosen (or changed) after the map was read: read it again for that workspace, and close what was open,
  // which belonged to the other one
  useEffect(() => {
    const again = () => { setPicked(null); setOpen([]); setActive(null); setPage(null); closeAll(); load(); };
    window.addEventListener(WORKSPACE_EVENT, again);
    return () => window.removeEventListener(WORKSPACE_EVENT, again);
  }, [load, closeAll]);
  const readPage = useCallback((id: string, fresh = false) => {
    setPage(null); setPageFailed("");
    readDiscoverArea(id, "", getActiveWorkspace() || undefined, fresh, true)
      .then((p) => {
        if (!p) { setPageFailed("No connection in view holds this Area."); return; }
        setPage(p);
        setChildren((m) => new Map([...m, ...p.children.map((c) => [c.id, c] as const)]));
      })
      .catch((e) => setPageFailed(e instanceof Error ? e.message : String(e)));
  }, []);
  /** Open an Area — or, with null, go back to all of them: its kind list closed, what was learned in it read afresh. */
  const pick = useCallback((id: string | null) => {
    setPicked(id); setKind(null); setLearned(null); setZoom(1);
    if (id) readPage(id);
  }, [readPage]);
  // an Area changed on its own page (its words, its owners, what it holds — Discover, where an Area is edited): the map
  // and the Area open here read it again, so coming back shows what was saved without a refresh
  useEffect(() => {
    const again = () => { load(true); if (picked) readPage(picked, true); };
    window.addEventListener(AREA_CHANGED_EVENT, again);
    return () => window.removeEventListener(AREA_CHANGED_EVENT, again);
  }, [load, readPage, picked]);
  useEffect(() => {
    const root = frame.current;
    if (!root || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    observer.observe(root);
    return () => observer.disconnect();
  }, [atlas, failed]);

  useEffect(() => {
    const el = canvas.current;
    if (!el || typeof ResizeObserver === "undefined") return undefined;
    const ro = new ResizeObserver(([e]) => setSize({ w: e.contentRect.width, h: e.contentRect.height }));
    ro.observe(el);
    return () => ro.disconnect();
  }, [atlas, failed]);

  const placed = useMemo(() => {
    const labels = new Map<string, string>();
    for (const { label } of atlas?.suggested ?? []) labels.set(label.trim().toLowerCase(), label.trim());
    return packBubbles([
      ...(atlas?.areas ?? []).map((a) => ({ id: a.id, r: radiusFor(a.answers) })),
      ...Array.from(labels.values(), (name) => ({ id: SUGGESTED + name, r: R_MIN })),
    ]);
  }, [atlas]);

  if (failed) return <ReadFailed what="the Areas" error={failed} onRetry={load} />;
  if (!atlas) return <Loading what="the Areas of the business" />;

  const box = bounds(placed);
  const fit = Math.min((size.w - PAD) / box.width, (size.h - 2 * PAD - 40) / box.height, 1.3);
  const scale = Math.max(0, fit) * zoom;
  const at = (p: { x: number; y: number }) => ({
    left: size.w / 2 + (p.x - (box.minX + box.width / 2)) * scale,
    top: (size.h - 40) / 2 + 20 + (p.y - (box.minY + box.height / 2)) * scale,
  });
  const byId = new Map(atlas.areas.map((a) => [a.id, a]));
  const child = picked ? children.get(picked) : undefined;
  const chosen: AtlasArea | null = !picked ? null : byId.get(picked)
    ?? (child ? { ...child, answers: 0, review: null, learned: null } : null);
  const other = atlas.everything_else;
  const fan = chosen && page ? fanOf(page, chosen.learned) : [];
  const conns = chosen ? atlas.connections.filter((c) => chosen.connections.includes(c.id)) : [];
  const compact = width !== null && width < (open.length ? 1040 : RAIL_MIN + 480);
  const visible = pane === "open" && !open.length ? "details" : pane;
  const chooseKind = (k: FanKey | null) => {
    setKind(k);
    if (k) setPane("details");
    if (k === "learned" && chosen && learned === null) {
      readLearnedIn(chosen.id, conns).then(setLearned).catch(() => setLearned("failed"));
    }
  };
  // Inside the app a thing opens as a tab of the shell's one side panel, a page of its own (the user, 2026-11-25: "several
  // artefacts … open up in the right panel in the form of tabs"); outside it the Areas keep a panel of their own.
  const openOne = (o: Opened) => {
    if (inShell) { inspector.inspect(subjectOf(o, openedCtx)); return; }
    setPane("open");
    setOpen((xs) => withOpened(xs, o)); setActive(o.key);
  };
  const closeOne = (key: string) => {
    setOpen((xs) => xs.filter((x) => x.key !== key));
    if (active === key) setActive(null);
  };
  // every Area this page knows — on the map, opened as a sub-Area, or holding nothing — for an opened Area's parent and
  // its siblings: the canvas opens to one side of the parent (the user, 2026-11-25)
  const known = new Map<string, AreaLike>([...atlas.quiet.map((q) => [q.id, { id: q.id, name: q.name, question: q.question }] as const),
    ...[...children.values()].map((c) => [c.id, c] as const), ...atlas.areas.map((a) => [a.id, a] as const)]);
  // what a page opened on the right reads of this one: the Areas by id (for their chips), the connections by id
  const openedCtx: OpenedContext = { areas: [...known.values()], connections: atlas.connections };
  const parentOf = chosen?.parent ? known.get(chosen.parent) ?? null : null;
  // the Areas it sits inside, the outermost first — its place in the breadcrumb
  const ancestors: AreaLike[] = [];
  for (let up = parentOf; up && !ancestors.some((a) => a.id === up?.id); up = up.parent ? known.get(up.parent) ?? null : null) ancestors.unshift(up);
  const stackedFan = size.w < (parentOf ? 620 : 510);
  const siblings = parentOf ? [...known.values()].filter((a) => a.parent === parentOf.id) : [];
  /** A circle clicked: that Area opened, and its tab on the right with what it is (the user: "panels on the right side
   *  with the artefact/circle clicked upon"). */
  const focused = open.find(o=>o.key===active);
  const scope = focused?.what==="learned" ? focused.connId : focused?.what==="entity" ? focused.connection.id :
    focused?.what==="item" ? focused.item.connection_id : chosen?.connections.length===1 ? chosen.connections[0] :
    connectionId && chosen?.connections.includes(connectionId) ? connectionId : null;
  const branch = (parent:string, path:string[]): React.ReactNode => [...known.values()]
    .filter(a=>(a.parent && known.has(a.parent) ? a.parent : "")===parent && !path.includes(a.id))
    .sort((a,b)=>a.name.localeCompare(b.name)).map(a=>
      <div key={a.id} style={{paddingLeft:path.length?12:0}}>
        <Button size="sm" variant="ghost" onClick={()=>openArea(a)}>{a.name}</Button>
        {branch(a.id,[...path,a.id])}
      </div>);
  const openArea = (a: AreaLike) => { pick(a.id); openOne(areaOpened(known.get(a.id) ?? a)); };

  return (
    <div ref={frame} data-testid="area-map" style={{ flex: 1, minHeight: 0, display: "flex", minWidth: 0,
      flexDirection: compact ? "column" : "row", overflow: "hidden" }}>
      {compact && (
        <div style={{ ...ROW, padding: 8, flexWrap: "wrap" }}>
          <Segmented<"map" | "details" | "open"> label="Ontology panels" value={visible} onChange={setPane}
            options={[{ value: "map", label: "Map" }, { value: "details", label: "Details" },
              ...(open.length ? [{ value: "open" as const, label: "Inspector" }] : [])]} />
          {chosen && <Button size="sm" variant="ghost" onClick={() => { pick(null); setPane("map"); }}>All areas</Button>}
        </div>
      )}
      {/* the left panel, as wide as the reader drags it (the user, 2026-11-26: "Keep the left panel also adjustable") */}
      <div style={{ position: "relative", flex: compact ? 1 : "0 0 auto", minHeight: 0,
        width: compact ? "100%" : railWidth, maxWidth: compact ? "100%" : `max(${RAIL_MIN}px, 100% - 580px)`,
        maxHeight: "100%", display: !compact || visible === "details" ? "flex" : "none" }}>
      <aside aria-label="The Areas at a glance" style={{ flex: 1, minWidth: 0, maxHeight: "100%", background: "var(--bg-2)",
        padding: "14px 16px 20px", display: "flex", flexDirection: "column", gap: 16, overflowY: "auto", boxSizing: "border-box" }}>
        {ask && scope && (focused||chosen) && <Button variant="outline" size="sm"
          onClick={()=>ask("Explain "+(focused?.title||chosen?.name)+" and show the evidence.",scope)}>Ask Coworker</Button>}
        {chosen ? (
          <AreaRail area={chosen} ancestors={ancestors} page={page} pageFailed={pageFailed} onRetry={() => readPage(chosen.id, true)}
            connections={atlas.connections} fan={fan} kind={kind} onKind={chooseKind} learned={learned} onOpen={openOne}
            onPickArea={openArea} onBack={() => pick(null)} workspaceId={workspaceId} />
        ) : (
          <RailHead crumbs={[{ label: "Ontology" }]} workspaceId={workspaceId} onOpen={openOne}
            areaNames={Object.fromEntries([...atlas.areas, ...atlas.quiet].map((x) => [x.id, x.name]))}>
            <details><summary style={{cursor:"pointer"}}>Browse area hierarchy</summary>{branch("",[])}</details>
            <div role="tablist" aria-label="The side panel" style={{ ...ROW, gap: 18 }}>
              {(["overview", "review"] as const).map((t) => (
                <Button key={t} role="tab" aria-selected={tab === t} variant="ghost" size="xs" onClick={() => setTab(t)}
                  style={tab === t ? { color: "var(--t1)", boxShadow: "inset 0 -2px 0 var(--accent)", borderRadius: 0 } : { color: "var(--t2)" }}>
                  {t === "overview" ? "Overview" : `Review${atlas.review ? ` ${formatCount(atlas.review.total)}` : ""}`}
                </Button>
              ))}
            </div>
            {tab === "overview" ? <Overview atlas={atlas} standing={connectionId} workspaceId={workspaceId} /> : <Review atlas={atlas} onPick={(id) => { pick(id); setKind("review"); }} />}
          </RailHead>
        )}
      </aside>
      {!compact && <ResizeGrip edge="right" width={railWidth} min={RAIL_MIN} max={RAIL_MAX} onWidth={keepRailWidth} label="Resize the left panel" />}
      </div>
      <section ref={canvas} aria-label="The Areas of the business" style={{
        display: !compact || visible === "map" ? "block" : "none", flex: compact ? 1 : "1 0 480px", minWidth: 0, minHeight: 0, maxHeight: "100%", position: "relative",
        overflow: "hidden", backgroundColor: "var(--bg-0)", backgroundImage: "radial-gradient(var(--bg-hover) 1px, transparent 1px)",
        backgroundSize: "18px 18px" }}>
        {chosen && (
          <div style={{ position: "absolute", left: 14, top: 12, zIndex: 3 }}>
            <Segmented<"holds" | "relationships"> label="What the Area shows" value={view} onChange={setView}
              options={[{ value: "holds", label: "What it holds" }, { value: "relationships", label: "Relationships" }]} />
          </div>
        )}
        {chosen && view === "holds" && stackedFan && (
          <div data-testid="atlas-area-fan" style={{ position: "absolute", inset: "54px 0 0", overflowY: "auto" }}>
            <div style={{ margin: "auto", maxWidth: 320, padding: 16, display: "grid", gap: 10 }}>
              {parentOf && <Button variant="ghost" onClick={() => openArea(parentOf)}>{parentOf.name}</Button>}
              <div style={{ position: "relative", height: 152, width: 152, margin: "auto" }}>
                <AreaCircle area={chosen} disc={{ x: 76, y: 76, r: 72 }} chosen testId="atlas-fan-centre"
                  onClick={() => openArea(chosen)} />
              </div>
              {fan.map((item) => (
                <Button key={item.key} variant="secondary" data-testid={`atlas-fan-${item.key}`}
                  aria-pressed={kind === item.key} onClick={() => chooseKind(item.key)}>
                  <Icon name={item.icon} size={16} />{item.words}
                </Button>
              ))}
              {page?.children?.map((a) => (
                <Button key={a.id} variant="outline" onClick={() => openArea(a)}>{a.name}</Button>
              ))}
              {siblings.length > 1 && <details>
                <summary>Related areas</summary>
                {siblings.filter(a => a.id !== chosen.id).map((a) => (
                  <Button key={a.id} variant="ghost" onClick={() => openArea(a)}>{a.name}</Button>
                ))}
              </details>}
            </div>
          </div>
        )}
        {chosen && view === "holds" && !stackedFan && (
          <AreaFan area={chosen} parent={parentOf} siblings={siblings} fan={fan} subAreas={page?.children ?? []} size={size} zoom={zoom}
            kind={kind} onKind={chooseKind} onPickArea={openArea} />
        )}
        {chosen && view === "relationships" && (
          <div data-testid="atlas-area-relationships" style={{ position: "absolute", inset: 0, paddingTop: 52, overflowY: "auto",
            boxSizing: "border-box" }}>
            <AreaRelationships key={chosen.id} area={chosen.id} connections={conns} onOpenEntity={(row, c) => openOne(entityOpened(row, c))} />
          </div>
        )}
        {!chosen && other.total > 0 && (
          <span className="aug-fs-xs" data-testid="atlas-everything-else" style={{ position: "absolute", left: 14, top: 12, zIndex: 2,
            padding: "4px 10px", borderRadius: 12, background: "var(--bg-2)", color: "var(--t2)" }}>
            {`Outside areas · ${countNoun(other.total, "item")}${other.answers ? ` · ${countNoun(other.answers, "answer")}` : ""}`}
          </span>
        )}
        {!chosen && placed.map((p) => {
          const area = byId.get(p.id);
          const pos = at(p);
          return (
            <AreaCircle key={p.id} disc={{ x: pos.left, y: pos.top, r: p.r * scale }}
              area={area ?? { id: p.id, name: p.id.slice(SUGGESTED.length) }}
              testId={area ? `atlas-bubble-${area.id}` : "atlas-bubble-suggested"}
              note={area ? `${countNoun(area.answers, "answer")} this month · ${countNoun(area.total, "item")}` : undefined}
              onClick={area ? () => openArea(area) : undefined} />
          );
        })}
        {!chosen && atlas.quiet.length > 0 && (
          <Popover.Root>
            <Popover.Trigger>
              <Button size="xs" variant="link" data-testid="atlas-quiet"
                style={{ position: "absolute", left: 20, bottom: 12, color: "var(--t2)" }}>
                {countNoun(atlas.quiet.length, "empty area")}
                <Icon name="chevu" size={12} />
              </Button>
            </Popover.Trigger>
            <Popover.Content side="top" align="start" aria-label="Empty areas">
              <div className="aug-fs-sm" style={{ display: "grid", gap: 6, maxHeight: 260, overflowY: "auto" }}>
                {atlas.quiet.map((q) => <span key={q.id}>{q.name}</span>)}
              </div>
            </Popover.Content>
          </Popover.Root>
        )}
        {(!chosen || (view === "holds" && !stackedFan)) && <div role="group" aria-label="Zoom" style={{ position: "absolute", right: 12, bottom: 12, display: "flex", flexDirection: "column", gap: 4 }}>
          <Button size="icon-sm" variant="secondary" aria-label="Zoom in" onClick={() => setZoom((z) => Math.min(3, z * 1.25))}><Icon name="plus" size={14} /></Button>
          <Button size="icon-sm" variant="secondary" aria-label="Zoom out" onClick={() => setZoom((z) => Math.max(0.4, z / 1.25))}><Icon name="minus" size={14} /></Button>
          <Button size="icon-sm" variant="secondary" aria-label="Fit the map" onClick={() => setZoom(1)}><Icon name="expand" size={14} /></Button>
        </div>}
      </section>
      {open.length > 0 && (!compact || visible === "open") && (
        <OpenPanel open={open} active={active} onActive={setActive} onClose={closeOne} ctx={openedCtx} />
      )}
    </div>
  );
}
