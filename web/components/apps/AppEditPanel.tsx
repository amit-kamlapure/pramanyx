"use client";

/**
 * Edit, beside a custom app (Arc CA, 2026-12-02 — the user: "It cannot just be a prompt right?"; "each and every component
 * is editable just like a visualisation is"; "reuse the existing components … only add the new components from scratch if
 * they don't already exist"; "make sure the wiring is perfect").
 *
 * Pick a part on the page, or none for the whole app:
 *   - a part's Data — each query it reads, set up in the dashboards' own piece setup (`AppQuerySetup`);
 *   - its Visualization — the one chart editor (`AppPartChart`), drawn in the page by the platform's own chart code;
 *   - its Settings — the values the page exposes for it (`Pramanyx.setting`);
 *   - a board's parts, and a chart, a figure or a table added to it;
 *   - and, for anything those do not say, asking the model — the whole app, or the part.
 * A change by hand is shown in the page at once and held here, undoable, until it is kept: the server lays it over the
 * page, tests it as the person keeping it, and keeps it as the next version only when it passes.
 */
import { useCallback, useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { Row, Words } from "@/components/dashboards/PieceSetup";
import { AppQuerySetup } from "@/components/apps/AppQuerySetup";
import { AppPartChart, openingSetup, type AppRecords } from "@/components/apps/AppPartChart";
import { frameWords } from "@/components/apps/NewCustomApp";
import {
  AppEditsNotKept, appBuilding, buildCustomApp, followBuild, keepAppEdits, stopBuild, type CustomAppPart,
} from "@/lib/api";
import { BindingSetup } from "./BindingSetup";
import { changesBetween, type AppAddedPart, type AppEdits, type AppPartSetup, type AppQueryOp, type AppSetting } from "@/lib/apps/edits";
import { withUniqueKeys } from "@/lib/listKeys";

/** One query the page made, as the frame last heard it: its arguments as the page gives them, and as asked now. */
export interface EditQuery { name: string; op: string; own?: Record<string, unknown>; args?: unknown; status: string }

export interface EditPanelProps {
  connectionId: string; schema?: string; appId: string; version?: number | null;
  picked: { id: string; label: string } | null;
  onPick: (part: { id: string; label: string } | null) => void;
  onClose: () => void; onChanged: () => void;
  /** What the page has: its parts, its queries, the rows of the ones Edit reads, its settings. */
  parts: CustomAppPart[]; queries: Record<string, EditQuery>; records: Record<string, AppRecords>; settings: AppSetting[];
  kept: AppEdits; draft: AppEdits; onDraft: (next: AppEdits) => void; canUndo: boolean; onUndo: () => void;
}

const SECTION = { padding: "10px 0 0", borderTop: "1px solid var(--b0)" } as const;
const HEAD = { padding: "0 14px", color: "var(--t2)", fontWeight: 600 } as const;

export function AppEditPanel(props: EditPanelProps) {
  const { picked, parts, draft, kept, onDraft, settings } = props;
  const part = picked ? parts.find(p => p.id === picked.id) ?? null : null;
  const changes = changesBetween(kept, draft);
  return (
    <aside data-testid="custom-app-edit" aria-label="Edit"
      style={{ flex: "none", width: 400, overflowY: "auto", background: "var(--bg-2)", border: "1px solid var(--card-edge)",
               borderRadius: "var(--r3)", padding: "8px 0", display: "flex", flexDirection: "column", gap: 10 }}>
      <div style={{ display: "flex", alignItems: "center", padding: "0 12px" }}>
        <span className="aug-fs-ui" style={{ color: "var(--t1)", fontWeight: 600 }}>Edit</span>
        <Button size="icon-xs" variant="ghost" aria-label="Close Edit" style={{ marginLeft: "auto" }} onClick={props.onClose}><Icon name="close" size={13} /></Button>
      </div>
      <div className="aug-fs-sm" data-testid="custom-app-edit-picked" style={{ color: "var(--t2)", padding: "0 12px" }}>
        {picked ? <>Changing <span style={{ color: "var(--t1)" }}>{part?.label || picked.label || picked.id}</span>
          <span style={{ color: "var(--t3)" }}> · {!part ? "part" : part.kind === "container" ? "board" : part.added ? "added part" : part.chart || part.platform ? "chart" : "drawn by the page"}</span>{" "}
          <Button size="xs" variant="ghost" onClick={() => props.onPick(null)}>The whole app instead</Button></>
          : "Click a part of the app to change it, or say what to change about the whole app."}
      </div>
      <BindingSetup connectionId={props.connectionId} appId={props.appId} settings={settings} draft={draft} onDraft={onDraft} />
      {part && part.kind === "container" && <BoardSection {...props} board={part} />}
      {part && part.kind === "block" && <PartSection {...props} part={part} />}
      <SettingsSection settings={settings.filter(s => (s.part || "") === (picked?.id ?? ""))} draft={draft} onDraft={onDraft} />
      <AskSection connectionId={props.connectionId} appId={props.appId} picked={picked} onChanged={props.onChanged} />
      {(changes > 0 || props.canUndo) && (
        <KeepBar connectionId={props.connectionId} appId={props.appId} version={props.version} changes={changes} draft={draft}
          canUndo={props.canUndo} onUndo={props.onUndo} onDiscard={() => onDraft(kept)} onChanged={props.onChanged} />
      )}
    </aside>
  );
}

// ── a part: its data, its visualization ──────────────────────────────────────────────────────────────────────────────

function PartSection(props: EditPanelProps & { part: CustomAppPart }) {
  const { part, draft, onDraft, queries, records } = props;
  const added = draft.added.find(a => a.id === part.id) ?? null;
  const setup = draft.charts[part.id] ?? null;
  const names = added ? [added.query.name] : part.queries.filter(q => queries[q]);
  const missing = part.queries.filter(q => !queries[q]);
  const chartQuery = setup?.query ?? part.chart?.query ?? names[0] ?? "";
  const putQuery = (name: string, patch: Record<string, unknown> | null) => {
    if (added && name === added.query.name) {
      // an added part's query is its own: what is changed is its arguments themselves
      const args = patch ?? added.query.args;
      onDraft({ ...draft, added: draft.added.map(a => (a.id === added.id ? { ...a, query: { ...a.query, args } } : a)) });
      return;
    }
    const next = { ...draft.queries };
    if (patch) next[name] = patch; else delete next[name];
    onDraft({ ...draft, queries: next });
  };
  const putSetup = (next: AppPartSetup | null) => {
    if (added) {
      if (next) onDraft({ ...draft, added: draft.added.map(a => (a.id === added.id ? { ...a, shown: next.shown, viz: next.viz } : a)) });
      return;
    }
    const charts = { ...draft.charts };
    if (next) charts[part.id] = next; else delete charts[part.id];
    onDraft({ ...draft, charts });
  };
  const rec = chartQuery ? records[chartQuery] ?? null : null;
  const shownSetup: AppPartSetup | null = added ? { query: added.query.name, shown: added.shown, viz: added.viz }
    : setup ?? (part.chart && rec ? { query: chartQuery, ...openingSetup(rec, { select: part.chart.select, mark: part.chart.mark }) } : null);
  return (
    <>
      {added && (
        <div style={SECTION}>
          <Row label="Label">
            {/* the dashboards' own words field: kept when the person leaves it, so the page is not opened again per letter */}
            <Words label="The part's label" value={added.label} max={80}
              onSave={v => onDraft({ ...draft, added: draft.added.map(a => (a.id === added.id ? { ...a, label: v } : a)) })} />
          </Row>
          <div style={{ padding: "0 14px" }}>
            <Button size="xs" variant="ghost" data-testid="app-part-take-off"
              onClick={() => { onDraft({ ...draft, added: draft.added.filter(a => a.id !== added.id) }); props.onPick(null); }}>
              Take this part off
            </Button>
          </div>
        </div>
      )}
      <div style={SECTION} data-testid="app-part-data">
        <div className="aug-fs-sm" style={HEAD}>Data</div>
        {names.length === 0 && (
          <div className="aug-fs-sm" style={{ padding: "6px 14px", color: "var(--t3)" }}>
            {missing.length ? `It reads ${missing.join(", ")}, which the page has not asked yet.` : "This part reads no query of the platform's: it is words or controls the page draws."}
          </div>
        )}
        {names.map(name => {
          const q = added && name === added.query.name ? { op: added.query.op, own: added.query.args } : queries[name];
          if (!q?.own) return <div key={name} className="aug-fs-sm" style={{ padding: "6px 14px", color: "var(--t3)" }}>Reading {name}…</div>;
          // a query is the page's, not the part's: another part reading it changes with it, and says so here
          const shared = props.parts.filter(p => p.id !== part.id && p.queries.includes(name)).map(p => p.label || p.id);
          return (
            <div key={name}>
            {shared.length > 0 && (
              <div className="aug-fs-xs" data-testid="app-query-shared" style={{ padding: "6px 14px 0", color: "var(--amb4)" }}>
                Also read by {shared.join(", ")}: a change to its data changes {shared.length === 1 ? "it" : "them"} too.
              </div>
            )}
            <AppQuerySetup connectionId={props.connectionId} schema={props.schema} name={name} op={q.op as AppQueryOp}
              own={added && name === added.query.name ? {} : q.own} patch={added && name === added.query.name ? added.query.args : draft.queries[name] ?? null}
              resettable={!(added && name === added.query.name)} onPatch={p => putQuery(name, p)} />
            </div>
          );
        })}
      </div>
      {names.length > 0 && (
        <div style={SECTION} data-testid="app-part-visualization">
          <div className="aug-fs-sm" style={{ ...HEAD, display: "flex", alignItems: "baseline" }}>
            Visualization
            {setup && !added && (
              <Button size="xs" variant="ghost" style={{ marginLeft: "auto" }} data-testid="app-part-page-drawing" onClick={() => putSetup(null)}>
                Back to the page&apos;s own drawing
              </Button>
            )}
          </div>
          {shownSetup ? (
            <AppPartChart title={props.picked?.label ?? part.id} query={shownSetup.query} records={records[shownSetup.query] ?? null}
              setup={shownSetup} onSetup={putSetup} />
          ) : (
            <DrawItAs records={rec} query={chartQuery} onSetup={putSetup} />
          )}
          {!setup && part.chart && (
            <div className="aug-fs-xs" style={{ padding: "4px 14px", color: "var(--t3)" }}>
              Drawn by the page until you change something here; then by the platform&apos;s chart, as an answer&apos;s chart is.
            </div>
          )}
        </div>
      )}
    </>
  );
}

/** A part the page draws by hand (a list, a scorecard): drawn instead as a chart, a table or a figure of its rows. */
function DrawItAs({ records, query, onSetup }: { records: AppRecords | null; query: string; onSetup: (s: AppPartSetup) => void }) {
  if (!records) return <div className="aug-fs-sm" style={{ padding: "6px 14px", color: "var(--t3)" }}>Reading {query}…</div>;
  const as = (kind: "chart" | "table" | "figure") => onSetup({ query, ...openingSetup(records, { as: kind }) });
  return (
    <div style={{ padding: "6px 14px", display: "flex", flexDirection: "column", gap: 6 }}>
      <div className="aug-fs-sm" style={{ color: "var(--t2)" }}>The page draws this part its own way. Draw it instead as</div>
      <div style={{ display: "flex", gap: 6 }}>
        <Button size="xs" variant="outline" data-testid="app-part-as-chart" onClick={() => as("chart")}><Icon name="chart" size={13} /> A chart</Button>
        <Button size="xs" variant="outline" onClick={() => as("table")}><Icon name="table" size={13} /> A table</Button>
        <Button size="xs" variant="outline" onClick={() => as("figure")}><Icon name="num" size={13} /> A figure</Button>
      </div>
    </div>
  );
}

// ── a board: its parts, and a part added to it ───────────────────────────────────────────────────────────────────────

function BoardSection(props: EditPanelProps & { board: CustomAppPart }) {
  const { board, parts, draft, onDraft, queries, records } = props;
  const inside = parts.filter(p => p.parent === board.id);
  // a new part reads what the board already reads: its first query, as asked now
  const source = inside.flatMap(p => p.queries).find(q => queries[q]?.own && records[q]);
  const add = (kind: "chart" | "table" | "figure") => {
    if (!source) return;
    const q = queries[source];
    const taken = new Set([...parts.map(p => p.id), ...draft.added.map(a => a.id)]);
    let n = 1;
    while (taken.has(`added-${n}`)) n++;
    const id = `added-${n}`;
    const opening = openingSetup(records[source], { as: kind });
    const part: AppAddedPart = {
      id, into: board.id, label: kind === "chart" ? "New chart" : kind === "table" ? "New table" : "New figure",
      query: { name: `added_${n}`, op: q.op as AppQueryOp, args: { ...(q.args as Record<string, unknown>) } }, shown: opening.shown, viz: opening.viz,
    };
    onDraft({ ...draft, added: [...draft.added, part] });
    props.onPick({ id, label: part.label });
  };
  return (
    <>
      <div style={SECTION}>
        <div className="aug-fs-sm" style={HEAD}>Parts on this board</div>
        <div style={{ padding: "4px 8px", display: "flex", flexDirection: "column" }}>
          {withUniqueKeys(inside, p => p.id).map(([k, p]) => (
            <Button key={k} size="xs" variant="plain" style={{ justifyContent: "space-between" }} data-testid="app-board-part"
              onClick={() => props.onPick({ id: p.id, label: p.label })}>
              <span style={{ color: "var(--t1)" }}>{p.label || p.id}</span>
              <span style={{ color: "var(--t3)" }}>{p.kind === "container" ? "board" : p.added ? "added" : p.chart || p.platform ? "chart" : p.queries.length ? "drawn" : "words"}</span>
            </Button>
          ))}
          {!inside.length && <span className="aug-fs-sm" style={{ color: "var(--t3)", padding: "4px 6px" }}>No marked parts inside.</span>}
        </div>
      </div>
      <div style={SECTION}>
        <div className="aug-fs-sm" style={HEAD}>Add to this board</div>
        <div style={{ padding: "6px 14px", display: "flex", gap: 6, flexWrap: "wrap" }}>
          <Button size="xs" variant="outline" data-testid="app-board-add-chart" disabled={!source} onClick={() => add("chart")}><Icon name="chart" size={13} /> Chart</Button>
          <Button size="xs" variant="outline" data-testid="app-board-add-figure" disabled={!source} onClick={() => add("figure")}><Icon name="num" size={13} /> Figure</Button>
          <Button size="xs" variant="outline" data-testid="app-board-add-table" disabled={!source} onClick={() => add("table")}><Icon name="table" size={13} /> Table</Button>
        </div>
        <div className="aug-fs-xs" style={{ padding: "0 14px", color: "var(--t3)" }}>
          {source ? "It starts from what this board reads; set its data and its chart once it is placed."
            : "Nothing on this board has answered yet, so there is nothing to start a part from."}
        </div>
      </div>
    </>
  );
}

// ── settings the page exposes ────────────────────────────────────────────────────────────────────────────────────────

function SettingsSection({ settings, draft, onDraft }: { settings: AppSetting[]; draft: AppEdits; onDraft: (e: AppEdits) => void }) {
  if (!settings.length) return null;
  const put = (s: AppSetting, v: number | string | boolean) => {
    const next = { ...draft.settings };
    if (v === s.fallback) delete next[s.name]; else next[s.name] = v;
    onDraft({ ...draft, settings: next });
  };
  return (
    <div style={SECTION} data-testid="app-settings">
      <div className="aug-fs-sm" style={HEAD}>Settings</div>
      {withUniqueKeys(settings, s => s.name).map(([k, s]) => {
        const value = s.name in draft.settings ? draft.settings[s.name] : s.fallback;
        return (
          <Row key={k} label={s.label} hint={s.unit ? `In ${s.unit}.` : undefined}>
            {s.options?.length ? (
              <SelectField aria-label={s.label} value={String(value)}
                onChange={e => put(s, typeof s.fallback === "number" ? Number(e.target.value) : e.target.value)}>
                {s.options.map(o => <option key={String(o)} value={String(o)}>{String(o)}</option>)}
              </SelectField>
            ) : typeof s.fallback === "number" ? (
              <NumberSetting setting={s} value={Number(value)} onValue={v => put(s, v)} />
            ) : (
              <Words label={s.label} value={String(value)} max={200} clearable onSave={v => put(s, v)} />
            )}
          </Row>
        );
      })}
    </div>
  );
}

function NumberSetting({ setting, value, onValue }: { setting: AppSetting; value: number; onValue: (v: number) => void }) {
  const [text, setText] = useState(String(value));
  const [seen, setSeen] = useState(value);
  if (seen !== value) { setSeen(value); setText(String(value)); }
  const keep = () => {
    const n = Number(text);
    const ok = text.trim() !== "" && Number.isFinite(n) && (setting.min == null || n >= setting.min) && (setting.max == null || n <= setting.max);
    if (ok) onValue(n); else setText(String(value));
  };
  return (
    <Input aria-label={setting.label} inputMode="decimal" value={text} onChange={e => setText(e.target.value)} onBlur={keep}
      onKeyDown={e => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); }}
      placeholder={setting.min != null && setting.max != null ? `${setting.min} to ${setting.max}` : undefined} />
  );
}

// ── keep, undo ───────────────────────────────────────────────────────────────────────────────────────────────────────

function KeepBar({ connectionId, appId, version, changes, draft, canUndo, onUndo, onDiscard, onChanged }: {
  connectionId: string; appId: string; version?: number | null; changes: number; draft: AppEdits;
  canUndo: boolean; onUndo: () => void; onDiscard: () => void; onChanged: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<{ words: string; findings: string[] } | null>(null);
  const keep = async () => {
    setBusy(true); setSaid(null);
    try {
      const out = await keepAppEdits(connectionId, appId, draft);
      setSaid({ words: `Tested and kept as version ${out.version ?? ""}.`.replace(" .", "."), findings: [] });
      onChanged();
    } catch (e) {
      setSaid(e instanceof AppEditsNotKept ? { words: e.message, findings: e.findings } : { words: String((e as Error).message || e), findings: [] });
    } finally {
      setBusy(false);
    }
  };
  return (
    <div data-testid="custom-app-edit-keep" style={{ ...SECTION, position: "sticky", bottom: -8, background: "var(--bg-2)", padding: "10px 14px",
      display: "flex", flexDirection: "column", gap: 6 }}>
      <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
        <span className="aug-fs-sm" style={{ color: "var(--t2)" }}>
          {busy ? "Testing the page with your changes…" : changes ? `${changes} change${changes === 1 ? "" : "s"}, not kept yet` : "Nothing to keep"}
        </span>
        <span style={{ marginLeft: "auto", display: "flex", gap: 6 }}>
          <Button size="xs" variant="ghost" disabled={!canUndo || busy} onClick={onUndo} data-testid="custom-app-edit-undo">Undo</Button>
          {changes > 0 && <Button size="xs" variant="ghost" disabled={busy} onClick={onDiscard}>Discard</Button>}
          <Button size="xs" variant="default" disabled={!changes || busy} onClick={keep} data-testid="custom-app-edit-keep-button">
            {busy ? "Testing…" : `Keep as version ${(version ?? 0) + 1}`}
          </Button>
        </span>
      </div>
      {said && (
        <div className="aug-fs-sm" role="status" style={{ color: "var(--t1)" }}>
          {said.words}
          {said.findings.length > 0 && <ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>{said.findings.slice(0, 5).map(f => <li key={f}>{f}</li>)}</ul>}
        </div>
      )}
    </div>
  );
}

// ── asking the model ─────────────────────────────────────────────────────────────────────────────────────────────────

/** For what the controls do not say: the model changes the whole app, or the part — the change runs on the server until it
 *  is done or stopped, so a page that comes back picks it up where it is. */
function AskSection({ connectionId, appId, picked, onChanged }: {
  connectionId: string; appId: string; picked: { id: string; label: string } | null; onChanged: () => void;
}) {
  const [words, setWords] = useState("");
  const [lines, setLines] = useState<string[]>([]);
  const [buildId, setBuildId] = useState("");
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState("");
  const hear = useCallback((f: { type: string } & Record<string, unknown>) => {
    if (f.type === "build" && typeof f.build_id === "string") setBuildId(f.build_id);
    const w = frameWords(f as never);
    if (w) setLines(l => [...l, w].slice(-8));
  }, []);
  const finished = useCallback((out: { built?: boolean; test?: string; findings?: string[]; sentences?: string[] } | null) => {
    setBusy(false);
    if (!out) return;
    setSaid(out.test === "passed" ? "Changed, tested and kept as the next version."
      : (out.findings ?? []).length ? `Kept as a draft; its test found: ${(out.findings ?? []).slice(0, 2).join(" ")}`
        : (out.sentences ?? []).join(" ") || "Nothing was changed.");
    if (out.built) { setWords(""); onChanged(); }
  }, [onChanged]);
  useEffect(() => {
    let live = true;
    const leave = new AbortController();
    appBuilding(connectionId, appId).then(b => {
      if (!live || !b.running || !b.build_id) return;
      setBusy(true); setBuildId(b.build_id);
      (b.frames ?? []).forEach(f => hear(f as never));
      followBuild(b.build_id, (b.frames ?? []).length, f => hear(f as never), leave.signal).then(r => { if (live) finished(r); }, () => {});
    });
    return () => { live = false; leave.abort(); };
  }, [connectionId, appId, hear, finished]);
  const ask = async () => {
    setBusy(true); setLines([]); setSaid("");
    try { finished(await buildCustomApp(connectionId, words, { appId, target: picked?.id ?? "", hear: f => hear(f as never) })); }
    catch (e) { setBusy(false); setSaid(e instanceof Error ? e.message : String(e)); }
  };
  return (
    <div style={{ ...SECTION, padding: "10px 14px 0", display: "flex", flexDirection: "column", gap: 6 }}>
      <div className="aug-fs-sm" style={{ color: "var(--t2)", fontWeight: 600 }}>Or ask for anything else</div>
      <Textarea aria-label="Or ask for anything else" data-testid="custom-app-edit-words" value={words} onChange={e => setWords(e.target.value)} rows={3} disabled={busy}
        placeholder={picked ? "Show this as a weekly line against last year, and let a click filter the page"
          : "Add a country filter, put returns beside revenue, make the shortlist the first thing on the page"} />
      <div style={{ display: "flex", gap: 6 }}>
        <Button size="xs" variant="secondary" data-testid="custom-app-edit-apply" disabled={busy || words.trim().length < 4} onClick={ask}>
          <Icon name="wand" size={13} /> {busy ? "Changing…" : picked ? "Change this part with the model" : "Change the app with the model"}
        </Button>
        {busy && buildId && <Button size="xs" variant="ghost" onClick={() => void stopBuild(buildId)}>Stop</Button>}
      </div>
      {lines.length > 0 && (
        <ol className="aug-fs-sm" style={{ color: "var(--t3)", margin: 0, paddingLeft: 18 }}>{lines.map((l, i) => <li key={`${i}-${l.slice(0, 20)}`}>{l}</li>)}</ol>
      )}
      {busy && <div className="aug-fs-xs" style={{ color: "var(--t3)" }}>It keeps going if you leave this page; come back to see it here.</div>}
      {said && <div className="aug-fs-sm" style={{ color: "var(--t1)" }}>{said}</div>}
    </div>
  );
}
