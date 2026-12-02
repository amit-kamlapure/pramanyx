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
import { withUniqueKeys } from "@/lib/listKeys";
import { buildVegaConfig, readVegaTokens } from "@/components/charts/vega/config";
import { watchTheme } from "@/components/charts/vega/themeWatch";
import { appBuilding, appCall, appLineage, buildCustomApp, followBuild, getAppsHost, stopBuild, testCustomApp, type AppLineage, type AppsHost, type CustomApp, type CustomAppPart,
         type DashboardVersion } from "@/lib/api";

/** The page with its content policy and the SDK first, as its frame runs it — the same placing as `apps/sdk.py`. */
export function framedPage(page: string, host: AppsHost): string {
  const policy = host.policy.replace(/&/g, "&amp;").replace(/"/g, "&quot;");
  const first = `<meta http-equiv="Content-Security-Policy" content="${policy}"><script>${host.sdk}</script>`;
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
export function houseNow(): { vars: Record<string, string>; vega: Record<string, unknown>; mode: string } {
  const root = getComputedStyle(document.documentElement);
  const vars: Record<string, string> = {};
  for (const name of HOUSE_VARS) {
    const v = root.getPropertyValue(name).trim();
    if (v) vars[name] = v;
  }
  const tokens = readVegaTokens();
  vars["--good"] = tokens.sign.pos;
  vars["--bad"] = tokens.sign.neg;
  const mode = document.documentElement.classList.contains("light") || document.documentElement.dataset.theme === "light" ? "light" : "dark";
  return { vars, vega: buildVegaConfig(tokens), mode };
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
}

/** What the open page has done: its queries by name, the errors it raised, its marked parts. */
export interface PageLog {
  queries: Record<string, QueryLine>;
  errors: string[];
  structure: CustomAppPart[];
}

const EMPTY_LOG: PageLog = { queries: {}, errors: [], structure: [] };

/** The frame and its bridge. `onLog` hears every change to what the page has done. */
export function CustomAppFrame({ connectionId, html, title, onLog, picking = false, picked = "", onPicked }: {
  connectionId: string; html: string; title: string; onLog?: (log: PageLog) => void;
  /** Edit is open: a hover outlines a part, a click picks it (never pressing it). */
  picking?: boolean; picked?: string; onPicked?: (part: { id: string; label: string }) => void;
}) {
  const frame = useRef<HTMLIFrameElement>(null);
  const [host, setHost] = useState<AppsHost | null>(null);
  const [failed, setFailed] = useState("");
  const log = useRef<PageLog>(EMPTY_LOG);

  useEffect(() => {
    let live = true;
    getAppsHost().then(h => { if (live) setHost(h); }, e => { if (live) setFailed(String(e?.message || e)); });
    return () => { live = false; };
  }, []);

  const tell = useCallback((next: PageLog) => { log.current = next; onLog?.(next); }, [onLog]);
  const pickedRef = useRef(onPicked);
  pickedRef.current = onPicked;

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
  }, [picking, picked, html]);

  // the house: sent when the page is ready, and again whenever the app turns light or dark
  useEffect(() => {
    const send = () => frame.current?.contentWindow?.postMessage({ type: "pramanyx:house", ...houseNow() }, "*");
    const stop = watchTheme(send);
    const onReady = (event: MessageEvent) => {
      if (frame.current && event.source === frame.current.contentWindow && (event.data as { type?: string })?.type === "pramanyx:ready") send();
    };
    window.addEventListener("message", onReady);
    return () => { stop(); window.removeEventListener("message", onReady); };
  }, [html]);

  useEffect(() => {
    tell(EMPTY_LOG);
    const onMessage = async (event: MessageEvent) => {
      // only this frame's page is answered: the message must come from its window
      if (!frame.current || event.source !== frame.current.contentWindow) return;
      const m = event.data as Record<string, unknown> | null;
      if (!m || typeof m.type !== "string" || !m.type.startsWith("pramanyx:")) return;
      if (m.type === "pramanyx:call") {
        const answer = await appCall(connectionId, String(m.op), m.args);
        frame.current?.contentWindow?.postMessage({ type: "pramanyx:result", id: m.id, ...answer }, "*");
        return;
      }
      const now = log.current;
      if (m.type === "pramanyx:query") {
        const name = String(m.name);
        tell({ ...now, queries: { ...now.queries, [name]: { ...now.queries[name], ...(m as unknown as QueryLine) } } });
      } else if (m.type === "pramanyx:error") {
        tell({ ...now, errors: [...now.errors, String(m.message)].slice(-50) });
      } else if (m.type === "pramanyx:ready" || m.type === "pramanyx:structure") {
        tell({ ...now, structure: (m.structure as CustomAppPart[]) || [] });
      }
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [connectionId, html, tell]);

  const doc = useMemo(() => (host ? framedPage(html, host) : ""), [host, html]);
  if (failed) {
    return <div className="aug-fs-sm" data-testid="custom-app-host-failed" style={{ color: "var(--t2)" }}>The app could not be opened: {failed}</div>;
  }
  if (!doc) return <div className="aug-fs-sm" style={{ color: "var(--t3)" }}>Opening the app…</div>;
  return (
    <iframe ref={frame} title={title} data-testid="custom-app-frame" sandbox="allow-scripts" srcDoc={doc}
      style={{ border: 0, width: "100%", height: "100%", minHeight: 480, background: "var(--bg-0)", display: "block" }} />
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
  const [testSaid, setTestSaid] = useState("");
  // a block picked in Structure, to ask a change of
  const [picked, setPicked] = useState("");
  // a part picked on the page while Edit is open
  const [editPick, setEditPick] = useState<{ id: string; label: string } | null>(null);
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
        <div style={{ flex: 1, minHeight: 0, borderRadius: "var(--r3)", overflow: "hidden", background: "var(--bg-1)" }}>
          <CustomAppFrame connectionId={connectionId} html={app.html} title={app.title} onLog={setPageLog}
            picking={editing} picked={editPick?.id ?? ""} onPicked={setEditPick} />
        </div>
      </div>
      {editing && (
        <EditPanel connectionId={connectionId} appId={appId} picked={editPick} onClearPick={() => setEditPick(null)}
          onClose={() => { setEditPick(null); onCloseEdit?.(); }} onChanged={onChanged} />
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
                    {!test ? "Not tested" : test.status === "passed" ? "Tested · passed" : test.status === "failed" ? "Tested · did not pass" : "Not tested"}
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
                  <Button size="xs" variant="secondary" disabled={testing} data-testid="custom-app-retest" onClick={retest}>
                    <Icon name="run" size={13} /> {testing ? "Testing…" : "Test again"}
                  </Button>
                  {testSaid && <div style={{ marginTop: 6 }}>{testSaid}</div>}
                </div>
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
    if (!calls.length) { setLineage([]); return; }
    appLineage(connectionId, calls).then(l => { if (live) setLineage(l); }, e => { if (live) setFailed(String(e?.message || e)); });
    return () => { live = false; };
  }, [connectionId, asked]);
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

/** Edit: what is picked on the page (or the whole app), what to change, and the change as the model makes it — a change runs
 *  on the server until it is done or stopped, so a page that comes back picks it up where it is. */
function EditPanel({ connectionId, appId, picked, onClearPick, onClose, onChanged }: {
  connectionId: string; appId: string; picked: { id: string; label: string } | null; onClearPick: () => void;
  onClose: () => void; onChanged: () => void;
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
  // a change already running on this app (asked before a reload, or elsewhere): pick it up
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
    <aside data-testid="custom-app-edit" aria-label="Edit"
      style={{ flex: "none", width: 380, overflowY: "auto", background: "var(--bg-2)", border: "1px solid var(--card-edge)",
               borderRadius: "var(--r3)", padding: "8px 12px", display: "flex", flexDirection: "column", gap: 10 }}>
      <div style={{ display: "flex", alignItems: "center" }}>
        <span className="aug-fs-ui" style={{ color: "var(--t1)", fontWeight: 600 }}>Edit</span>
        <Button size="icon-xs" variant="ghost" aria-label="Close Edit" style={{ marginLeft: "auto" }} onClick={onClose}><Icon name="close" size={13} /></Button>
      </div>
      <div className="aug-fs-sm" style={{ color: "var(--t2)" }}>
        {picked ? <>Changing <span style={{ color: "var(--t1)" }}>{picked.label || picked.id}</span>{" "}
          <Button size="xs" variant="ghost" onClick={onClearPick}>The whole app instead</Button></>
          : "Click a part of the app to change it, or say what to change about the whole app."}
      </div>
      <Textarea data-testid="custom-app-edit-words" value={words} onChange={e => setWords(e.target.value)} rows={5} disabled={busy}
        placeholder={picked ? "e.g. show this as a weekly line against last year, and let a click filter the page"
          : "e.g. add a country filter, put returns beside revenue, make the shortlist the first thing on the page"} />
      <div style={{ display: "flex", gap: 6 }}>
        <Button size="xs" variant="default" data-testid="custom-app-edit-apply" disabled={busy || words.trim().length < 4} onClick={ask}>
          <Icon name="wand" size={13} /> {busy ? "Changing…" : picked ? "Change this part" : "Change the app"}
        </Button>
        {busy && buildId && <Button size="xs" variant="ghost" onClick={() => void stopBuild(buildId)}>Stop</Button>}
      </div>
      {lines.length > 0 && (
        <ol className="aug-fs-sm" style={{ color: "var(--t3)", margin: 0, paddingLeft: 18 }}>{lines.map((l, i) => <li key={`${i}-${l.slice(0, 20)}`}>{l}</li>)}</ol>
      )}
      {busy && <div className="aug-fs-xs" style={{ color: "var(--t3)" }}>It keeps going if you leave this page; come back to see it here.</div>}
      {said && <div className="aug-fs-sm" style={{ color: "var(--t1)" }}>{said}</div>}
    </aside>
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
      <Textarea value={words} onChange={e => setWords(e.target.value)} rows={3} placeholder={placeholder} disabled={busy} />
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
