"use client";

/**
 * A custom app, opened in the Apps area (Arc CA; docs/CUSTOM_APPS_ARC_2026-12-02.md).
 *
 * The page a model wrote runs in a frame with no origin of its own (`sandbox="allow-scripts"`) under the platform's content
 * policy, with the `Pramanyx` SDK placed before its own scripts — exactly as its test opened it (`pramanyx/apps/test.py`).
 * Its only way out is this host: every call it posts is answered by `POST /apps/call`, as the person reading it, through
 * the doors their own queries go through. What the page asked and how each answer went is kept here for Inspect.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { TabStrip } from "@/components/ui/tab-strip";
import { Textarea } from "@/components/ui/textarea";
import { frameWords } from "@/components/apps/NewCustomApp";
import { LiveRecords, type StageInput } from "./LiveRecords";
import { usePublishedRead } from "@/components/dashboards/PublishedVisuals";
import type { Limits } from "./PlanningTable";
import { LiveAction } from "./LiveAction";
import { AppRelease } from "./AppRelease";
import styles from "./LiveData.module.css";
import { AppEditPanel } from "@/components/apps/AppEditPanel";
import type { AppRecords } from "@/components/apps/AppPartChart";
import { changesBetween, editsOf, reopenKey, withEdits, type AppEdits, type AppSetting } from "@/lib/apps/edits";
import { withUniqueKeys } from "@/lib/listKeys";
import { buildVegaConfig, readVegaTokens } from "@/components/charts/vega/config";
import { watchTheme } from "@/components/charts/vega/themeWatch";
import { getLook, type Look } from "@/lib/look";
import { appCall, appLineage, buildCustomApp, getAppsHost, testCustomApp, type AppLineage, type AppsHost, type CustomApp, type CustomAppPart,
         type DashboardVersion } from "@/lib/api";

/** A page that draws the platform's table or figure: through the SDK, or a part its kept edits draw as one (`apps/sdk.py`). */
export const drawsWeb = (page: string) => /Pramanyx\.(?:table|figure)\s*\(|"as"\s*:\s*"(?:table|figure)"/.test(page);

/** The page with its content policy and the SDK first, as its frame runs it — the same placing as `apps/sdk.py`: the
 *  platform's table and figure before the SDK when the page draws one, or when `web` asks for them (Edit drew a part so). */
export function framedPage(page: string, host: AppsHost, web = false): string {
  const policy = host.policy.replace(/&/g, "&amp;").replace(/"/g, "&quot;");
  const withWeb = !!host.web && (web || drawsWeb(page));
  const first = `<meta http-equiv="Content-Security-Policy" content="${policy}">`
    + (withWeb ? `<script>${host.web}</script>` : "") + `<script>${host.sdk}</script>`;
  const head = /<head\b[^>]*>/i.exec(page);
  if (head) return page.slice(0, head.index + head[0].length) + first + page.slice(head.index + head[0].length);
  const html = /<html\b[^>]*>/i.exec(page);
  if (html) return page.slice(0, html.index + html[0].length) + `<head>${first}</head>` + page.slice(html.index + html[0].length);
  return `<!doctype html><html><head>${first}</head><body>${page}</body></html>`;
}

/** The tokens a page is given, by the names it writes (`pramanyx/apps/sdk.js`'s house layer). */
const HOUSE_VARS = ["--bg-0", "--bg-1", "--bg-2", "--bg-3", "--bg-4", "--t1", "--t2", "--t3", "--t4", "--card-edge", "--accent",
  "--accent-text", "--r1", "--r2", "--r3"] as const;

/** The house as the page should wear it now: the live token values, the sign pair, and the platform's Vega-Lite config. */
export function houseNow(at?: Element | null): { vars: Record<string, string>; vega: Record<string, unknown>; mode: string; colours: { other: string }; look: Look } {
  // the tokens where the frame sits, not the document's: a dashboard's ground sets its own surfaces (its ground, its
  // cards), and a page read at the root painted the shell's darker ground inside it — a box inset under the title row
  // (the user, 2026-12-02: "The header of the page is outside the boundry for the dashboard page")
  const root = getComputedStyle(at ?? document.documentElement);
  const vars: Record<string, string> = {};
  for (const name of HOUSE_VARS) {
    const v = root.getPropertyValue(name).trim();
    if (v) vars[name] = v;
  }
  const tokens = readVegaTokens();
  vars["--good"] = tokens.sign.pos;
  vars["--bad"] = tokens.sign.neg;
  const mode = document.documentElement.classList.contains("light") || document.documentElement.dataset.theme === "light" ? "light" : "dark";
  // the person's look — typeface, scaling, corners, rows — which the platform's table in the frame is drawn in
  return { vars, vega: buildVegaConfig(tokens), mode, colours: { other: tokens.deemph }, look: getLook() };
}

/** One query the page made, as it last went. */
export interface QueryLine {
  name: string;
  op: string;
  status: string;
  args?: unknown;
  rows?: number;
  ms?: number;
  sql?: string;
  error?: string;
  governed?: boolean;
  truncated?: boolean;
  /** The canvas's filters this query could not be cut by, each with why. */
  unfollowed?: string[];
  /** The arguments as the page gives them, before any kept edit. */
  own?: Record<string, unknown>;
  edited?: boolean;
}

/** What the open page has done: its queries by name, the errors it raised, its marked parts. */
export interface PageLog {
  queries: Record<string, QueryLine>;
  errors: string[];
  structure: CustomAppPart[];
  /** The rows of the queries Edit reads, as last answered. */
  records: Record<string, AppRecords>;
  /** The values the page exposes through `Pramanyx.setting`. */
  settings: AppSetting[];
}

const EMPTY_LOG: PageLog = { queries: {}, errors: [], structure: [], records: {}, settings: [] };

/** The frame and its bridge. `onLog` hears every change to what the page has done. */
type FrameProps = React.ComponentProps<typeof AppPage> & {appId?: string; readOnly?: boolean};

export function CustomAppFrame(props: FrameProps) {
  const binding = useMemo(() => (props.edits ?? editsOf(props.html)).binding, [props.edits, props.html]);
  if (!binding || props.picking) return <AppPage {...props} />;
  return <LinkedApp key={JSON.stringify([props.connectionId, props.html, binding, props.readOnly])} {...props} binding={binding} />;
}

function LinkedApp({ binding, ...props }: FrameProps & {binding: NonNullable<AppEdits["binding"]>}) {
  const mapped = !!Object.keys(binding.settings).length;
  const workbook = mapped && /<[^>]+\sdata-pramanyx-workbook=["']inputs["']/i.test(props.html);
  const [slot, setSlot] = useState<HTMLDivElement | null>(null);
  const [limits, setLimits] = useState<Limits>();
  const place = useCallback((message: Record<string,unknown>) => {
    if (!slot) return;
    const { x,y,width,height } = message;
    if (typeof x !== "number" || typeof y !== "number" || typeof width !== "number" || typeof height !== "number"
        || ![x,y,width,height].every(Number.isFinite)) return;
    // Only the input surface moves. The review and write controls stay
    // permanently outside the clipped document, under host control.
    Object.assign(slot.style, { left:x+"px", top:y+"px", width:Math.min(width,4096)+"px",
      height:Math.min(height,240)+"px", display:width > 0 && height > 0 ? "flex" : "none" });
    if (!Array.isArray(message.bounds)) return;
    const next: Limits = {};
    for (const entry of message.bounds.slice(0,32)) {
      if (!Array.isArray(entry)) continue;
      const [name,min,max,step] = entry;
      if (typeof name !== "string" || !Object.hasOwn(binding.settings,name)) continue;
      if ([min,max,step].every(Number.isFinite) && min <= max && step >= 0) next[name] = {min,max,step};
    }
    setLimits(prev => JSON.stringify(prev) === JSON.stringify(next) ? prev : next);
  }, [slot,binding.settings]);
  const stage = useRef<StageInput>(null);
  const suggest = useCallback<StageInput>((name,value,gesture) => stage.current?.(name,value,gesture), []);
  const [values, setValues] = useState<AppEdits["settings"] | null>(null);
  const [reviewing, setReviewing] = useState(false);
  const [revision, setRevision] = useState(0);
  const html = useMemo(() => {
    if (!mapped || values === null) return props.html;
    const base = editsOf(props.html);
    return withEdits(props.html, {...base, settings:{...base.settings, ...values}});
  }, [props.html, values, mapped]);
  return <div className={styles.live}>
    {binding.sheet && <LiveRecords binding={binding} preview={props.readOnly} connectionId={props.connectionId} stageRef={stage} slot={slot} limits={limits} onValues={setValues} onReview={setReviewing} />}
    {!props.readOnly && binding.action && <LiveAction key={JSON.stringify([props.appId,props.connectionId,binding.action])} appId={props.appId} connectionId={props.connectionId} id={binding.action} title={props.title} onRun={() => setRevision(r => r+1)} />}
    <div className={styles.output} inert={reviewing}>
      {mapped && values === null ? <div role="status">Waiting for linked values…</div> :
        <LinkedPage {...props} onInput={mapped && !props.readOnly ? suggest : undefined} key={revision} html={html}
          onPlace={workbook ? place : undefined} liveValues={workbook ? values : null} fill />}
      {workbook && values && <div ref={setSlot} className={styles.slot} />}
    </div>
  </div>;
}

// Workbook controls recompute on input, so their document stays mounted
// through changes. Older pages may read a setting just once at startup.
function LinkedPage(props: FrameProps) {
  const [initial] = useState(props.html);
  return <AppPage {...props} html={props.liveValues ? initial : props.html} />;
}

// Run inside the sandbox. Existing pages commonly use the setting name as
// their input id. Use change (on commit) so typing never reloads a focused field.
const INPUT_BRIDGE = `
(function () {
let touched = false;
const inputName = el => el.getAttribute("data-pramanyx-setting") || el.id || el.name;
// Generated controls may initialize themselves to a preset after the page
// has read settings. Reconcile their DOM values on load and after query data.
let liveValues;
function sync() {
  if (touched && !liveValues) return;
  const source = document.getElementById("pramanyx-edits");
  if (!source) return;
  const edits = JSON.parse(source.textContent);
  if (liveValues) edits.settings = liveValues;
  const names = edits.binding?.settings;
  if (!names) return;
  for (const el of document.querySelectorAll("input, select, textarea")) {
    const name = inputName(el);
    if (!Object.hasOwn(names, name) || !Object.hasOwn(edits.settings, name) || el.disabled || el.multiple) continue;
    const value = edits.settings[name];
    if (el.type === "checkbox" || el.type === "radio") {
      const checked = el.type === "checkbox" ? value === true : el.value === String(value);
      if (el.checked === checked) continue;
      el.checked = checked;
      if (!checked && el.type === "radio") continue;
    } else {
      if (el instanceof HTMLInputElement && !["text","number","date","range"].includes(el.type)) continue;
      if (el.value === String(value)) continue;
      el.value = String(value);
    }
    el.dispatchEvent(new Event("input", { bubbles:true }));
    el.dispatchEvent(new Event("change", { bubbles:true }));
  }
}
for (const type of ["pointerdown", "keydown", "input"]) {
  document.addEventListener(type, event => {
    if (!event.isTrusted) return;
    touched = true;
    if (type !== "input") parent.postMessage({type:"pramanyx:gesture"}, "*");
  }, true);
}
function report() {
  const space = document.querySelector('[data-pramanyx-workbook="inputs"]');
  if (!space) return;
  const {x,y,width,height} = space.getBoundingClientRect();
  const bounds = Array.from(document.querySelectorAll('input[type=range]'), el =>
    [inputName(el), Number(el.min || 0), Number(el.max || 100), el.step === "any" ? 0 : Number(el.step || 1)]);
  parent.postMessage({type:"pramanyx:workbook", x,y,width,height,bounds}, "*");
}
window.addEventListener("load", () => {
  setTimeout(sync, 0);
  const space = document.querySelector('[data-pramanyx-workbook="inputs"]');
  if (!space) return;
  const observer = new ResizeObserver(report);
  for (let el=space; el; el=el.parentElement) observer.observe(el);
  window.addEventListener("scroll",report,true);
  window.addEventListener("resize",report);
  report();
});
window.addEventListener("message", event => {
  if (event.source !== parent) return;
  if (event.data?.type === "pramanyx:result") setTimeout(() => {sync(); report();}, 0);
  if (event.data?.type === "pramanyx:values") {
    liveValues = event.data.values;
    sync();
    report();
  }
});
for (const type of ["change","input"]) document.addEventListener(type, function (event) {
  const el = event.target;
  if (type === "input" && (!liveValues || el.type !== "range")) return;
  if (!event.isTrusted || !(el instanceof HTMLInputElement || el instanceof HTMLSelectElement ||
      el instanceof HTMLTextAreaElement) || el.disabled || el.multiple || !el.validity.valid) return;
  if (el instanceof HTMLInputElement && !["text","number","checkbox","date","range","radio"].includes(el.type)) return;
  const name = inputName(el);
  if (!name || (el.type === "radio" && !el.checked)) return;
  const value = el.type === "checkbox" ? String(el.checked) : el.value;
  if (liveValues && Object.hasOwn(liveValues, name)) liveValues[name] = el.type === "checkbox" ? el.checked : value;
  parent.postMessage({type:"pramanyx:input", name, value}, "*");
}, true);
})();`;

function AppPage({ connectionId, html, title, onLog, onInput, onPlace, liveValues, picking = false, picked = "", onPicked, edits = null, watch = [],
  focus = null, fill = false }: {
  connectionId: string; html: string; title: string; onLog?: (log: PageLog) => void; onInput?: StageInput;
  onPlace?: (message: Record<string,unknown>) => void;
  liveValues?: AppEdits["settings"] | null;
  /** Edit is open: a hover outlines a part, a click picks it (never pressing it). */
  picking?: boolean; picked?: string; onPicked?: (part: { id: string; label: string }) => void;
  /** Edit's changes by hand, not yet kept: shown in the page as they are made (null: the page as kept). */
  edits?: AppEdits | null;
  /** The queries whose rows Edit reads (a picked part's). */
  watch?: string[];
  /** Placed on a canvas: the filters its reader chose there, followed into every query the page asks. */
  focus?: unknown[] | null;
  /** Fill the room it is given (a piece on a canvas) rather than standing at least a page tall. */
  fill?: boolean;
}) {
  const frame = useRef<HTMLIFrameElement>(null);
  const checked = usePublishedRead();
  const [host, setHost] = useState<AppsHost | null>(null);
  const [failed, setFailed] = useState("");
  const log = useRef<PageLog>(EMPTY_LOG);
  const gesture = useRef(0);
  const sendValues = useCallback(() => {
    if (liveValues) frame.current?.contentWindow?.postMessage({type:"pramanyx:values", values:liveValues}, "*");
  },[liveValues]);
  useEffect(sendValues, [sendValues]);

  useEffect(() => {
    let live = true;
    getAppsHost().then(h => { if (live) setHost(h); }, e => { if (live) setFailed(String(e?.message || e)); });
    return () => { live = false; };
  }, []);

  const tell = useCallback((next: PageLog) => { log.current = next; onLog?.(next); }, [onLog]);

  // Edit's changes: a setting or an added part is shown by opening the page again with them; a query or a chart is
  // changed in the open page, at once, by the SDK (`pramanyx:edit`)
  // (`opened` null: the page as kept, whose own edits are `editsOf(html)`; opening Edit reloads nothing)
  const kept = useMemo(() => editsOf(html), [html]);
  const [opened, setOpened] = useState<AppEdits | null>(null);
  const [openedFor, setOpenedFor] = useState(html);
  const want = edits ?? kept;
  if (openedFor !== html) { setOpenedFor(html); setOpened(null); }
  else if (reopenKey(want) !== reopenKey(opened ?? kept)) setOpened(edits);
  const wantRef = useRef(want);
  useEffect(() => { wantRef.current = want; }, [want]);
  useEffect(() => {
    frame.current?.contentWindow?.postMessage({ type: "pramanyx:edit", edits: want }, "*");
  }, [want]);
  const focusSaid = JSON.stringify(focus ?? []);
  const placed = focus !== null;
  useEffect(() => {
    if (!placed) return;
    const send = () => frame.current?.contentWindow?.postMessage({ type: "pramanyx:focus", focus: JSON.parse(focusSaid) }, "*");
    send();
    const onReady = (event: MessageEvent) => {
      if (frame.current && event.source === frame.current.contentWindow && (event.data as { type?: string })?.type === "pramanyx:ready") send();
    };
    window.addEventListener("message", onReady);
    return () => window.removeEventListener("message", onReady);
  }, [focusSaid, placed, html, opened]);
  const watched = watch.join("\n");
  useEffect(() => {
    const ask = () => watched.split("\n").filter(Boolean).forEach(name =>
      frame.current?.contentWindow?.postMessage({ type: "pramanyx:records?", name }, "*"));
    ask();
    const onReady = (event: MessageEvent) => {
      if (frame.current && event.source === frame.current.contentWindow && (event.data as { type?: string })?.type === "pramanyx:ready") ask();
    };
    window.addEventListener("message", onReady);
    return () => window.removeEventListener("message", onReady);
  }, [watched, html, opened]);
  const pickedRef = useRef(onPicked);
  useEffect(() => { pickedRef.current = onPicked; }, [onPicked]);

  // Edit's picking, said to the page; and what it picked, heard back
  useEffect(() => {
    const say = () => frame.current?.contentWindow?.postMessage({ type: "pramanyx:pick", on: picking, picked }, "*");
    say();
    const onMessage = (event: MessageEvent) => {
      if (!frame.current || event.source !== frame.current.contentWindow) return;
      const m = event.data as { type?: string; id?: string; label?: string } | null;
      if (m?.type === "pramanyx:ready") say();
      if (m?.type === "pramanyx:picked" && m.id) pickedRef.current?.({ id: m.id, label: m.label ?? "" });
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [picking, picked, html, opened]);

  // the house: sent when the page is ready, and again whenever the app turns light or dark
  useEffect(() => {
    const send = () => frame.current?.contentWindow?.postMessage({ type: "pramanyx:house", ...houseNow(frame.current) }, "*");
    const stop = watchTheme(send);
    const onReady = (event: MessageEvent) => {
      if (frame.current && event.source === frame.current.contentWindow && (event.data as { type?: string })?.type === "pramanyx:ready") send();
    };
    window.addEventListener("message", onReady);
    return () => { stop(); window.removeEventListener("message", onReady); };
  }, [html, opened]);

  useEffect(() => {
    let live = true;
    tell(EMPTY_LOG);
    const onMessage = async (event: MessageEvent) => {
      // only this frame's page is answered: the message must come from its window
      if (!frame.current || event.source !== frame.current.contentWindow) return;
      const m = event.data as Record<string, unknown> | null;
      if (!m || typeof m.type !== "string" || !m.type.startsWith("pramanyx:")) return;
      if (m.type === "pramanyx:gesture") { gesture.current++; return; }
      if (m.type === "pramanyx:workbook") { onPlace?.(m); return; }
      if (m.type === "pramanyx:input" && typeof m.name === "string" && typeof m.value === "string") {
        onInput?.(m.name, m.value, gesture.current);
        return;
      }
      if (m.type === "pramanyx:call") {
        // Never forward a late answer into a replacement document or a closed publication.
        const answer = await checked(async () => {
          if (live) return appCall(connectionId, String(m.op), m.args);
        }).catch(() => null);
        if (live && answer && frame.current?.contentWindow === event.source) {
          frame.current.contentWindow?.postMessage({ type: "pramanyx:result", id: m.id, ...answer }, "*");
        }
        return;
      }
      const now = log.current;
      if (m.type === "pramanyx:query") {
        const name = String(m.name);
        tell({ ...now, queries: { ...now.queries, [name]: { ...now.queries[name], ...(m as unknown as QueryLine) } } });
      } else if (m.type === "pramanyx:error") {
        tell({ ...now, errors: [...now.errors, String(m.message)].slice(-50) });
      } else if (m.type === "pramanyx:ready" || m.type === "pramanyx:structure") {
        tell({ ...now, structure: (m.structure as CustomAppPart[]) || [],
               ...(Array.isArray(m.settings) ? { settings: m.settings as AppSetting[] } : {}) });
      } else if (m.type === "pramanyx:records" && !m.missing) {
        const r = { columns: (m.columns as string[]) || [], rows: (m.rows as unknown[][]) || [] };
        tell({ ...now, records: { ...now.records, [String(m.name)]: r } });
      } else if (m.type === "pramanyx:setting") {
        const s = m.setting as AppSetting;
        tell({ ...now, settings: [...now.settings.filter(x => x.name !== s.name), s] });
      }
    };
    window.addEventListener("message", onMessage);
    return () => { live = false; window.removeEventListener("message", onMessage); };
  }, [connectionId, html, opened, tell, onInput, onPlace, checked]);

  // a part Edit drew as a table or a figure, on a page that drew none: the page is opened again with the platform's own
  const [needsWeb, setNeedsWeb] = useState(false);
  useEffect(() => {
    const onAsk = (event: MessageEvent) => {
      if (frame.current && event.source === frame.current.contentWindow && (event.data as { type?: string })?.type === "pramanyx:needs-web") {
        setNeedsWeb(true);
        // opened again with what Edit holds now, so the part it drew as a table is drawn as one at once
        setOpened(wantRef.current);
      }
    };
    window.addEventListener("message", onAsk);
    return () => window.removeEventListener("message", onAsk);
  }, []);
  const doc = useMemo(() => {
    if (!host) return "";
    const runtime = onInput ? {...host, sdk: host.sdk + "\n;" + INPUT_BRIDGE} : host;
    return framedPage(opened ? withEdits(html, opened) : html, runtime, needsWeb);
  }, [host, html, opened, needsWeb, onInput]);
  if (failed) {
    return <div className="aug-fs-sm" data-testid="custom-app-host-failed" style={{ color: "var(--t2)" }}>The app could not be opened: {failed}</div>;
  }
  if (!doc) return <div className="aug-fs-sm" style={{ color: "var(--t3)" }}>Opening the app…</div>;
  return (
    <iframe ref={frame} onLoad={sendValues} title={title} data-testid="custom-app-frame" sandbox="allow-scripts" srcDoc={doc}
      style={{ border: 0, width: "100%", height: "100%", minHeight: fill ? 0 : 480, background: "var(--bg-0)", display: "block" }} />
  );
}

type InspectTab = "overview" | "queries" | "lineage" | "structure" | "prompt";

/** The open custom app: its page, and beside it — when asked — Inspect. */
export function CustomAppView({ connectionId, appId, kept, history, inspecting, onCloseInspect, onChanged, editing = false,
  onCloseEdit }: {
  connectionId: string;
  appId: string;
  kept: DashboardVersion;
  history: DashboardVersion[];
  inspecting: boolean;
  onCloseInspect: () => void;
  onChanged: () => void;
  /** Edit is open: pick a part on the page, or none for the whole app, and say what to change. */
  editing?: boolean;
  onCloseEdit?: () => void;
}) {
  const app = (kept.app ?? null) as CustomApp | null;
  const [pageLog, setPageLog] = useState<PageLog>(EMPTY_LOG);
  const [tab, setTab] = useState<InspectTab>("overview");
  const [testing, setTesting] = useState(false);
  const [restoring, setRestoring] = useState(false);
  const [testSaid, setTestSaid] = useState("");
  // a block picked in Structure, to ask a change of
  const [picked, setPicked] = useState("");
  // a part picked on the page while Edit is open
  const [editPick, setEditPick] = useState<{ id: string; label: string } | null>(null);
  // Edit's changes by hand, held until kept, each one undoable; a newly kept page starts them again from its own
  const keptEdits = useMemo(() => editsOf(app?.html ?? ""), [app?.html]);
  const [draft, setDraft] = useState<AppEdits>(keptEdits);
  const [undo, setUndo] = useState<AppEdits[]>([]);
  const [draftFor, setDraftFor] = useState(app?.html ?? "");
  if (draftFor !== (app?.html ?? "")) { setDraftFor(app?.html ?? ""); setDraft(keptEdits); setUndo([]); }
  const changeDraft = useCallback((next: AppEdits) => { setUndo(u => [...u, draft].slice(-50)); setDraft(next); }, [draft]);
  const pickedPart = editPick ? pageLog.structure.find(p => p.id === editPick.id) : undefined;
  const watch = useMemo(() => {
    if (!pickedPart) return [];
    const added = draft.added.find(a => a.id === pickedPart.id);
    const inside = pickedPart.kind === "container" ? pageLog.structure.filter(p => p.parent === pickedPart.id).flatMap(p => p.queries) : [];
    return [...new Set([...pickedPart.queries, ...inside, ...(added ? [added.query.name] : []),
      ...(draft.charts[pickedPart.id] ? [draft.charts[pickedPart.id].query] : [])])];
  }, [pickedPart, pageLog.structure, draft]);
  if (!app?.html) {
    return <div className="aug-fs-sm" style={{ color: "var(--t2)" }}>This app has no page.</div>;
  }
  const test = app.test;
  const retest = async () => {
    setTesting(true);
    setTestSaid("");
    try { await testCustomApp(connectionId, appId); onChanged(); }
    catch (e) { setTestSaid(e instanceof Error ? e.message : String(e)); }
    finally { setTesting(false); }
  };
  const queries = Object.values(pageLog.queries);
  // Withheld is said, never implied: a page whose queries failed may draw nothing of its own, so the host says it
  const failed = queries.filter(q => q.status === "failed");
  return (
    <div data-testid="custom-app" style={{ display: "flex", gap: 16, alignItems: "stretch", minWidth: 0, height: "calc(100vh - 140px)" }}>
      <div style={{ flex: 1, minWidth: 0, display: "flex", flexDirection: "column", gap: 8 }}>
        {failed.length > 0 && (
          <div role="status" data-testid="custom-app-failed-queries" className="aug-fs-sm"
            style={{ color: "var(--t1)", background: "var(--amber-3)", borderRadius: "var(--r3)", padding: "6px 12px" }}>
            {failed.length} of the page&apos;s {queries.length} queries failed, so parts of it may be empty: {failed[0].error ?? ""}
          </div>
        )}
        <div style={{ flex: 1, minHeight: 0 }}>
          <CustomAppFrame appId={appId} connectionId={connectionId} html={app.html} title={app.title} onLog={setPageLog}
            picking={editing} picked={editPick?.id ?? ""} onPicked={setEditPick} edits={editing ? draft : null} watch={editing ? watch : []} />
        </div>
      </div>
      {editing && (
        <AppEditPanel connectionId={connectionId} appId={appId} version={kept.version ?? null} picked={editPick} onPick={setEditPick}
          onClose={() => { setEditPick(null); onCloseEdit?.(); }} onChanged={onChanged}
          parts={pageLog.structure} queries={pageLog.queries} records={pageLog.records} settings={pageLog.settings}
          kept={keptEdits} draft={draft} onDraft={changeDraft} canUndo={undo.length > 0}
          onUndo={() => { setDraft(undo[undo.length - 1] ?? keptEdits); setUndo(u => u.slice(0, -1)); }} />
      )}
      {inspecting && !editing && (
        <aside data-testid="custom-app-inspect" aria-label="Inspect"
          style={{ flex: "none", width: 380, overflowY: "auto", background: "var(--bg-2)", border: "1px solid var(--card-edge)",
                   borderRadius: "var(--r3)", padding: "8px 12px" }}>
          <div style={{ display: "flex", alignItems: "center", marginBottom: 6 }}>
            <span className="aug-fs-ui" style={{ color: "var(--t1)", fontWeight: 600 }}>Inspect</span>
            <Button size="icon-xs" variant="ghost" aria-label="Close Inspect" data-testid="custom-app-inspect-close"
              style={{ marginLeft: "auto" }} onClick={onCloseInspect}><Icon name="close" size={13} /></Button>
          </div>
          <TabStrip<InspectTab> value={tab} onChange={setTab} label="Inspect" size="1"
            tabs={[{ id: "overview", label: "Overview" }, { id: "queries", label: "Queries", badge: queries.length },
                   { id: "lineage", label: "Lineage" }, { id: "structure", label: "Structure" }, { id: "prompt", label: "Prompt" }]} />
          <div className="aug-fs-sm" style={{ color: "var(--t2)", marginTop: 10, display: "flex", flexDirection: "column", gap: 10 }}>
            {tab === "overview" && (
              <>
                <div data-testid="custom-app-test">
                  <div style={{ color: "var(--t1)", fontWeight: 600 }}>
                    {!test ? "Not tested" : test.status === "passed" ? "Last test · passed" : test.status === "failed" ? "Last test · did not pass" : "Not tested"}
                  </div>
                  {test && (
                    <div style={{ color: "var(--t3)" }}>
                      {test.ran_at ? `Ran ${test.ran_at.replace("T", " ").replace("Z", " UTC")}` : ""}
                      {test.took_ms ? ` · ${(test.took_ms / 1000).toFixed(1)} s` : ""}
                      {test.blocks != null ? ` · ${test.blocks} parts, ${test.controls ?? 0} controls used` : ""}
                    </div>
                  )}
                  {test?.findings?.length ? (
                    <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>{test.findings.map(f => <li key={f}>{f}</li>)}</ul>
                  ) : null}
                </div>
                <div>
                  <Button size="xs" variant="secondary" disabled={testing || restoring} data-testid="custom-app-retest" onClick={retest}>
                    <Icon name="run" size={13} /> {testing ? "Testing…" : "Test again"}
                  </Button>
                  {testSaid && <div style={{ marginTop: 6 }}>{testSaid}</div>}
                </div>
                <AppRelease key={JSON.stringify([connectionId, appId, kept.version])}
                  connectionId={connectionId} appId={appId} kept={kept} history={history}
                  testing={testing} unsaved={changesBetween(keptEdits, draft) > 0}
                  onBusy={setRestoring} onChanged={onChanged} />
                <div>
                  {queries.length} {queries.length === 1 ? "query" : "queries"} on the page
                  {queries.length ? `, ${queries.filter(q => q.governed).length} on a governed metric` : ""}
                  {pageLog.errors.length ? ` · ${pageLog.errors.length} error${pageLog.errors.length === 1 ? "" : "s"} raised` : ""}
                </div>
                {pageLog.errors.length > 0 && (
                  <ul data-testid="custom-app-errors" style={{ margin: 0, paddingLeft: 18 }}>{pageLog.errors.slice(-5).map((e, i) => <li key={`${i}-${e}`}>{e}</li>)}</ul>
                )}
              </>
            )}
            {tab === "queries" && (queries.length ? withUniqueKeys(queries, q => q.name).map(([key, q]) => (
              <div key={key} data-testid="custom-app-query" style={{ borderTop: "1px solid var(--card-edge)", paddingTop: 8 }}>
                <div style={{ color: "var(--t1)", fontWeight: 600 }}>
                  {q.name} <span style={{ color: "var(--t3)", fontWeight: 400 }}>· {q.op}{q.governed ? " · governed metric" : ""}</span>
                </div>
                <div>
                  {q.status === "failed" ? `Failed: ${q.error ?? ""}` : q.status === "running" ? "Running…"
                    : `${q.rows ?? 0} rows${q.ms != null ? ` in ${q.ms} ms` : ""}${q.truncated ? " (cut short)" : ""}`}
                </div>
                <details>
                  <summary style={{ cursor: "pointer", color: "var(--t3)" }}>What it asked</summary>
                  <pre style={{ whiteSpace: "pre-wrap", margin: "4px 0" }}>{JSON.stringify(q.args ?? {}, null, 2)}</pre>
                </details>
                {q.sql ? (
                  <details>
                    <summary style={{ cursor: "pointer", color: "var(--t3)" }}>The statement that ran</summary>
                    <pre style={{ whiteSpace: "pre-wrap", margin: "4px 0" }}>{q.sql}</pre>
                  </details>
                ) : null}
              </div>
            )) : <div>The page has made no query yet.</div>)}
            {tab === "lineage" && <LineageList connectionId={connectionId} queries={queries} />}
            {tab === "structure" && (
              <>
                <StructureTree parts={pageLog.structure.length ? pageLog.structure : test?.structure ?? []} picked={picked}
                  onPick={id => setPicked(p => (p === id ? "" : id))} />
                {picked && (
                  <AskChange key={picked} connectionId={connectionId} appId={appId} target={picked} onChanged={onChanged}
                    placeholder={`What should change in “${picked}”? e.g. make it a weekly line against last year, and let a click filter the page`} />
                )}
              </>
            )}
            {tab === "prompt" && (
              <>
                <AskChange connectionId={connectionId} appId={appId} target="" onChanged={onChanged}
                  placeholder="Ask for a change to the whole app, e.g. add a country filter, and show returns beside revenue" />
                <div style={{ whiteSpace: "pre-wrap", color: "var(--t1)" }} data-testid="custom-app-prompt">{app.prompt || "No prompt was kept with this app."}</div>
                {app.built_by && Object.keys(app.built_by).length > 0 && (
                  <div style={{ color: "var(--t3)" }}>
                    Written by {Object.entries(app.built_by).map(([k, v]) => `${k}: ${String(v)}`).join(" · ")}
                  </div>
                )}
                <div>
                  <div style={{ color: "var(--t1)", fontWeight: 600, marginBottom: 4 }}>Versions</div>
                  {history.map(v => (
                    <div key={v.version}>Version {v.version} · {(v.said ?? []).join(", ") || v.source} · {v.kept_at.slice(0, 16).replace("T", " ")}</div>
                  ))}
                </div>
              </>
            )}
          </div>
        </aside>
      )}
    </div>
  );
}

/** One node of a lineage chain: what it is (a small kind word) and its name. */
function Node({ kind, name, tone }: { kind: string; name: string; tone?: "metric" | "warn" }) {
  return (
    <span data-testid="lineage-node" style={{
      display: "inline-flex", flexDirection: "column", gap: 1, padding: "4px 8px", borderRadius: "var(--r2)", minWidth: 0,
      background: tone === "metric" ? "var(--accent-a3)" : tone === "warn" ? "var(--amber-3)" : "var(--bg-3)",
    }}>
      <span style={{ color: "var(--t3)", fontSize: 11, lineHeight: 1.2 }}>{kind}</span>
      <span style={{ color: "var(--t1)", lineHeight: 1.3, overflowWrap: "anywhere" }}>{name}</span>
    </span>
  );
}

const ARROW = <span aria-hidden style={{ color: "var(--t3)", padding: "0 2px" }}>→</span>;

/** A row of nodes joined by arrows, wrapping when the panel is narrow. */
function Chain({ children }: { children: React.ReactNode[] }) {
  return (
    <div style={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: 4, margin: "4px 0" }}>
      {children.flatMap((c, i) => (i ? [<span key={`a${i}`}>{ARROW}</span>, <span key={`n${i}`}>{c}</span>] : [<span key={`n${i}`}>{c}</span>]))}
    </div>
  );
}

/** Where each query's figures come from, drawn as chains: the query, the governed metric it reads (and its definition, a
 *  click away), its entity and table; every field it groups or filters by walked to the entity and column it is read from. */
function LineageList({ connectionId, queries }: { connectionId: string; queries: QueryLine[] }) {
  const [lineage, setLineage] = useState<AppLineage[] | null>(null);
  const [failed, setFailed] = useState("");
  const asked = JSON.stringify(queries.map(q => ({ name: q.name, op: q.op, args: q.args ?? {} })));
  useEffect(() => {
    let live = true;
    const calls = JSON.parse(asked) as { name: string; op: string; args: unknown }[];
    if (!calls.length) return;
    appLineage(connectionId, calls).then(l => { if (live) setLineage(l); }, e => { if (live) setFailed(String(e?.message || e)); });
    return () => { live = false; };
  }, [connectionId, asked]);
  if (!queries.length) return <div>The page has made no query yet.</div>;
  if (failed) return <div>{failed}</div>;
  if (!lineage) return <div>Reading where each figure comes from…</div>;
  if (!lineage.length) return <div>The page has made no query yet.</div>;
  return (
    <>
      {withUniqueKeys(lineage, l => l.name).map(([key, l]) => {
        const metrics = [l.metric, ...(l.metrics ?? [])].filter((m): m is NonNullable<typeof m> => !!m);
        return (
          <div key={key} data-testid="custom-app-lineage" style={{ borderTop: "1px solid var(--card-edge)", paddingTop: 8 }}>
            <Chain>{[
              <Node key="q" kind={l.op} name={l.name} />,
              ...metrics.map(m => <Node key={`m:${m.name}`} kind={m.said ? "metric · not found" : `governed metric${m.status ? ` · ${m.status}` : ""}`}
                name={m.label || m.name} tone={m.said ? "warn" : "metric"} />),
              ...(l.entity ? [<Node key="e" kind="entity" name={l.entity} />] : []),
              ...(l.table ? [<Node key="t" kind="table" name={l.table} />] : []),
            ]}</Chain>
            {metrics.filter(m => m.definition).map(m => (
              <details key={`d:${m.name}`}>
                <summary style={{ cursor: "pointer", color: "var(--t3)" }}>How {m.label || m.name} is defined</summary>
                <pre style={{ whiteSpace: "pre-wrap", margin: "2px 0" }}>{m.definition}</pre>
                {m.filters?.length ? <div style={{ color: "var(--t3)" }}>always where {m.filters.join(" and ")}</div> : null}
                {m.caveats ? <div style={{ color: "var(--t3)" }}>{m.caveats}</div> : null}
              </details>
            ))}
            {withUniqueKeys(l.paths, p => `${p.as}:${p.path}`).map(([pk, p]) => (
              <div key={pk} style={{ paddingLeft: 12 }}>
                <Chain>{[
                  <Node key="f" kind={p.as ?? "field"} name={p.path} />,
                  ...(p.said ? [<Node key="x" kind="not found" name={p.said} tone="warn" />] : [
                    ...(p.entity ? [<Node key="e" kind={(p.steps?.length ?? 0) > 1 ? `entity · via ${p.steps!.length - 1} link${p.steps!.length > 2 ? "s" : ""}` : "entity"} name={p.entity} />] : []),
                    ...(p.column ? [<Node key="c" kind={p.role ? `column · ${p.role}` : "column"} name={p.column} />] : []),
                  ]),
                ]}</Chain>
              </div>
            ))}
          </div>
        );
      })}
    </>
  );
}

/** Ask for a change — to the whole app, or to one block of it — written by the model, tested, kept as the next version. */
function AskChange({ connectionId, appId, target, onChanged, placeholder }: {
  connectionId: string; appId: string; target: string; onChanged: () => void; placeholder: string;
}) {
  const [words, setWords] = useState("");
  const [busy, setBusy] = useState(false);
  const [lines, setLines] = useState<string[]>([]);
  const [said, setSaid] = useState("");
  const ask = async () => {
    setBusy(true); setLines([]); setSaid("");
    try {
      const out = await buildCustomApp(connectionId, words, { appId, target,
        hear: f => { const w = frameWords(f); if (w) setLines(l => [...l, w]); } });
      if (out.built) { setWords(""); onChanged(); }
      setSaid(out.test === "passed" ? "Changed, tested and kept as the next version."
        : out.findings.length ? `Kept as a draft; its test found: ${out.findings.slice(0, 2).join(" ")}` : (out.sentences ?? []).join(" "));
    } catch (e) {
      setSaid(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div data-testid="custom-app-ask" style={{ display: "flex", flexDirection: "column", gap: 6, marginTop: 8 }}>
      <Textarea aria-label={target ? "Change this block" : "Change the app"} value={words} onChange={e => setWords(e.target.value)} rows={3} placeholder={placeholder} disabled={busy} />
      <div>
        <Button size="xs" variant="secondary" disabled={busy || words.trim().length < 4} onClick={ask}>
          <Icon name="wand" size={13} /> {busy ? "Changing…" : target ? "Change this block" : "Change the app"}
        </Button>
      </div>
      {lines.length > 0 && <div style={{ color: "var(--t3)" }}>{lines[lines.length - 1]}</div>}
      {said && <div>{said}</div>}
    </div>
  );
}

function StructureTree({ parts, picked, onPick }: { parts: CustomAppPart[]; picked?: string; onPick?: (id: string) => void }) {
  if (!parts.length) return <div>The page marks no parts yet.</div>;
  const children = (parent: string) => parts.filter(p => (p.parent || "") === parent);
  const row = (p: CustomAppPart, depth: number): React.ReactNode => (
    <div key={`${p.kind}:${p.id}`}>
      <div data-testid="custom-app-part" role={onPick ? "button" : undefined} tabIndex={onPick ? 0 : undefined}
        aria-pressed={onPick ? picked === p.id : undefined}
        onClick={onPick ? () => onPick(p.id) : undefined}
        onKeyDown={onPick ? (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onPick(p.id); } } : undefined}
        title={onPick ? "Pick this part to ask for a change to it" : undefined}
        style={{ paddingLeft: depth * 14, display: "flex", gap: 6, alignItems: "baseline", cursor: onPick ? "pointer" : undefined,
          borderRadius: "var(--r2)", background: picked === p.id ? "var(--accent-a3)" : undefined }}>
        <span style={{ color: "var(--t3)", textTransform: "uppercase", fontSize: 11, letterSpacing: "0.04em" }}>{p.kind}</span>
        <span style={{ color: "var(--t1)" }}>{p.id}</span>
        <span>{p.label}</span>
        {p.queries.length > 0 && <span style={{ color: "var(--t3)" }}>· {p.queries.join(", ")}</span>}
        {p.kind === "block" && !p.drawn && <span style={{ color: "var(--amber-11)" }}>· drew nothing</span>}
      </div>
      {children(p.id).map(c => row(c, depth + 1))}
    </div>
  );
  return <div>{children("").map(p => row(p, 0))}</div>;
}
