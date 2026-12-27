import { useMe } from "@/lib/useMe";
import { resolveFilter, parseQuestion } from "./questionMatch";
import { Protect } from "./assurance";
import { Capacity } from "./Capacity";
import { Brief } from "./brief";
import { useState, useRef, useEffect } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { AnswerComparison } from "@/components/AnswerComparison";
import { formatTimestamp, formatPreciseNumber } from "@/lib/format";
import { setMetricOwner, type MetricDimensions } from "@/lib/api";
import { SelectField } from "@/components/ui/select";
import { appliedScope, read, useRead, type Receipt, type Page, type Ask } from "./data";
import s from "./workspace.module.css";

export type Metric = {
  connection?: string;
  name: string;
  label: string;
  status: string;
  home_schema: string;
  version: number;
  unit: string;
  definition_digest: string;
  sql: string;
  description: string;
  tables: string[];
  owner?: string;
};
const registry = (id: string) => "/metrics?connection_id=" + encodeURIComponent(id);
const history = (id: string) => "/answer-comparisons?connection_id=" + encodeURIComponent(id);
const words = (m: Metric) => m.label || m.name;
const show = (v: unknown) =>
  typeof v === "string" && String(Number(v)) === v && Number.isFinite(Number(v))
    ? formatPreciseNumber(Number(v), { maximumSignificantDigits: 17 })
    : typeof v === "number"
      ? formatPreciseNumber(v, { maximumSignificantDigits: 17 })
      : String(v ?? "NULL");

export function Measures({
  initial,
  question,
  conn,
  inspect,
  ask,
}: {
  conn: string;
  initial?: string;
  question?: string;
  inspect: (ref: string) => void;
  ask?: Ask;
}) {
  const { data, error } = useRead<Metric[]>(registry(conn));
  const [query, set] = useState("");
  const [selection, select] = useState(initial || "");
  const rows =
    data?.filter(
      (m) =>
        m.status === "approved" &&
        [m.name, m.label].join(" ").toLowerCase().includes(query.trim().toLowerCase()),
    ) || [];
  const metric =
    rows.find((r) => r.definition_digest === selection) ||
    (selection === initial && !query ? undefined : rows[0]);
  return (
    <div className={s.split}>
      <aside className={s.list}>
        <h2>Approved metrics</h2>
        <Input
          placeholder="Find a metric"
          value={query}
          onChange={(e) => {
            select("");
            set(e.target.value);
          }}
        />
        {rows.map((m) => (
          <Button
            key={m.definition_digest}
            variant="ghost"
            aria-pressed={m === metric}
            onClick={() => select(m.definition_digest)}
          >
            {words(m)}
            <small>
              {m.home_schema !== "*" ? m.home_schema + " · " : ""}v{m.version}
            </small>
          </Button>
        ))}
      </aside>
      {metric ? (
        <Measure
          question={metric.definition_digest === initial ? question : undefined}
          key={metric.definition_digest}
          m={metric}
          conn={conn}
          inspect={inspect}
          ask={ask}
        />
      ) : (
        <p className={s.detail}>
          {error ||
            (data
              ? "No matching approved metric. Review a definition in the Semantic Layer."
              : "Reading metrics…")}
        </p>
      )}
    </div>
  );
}

/** A draft is accepted from this Coworker window only. No query runs on mount. */
export function DraftAnswer({ conn, shell }: { conn: string; shell: string }) {
  const [question, set] = useState("");
  const { data, error } = useRead<Metric[]>(question ? registry(conn) : "");
  const body = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const parent = window.parent;
    function receive(e: MessageEvent) {
      const q = e.data?.question;
      if (e.origin === shell && e.source === parent && e.data?.type === "pramanyx:question" &&
          e.data.connection === conn && typeof q === "string" && q.length <= 400) set(q.trim());
    }
    window.addEventListener("message", receive);
    const observer = new ResizeObserver(([entry]) => parent.postMessage({
      type: "pramanyx:height", connection: conn, height: Math.ceil(entry.target.getBoundingClientRect().height)
    }, shell));
    if (body.current) observer.observe(body.current);
    parent.postMessage({ type: "pramanyx:ready", connection: conn }, shell);
    return () => { observer.disconnect(); window.removeEventListener("message", receive); };
  }, [conn, shell]);
  const approved = data?.filter(m => m.status === "approved" && m.definition_digest) || [];
  const matches = approved.filter(m => parseQuestion(question, [m.name, m.label || ""]));
  return <main className={s.workspace}>
    <div ref={body} style={{padding: 12, overflowWrap: "anywhere"}}>
      {error || (!data ? "Checking approved definitions…" :
        matches.length === 1 ? <Measure key={question} inline question={question} conn={conn} m={matches[0]}
          inspect={receipt => window.parent.postMessage({type:"pramanyx:open-evidence", connection:conn, receipt}, shell)} />
        : matches.length ? "More than one definition matches. Choose a dataset before running."
        : <span>No exact match. {approved[0] ?
          "Try “Show " + words(approved[0]) + "”." : "No approved metrics here."}</span>)}
    </div>
  </main>;
}

function Measure({
  inline,
  question,
  m,
  conn,
  inspect,
  ask,
}: {
  inline?: boolean;
  question?: string;
  m: Metric;
  conn: string;
  inspect: (id: string) => void;
  ask?: Ask;
}) {
  const me = useMe();
  const readOnly = me?.signed_in && !me.permissions.includes("resource.write");
  type Result = {
    rows: unknown[][];
    receipt_id: string;
    semantic_plan: {
      cut?: { filters?: { path: string; op: string; value: unknown }[] };
      id: string;
      sql: string;
      definition_digest: string;
      connection_id: string;
    };
    sql: string;
    caveats: string[];
  };
  const params = new URLSearchParams({ connection_id: conn });
  if (m.home_schema && m.home_schema !== "*") params.set("schema", m.home_schema);
  const dimensions = useRead<MetricDimensions>(
    "/metrics/" + encodeURIComponent(m.name) + "/dimensions?" + params,
  );
  const [path, choose] = useState("");
  const [value, change] = useState("");
  const [op, compare] = useState("=");
  const names = [m.label || "", m.name];
  const proposed = resolveFilter(
    question || "",
    names,
    (dimensions.data?.dimensions || []).map((d) => d.path),
  );
  const requested = parseQuestion(question || "", names);
  const accepted = proposed && path === proposed.field && op === proposed.op && value === proposed.value;
  function resetResult() {
    save(undefined);
    fail("");
  }
  const [result, save] = useState<Result>();
  const [error, fail] = useState("");
  const [busy, wait] = useState(false);
  type Cut = { field: string; op: string; value: string };
  const [previous, remember] = useState<Result>();
  const [follow, typeFollow] = useState("");
  const earlier = previous?.semantic_plan.cut?.filters?.[0];
  const prior = result?.semantic_plan.cut?.filters?.[0];
  const phrase = follow.trim().replace(/^(?:and|what about|how about|where|with)\s+/i, "").replace(/\?$/, "");
  const clear = /^(?:all rows|all prices|all countries|remove (?:the )?filter|overall)$/i.test(phrase);
  const fields = (dimensions.data?.dimensions || []).map((d) => d.path);
  const resolve = (condition: string) => resolveFilter(m.name + " where " + condition, [m.name], fields);
  // A bare replacement can only inherit an explicit earlier dimension. Show the
  // whole predicate for confirmation. An unknown qualifier never runs as a total.
  const nextCut = clear && prior && (!/prices/i.test(phrase) || /price/i.test(prior.path)) &&
    (!/countries/i.test(phrase) || /country/i.test(prior.path))
    ? { field: "", op: "", value: "" }
    : resolve(phrase) || (prior && !clear && /^[\p{L}\p{N}.'-]+$/u.test(phrase)
      ? resolve([prior.path, prior.op, phrase].join(" ")) : undefined);
  const comparison = useRead<{
    left: Receipt; right: Receipt; rows: { delta: string | null; group: unknown[] }[];
    attribution?: { order?: ("data" | "filters")[]; effects: { definition: string; filters: string; data: string } };
    note: string;
  }>(previous && result ? "/answer-comparisons/difference?" +
    new URLSearchParams({left: previous.receipt_id, right: result.receipt_id}) : "");
  const diff = comparison.data;
  const verified = diff && diff.left.id === previous?.receipt_id && diff.right.id === result?.receipt_id &&
    [diff.left, diff.right].every(side => side.connection === conn && side.plan_verified &&
      side.metric === m.name && side.definition_digest === m.definition_digest) &&
    diff.rows.length === 1 && !diff.rows[0].group.length && diff.rows[0].delta != null;
  async function run(cut?: Cut) {
    if (readOnly || busy || (inline && (!requested || (requested.field && !accepted)))) return;
    const filterPath = cut ? cut.field : path;
    const condition = filterPath ? {path:filterPath, op:cut?.op ?? op, value:cut?.value ?? value.trim()} : null;
    wait(true);
    if (!inline) save(undefined);
    fail("");
    try {
      const r = await read<Result>("/metrics/query", undefined, {
        metric: m.name,
        connection_id: conn,
        schema_name: m.home_schema === "*" ? undefined : m.home_schema,
        coworker_digest: m.definition_digest,
        filters: condition ? [condition] : [],
      });
      const p = r.semantic_plan;
      if (
        !p?.id ||
        (condition ?
          (p.cut?.filters?.length !== 1 ||
            p.cut.filters[0]?.path !== condition.path ||
            p.cut.filters[0]?.op !== condition.op ||
            p.cut.filters[0]?.value !== condition.value) : !!p.cut?.filters?.length) ||
        p.connection_id !== conn ||
        !m.definition_digest ||
        p.definition_digest !== m.definition_digest ||
        p.sql !== r.sql ||
        !r.receipt_id
      )
        throw new Error(
          "Could not verify this execution against the selected version. Refresh the registry.",
        );
      if (r.rows.length !== 1 || r.rows[0].length !== 1)
        throw new Error("This metric needs a breakdown. Open the Semantic Layer.");
      if (inline) {
        remember(result);
        typeFollow("");
      }
      save(r);
    } catch (e) {
      fail(String(e));
    } finally {
      wait(false);
    }
  }
  if (readOnly) {
    const note = <p role="status" className={s.quiet}>Read only. An editor can run this metric.</p>;
    if (inline) return <div className={s.metricCheck}>{words(m)} · v{m.version}{note}</div>;
    return <article className={s.detail}>
      <small>Approved definition · v{m.version}</small>
      <h1>{words(m)}</h1>
      {note}
      {m.description && <p>{m.description}</p>}
      <h2>Registered formula</h2>
      <pre>{m.sql || m.tables?.join(", ")}</pre>
    </article>;
  }
  if (inline) return (
    <div className={s.metricCheck}>
      <span>{words(m)} · v{m.version}</span>
      {requested?.field && !proposed ? (
        <span role="status">{dimensions.error || (dimensions.data ? "This filter is unavailable. No query ran." : "Checking the filter…")}</span>
      ) : proposed && !accepted ? (
        <Button size="sm" variant="outline" onClick={() => {
          choose(proposed.field); compare(proposed.op); change(proposed.value);
        }}>Use {proposed.field} {proposed.op} {proposed.value}</Button>
      ) : <>
        {!result && accepted && <span>{path} {op} {value}</span>}
        {result && <span className={s.checkScope}>{prior ? [prior.path, prior.op, String(prior.value)].join(" ") : "All rows"}</span>}
        {result ? <>
          <strong>{show(result.rows[0][0])} {m.unit}</strong>
          <Button size="sm" variant="outline" onClick={() => inspect(result.receipt_id)}>Inspect answer</Button>
          {result.caveats?.map((c,i) => <small key={i}>{c}</small>)}
          <div className={s.tools} style={{width:"100%"}}>
            <Input aria-label="Follow up on this metric" disabled={busy} maxLength={200}
              style={{flex:"1 1 180px",minWidth:0}}
              placeholder={prior ? "Change the filter or ask for all rows" : "Filter this answer by field and value"}
              value={follow} onChange={e=>{typeFollow(e.target.value);fail("")}} />
            {nextCut && <Button size="sm" disabled={busy} onClick={()=>run(nextCut)}>
              {busy ? "Checking…" : nextCut.field ? "Run " + [nextCut.field,nextCut.op,nextCut.value].join(" ") : "Run all rows"}
            </Button>}
          </div>
          {follow.trim() && !nextCut && <small role="status">Specify one available field and value. No query ran.</small>}
          {previous && <div className={s.checkChange} aria-live="polite">
            <span>{earlier ? [earlier.path, earlier.op, String(earlier.value)].join(" ") : "All rows"}</span>
            <Button variant="outline" size="sm" onClick={()=>inspect(previous.receipt_id)}>
              Previous · {show(previous.rows[0][0])}
            </Button>
            {comparison.error || (verified && diff ? <>
              <strong>Change {show(diff.rows[0].delta)}</strong>
              {diff.attribution?.order ? <span>Ordered replay · {diff.attribution.order.map(k =>
                (k === "data" ? "Data " : "Filters ") + show(diff.attribution!.effects[k])).join(" → ")}. {diff.note}</span>
                : diff.attribution ? <span className={s.good}>Definition {show(diff.attribution.effects.definition)} · Filters {show(diff.attribution.effects.filters)} · Data {show(diff.attribution.effects.data)}</span>
                : <span className={s.warn}>Cause unverified. {diff.note}</span>}
            </> : diff ? "These answers cannot be compared safely." : "Comparing saved answers…")}
          </div>}
        </> : <Button size="sm" disabled={busy} onClick={() => run()}>{busy ? "Verifying…" : "Run verified answer"}</Button>}
      </>}
      {error && <span role="alert">{error}</span>}
    </div>
  );
  return (
    <article className={s.detail}>
      <small>
        Approved definition · v{m.version} {m.owner && " · " + m.owner}
      </small>
      <h1>{words(m)}</h1>
      {question && (
        <div className={s.box}>
          <strong>{question}</strong>
          {proposed && !accepted ? (
            <div className={s.tools}>
              <Button
                variant="secondary"
                disabled={busy}
                onClick={() => {
                  resetResult();
                  choose(proposed.field);
                  compare(proposed.op);
                  change(proposed.value);
                }}
              >
                Use {proposed.field} {proposed.op} {proposed.value}
              </Button>
              <small>Review the filter before running.</small>
            </div>
          ) : accepted ? (
            <p className={s.good}>Requested filter applied</p>
          ) : !requested || requested.field ? (
            <p className={s.warn}>
              Choose the filter below. Extra words in a question do not change the calculation.
            </p>
          ) : null}
          {ask && (
            <Button variant="outline" onClick={() => ask(question, conn)}>
              Draft original question in chat
            </Button>
          )}
        </div>
      )}
      {m.description && <p>{m.description}</p>}
      <div className={s.tools}>
        {dimensions.data?.dimensions.length ? (
          <>
            <SelectField
              aria-label="Filter field"
              value={path}
              disabled={busy}
              onChange={(e) => {
                resetResult();
                choose(e.target.value);
                change("");
                compare("=");
              }}
            >
              <option value="">Saved metric only</option>
              {dimensions.data.dimensions.map((d) => (
                <option key={d.path} value={d.path}>
                  {d.path}
                </option>
              ))}
            </SelectField>
            {path && (
              <>
                <SelectField
                  aria-label="Condition"
                  value={op}
                  disabled={busy}
                  onChange={(e) => {
                    resetResult();
                    compare(e.target.value);
                  }}
                >
                  {["=", ">", "<", ">=", "<="].map((o) => (
                    <option key={o} value={o}>
                      {o}
                    </option>
                  ))}
                </SelectField>
                <Input
                  aria-label="Filter value"
                  maxLength={250}
                  disabled={busy}
                  placeholder="Value"
                  value={value}
                  style={{ width: "min(180px,100%)" }}
                  onChange={(e) => {
                    resetResult();
                    change(e.target.value);
                  }}
                />
              </>
            )}
          </>
        ) : (
          question && (
            <small>
              {dimensions.error ||
                (dimensions.data ? "No additional filters available." : "Reading available filters…")}
            </small>
          )
        )}
        <Button disabled={busy || (!!path && !value.trim()) || (!!requested?.field && !path)} onClick={() => run()}>
          {busy
            ? "Verifying…"
            : path
              ? "Run filtered metric"
              : question
                ? "Run saved metric only"
                : "Run verified answer"}
        </Button>
        {ask && (
          <Button
            variant="secondary"
            onClick={() => ask("Explain the approved metric " + words(m) + " and its filters.", conn)}
          >
            Ask Coworker
          </Button>
        )}
      </div>
      {!path && !question && !readOnly && (
        <Capacity key={conn + m.definition_digest} metric={m} connection={conn} />
      )}
      {error && (
        <p role="alert" className={s.warn}>
          {error}
        </p>
      )}
      {result && (
        <div className={s.box} style={{ marginTop: 22 }}>
          <strong className={s.good}>Verified execution · v{m.version}</strong>
          {(path || question) && (
            <p>{path ? [path, op, value.trim()].join(" ") : "Saved metric only · no additional filters"}</p>
          )}
          <p className={s.number}>
            {show(result.rows[0][0])} {m.unit}
          </p>
          <div className={s.tools}>
            <Button variant="secondary" onClick={() => inspect(result.receipt_id)}>
              Inspect receipt
            </Button>
            <AnswerComparison initialId={result.receipt_id} />
          </div>
          <p className={s.quiet}>Plan {result.semantic_plan.id.slice(0, 12)}</p>
          {result.caveats?.map((c) => (
            <small key={c}>{c}</small>
          ))}
        </div>
      )}
      <h2>{result ? "Executed SQL" : "Registered formula"}</h2>
      <pre>{result?.sql || m.sql || m.tables?.join(", ")}</pre>
    </article>
  );
}

type AnswerContext = { explore: () => void; simulate: (answer: Receipt) => void };

export function Answers({
  active,
  context,
  conn,
  initial,
  inspectChat,
  assurance,
  ask,
  suggest,
}: {
  conn: string;
  initial: string;
  active: boolean;
  context?: AnswerContext;
  inspectChat?: () => void;
  assurance: (id: string) => void;
  ask?: Ask;
  suggest: (q: string, term: string) => void;
}) {
  const [q, search] = useState("");
  const [selected, select] = useState(initial);
  const [offset, page] = useState(0);
  const { data, error } = useRead<Page>(context ? "" : history(conn) + "&offset=" + offset + "&q=" + encodeURIComponent(q));
  const ref = selected || data?.items[0]?.id;
  const details = useRead<Page>(ref ? history(conn) + "&q=" + encodeURIComponent(ref) : "");
  const answer = details.data?.items.find((a) => a.id === ref && a.connection === conn);
  return (
    <div className={context ? s.focused : s.split}>
      {!context && <aside className={s.list}>
        <h2>Answer history</h2>
        <Input
          maxLength={250}
          placeholder="Question, metric or receipt"
          value={q}
          onChange={(e) => {
            search(e.target.value);
            select("");
            page(0);
          }}
        />
        {data?.items.map((a) => (
          <Button variant="ghost" key={a.id} aria-pressed={ref === a.id} onClick={() => select(a.id)}>
            {a.question}
            {appliedScope(a).map((line, i) => (
              <small key={i}>{line}</small>
            ))}
            <small>
              {a.surface} · {formatTimestamp(a.time)}
            </small>
          </Button>
        ))}
        {data?.next != null && (
          <Button
            variant="link"
            onClick={() => {
              select("");
              page(data.next!);
            }}
          >
            Older answers
          </Button>
        )}
        {offset > 0 && (
          <Button
            variant="link"
            onClick={() => {
              select("");
              page(0);
            }}
          >
            Latest answers
          </Button>
        )}
        {error && <p role="alert">{error}</p>}
      </aside>}
      {/* Keep search and selection, but reload approval and protection after Assurance edits. */}
      {!active ? null : answer ? (
        <Evidence context={context} assurance={assurance} key={answer.id} answer={answer} ask={ask} suggest={suggest} />
      ) : (
        <div className={s.detail}>
          {details.error ||
            (details.data
              ? "Receipt unavailable in this scope."
              : data && !ref
                ? "No answers in this view."
                : "Reading evidence…")}
          {initial && ref === initial && inspectChat && (details.data || details.error) && (
            <p>
              <Button variant="outline" onClick={inspectChat}>
                View original chat evidence
              </Button>
            </p>
          )}
        </div>
      )}
    </div>
  );
}

// The owner-only operation addresses the first local definition for this
// name and dataset. A receipt for another same-name definition cannot edit it.
function ownerTarget(rows: Metric[], conn: string, metric: Metric) {
  return rows.find(m => m.connection === conn && m.name === metric.name &&
    m.home_schema.toLowerCase() === metric.home_schema.toLowerCase());
}

function AssignOwner({ conn, metric, saved }: { conn: string; metric: Metric; saved: (owner: string) => void }) {
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function assign() {
    if (busy || !name.trim()) return;
    setBusy(true);
    setError("");
    try {
      const target = ownerTarget(await read<Metric[]>(registry(conn)), conn, metric);
      if (!target || target.owner?.trim() || target.status !== "approved" ||
          target.definition_digest !== metric.definition_digest) {
        setError("The metric or its owner changed. Reopen the current definition.");
        return;
      }
      const result = await setMetricOwner(metric.name, conn, name.trim(), metric.home_schema);
      if (!result.owner?.trim()) throw new Error("No owner was recorded.");
      saved(result.owner);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return <details>
    <summary>Assign metric owner</summary>
    <p>{metric.label} · {metric.home_schema} · v{metric.version}</p>
    <div className={s.tools}>
      <Input aria-label="Metric owner" placeholder="Person or team" maxLength={120}
        value={name} disabled={busy} onChange={e => setName(e.target.value)} />
      <Button type="button" disabled={busy || !name.trim()} onClick={assign}>Save owner</Button>
    </div>
    {error && <p role="alert">{error}</p>}
  </details>;
}

function Evidence({ answer: a, ask, suggest, assurance, context }: { context?: AnswerContext; assurance: (id:string)=>void; answer: Receipt; ask?: Ask; suggest: (q: string, term: string) => void }) {
  const [assigned, setAssigned] = useState("");
  const { data, error } = useRead<Metric[]>(a.metric ? registry(a.connection) + (assigned ? "&refresh=1" : "") : "");
  const current = data?.find(
    (m) => m.name === a.metric && m.status === "approved" && m.definition_digest === a.definition_digest,
  );
  const me = useMe();
  const mayWrite = !me?.signed_in || me.permissions.includes("resource.write");
  const bound = !!a.plan_verified;
  const [same, filter] = useState(false);
  const peers = (same ? a.matching_peers : a.peers) || [];
  const covered = new Set((a.matching_peers || []).map(p=>p.surface));
  const missing = ["Ask","Data Canvas","Agent","Coworker","Schedule"].filter(name=>name!==a.surface && !covered.has(name));
  const cell = (v: Receipt["value"]) =>
    String(Number(v)) === String(v) ? show(Number(v)) : String(v ?? "—");
  return (
    <article className={s.detail}>
      <small>
        {a.surface} · {formatTimestamp(a.time)}
      </small>
      <h1>{a.question}</h1>
      {a.value !== undefined && a.value !== null && (
        <p className={s.number}>
          {cell(a.value)} {a.unit}
        </p>
      )}
      <div className={s.tools}>
        <AnswerComparison initialId={a.id} />
        {ask && (
          <Button
            variant="secondary"
            onClick={() =>
              ask(
                "Follow up on “" +
                  a.question +
                  "”" +
                  (a.metric ? " using " + a.metric + " v" + a.version : "") +
                  (appliedScope(a).length ? " · " + appliedScope(a).join(" · ") : "") + " — ",
                a.connection,
              )
            }
          >
            Ask Coworker
          </Button>
        )}
        {bound && a.metric && a.value != null && (
          <Brief
            answer={a}
            formatted={[cell(a.value), a.unit].filter(Boolean).join(" ")}
            current={!!current}
          />
        )}
      </div>
      <section aria-label="Metric provenance" className={s.calculation}>
        <div className={s.tools}>
          <strong className={current && bound ? s.good : s.warn}>
            {!bound
              ? "No verified metric plan"
              : current
                ? "Matches approved version"
                : error
                  ? "Registry unavailable"
                  : data
                    ? "Historical version · check current definition"
                    : "Checking version…"}
          </strong>
          {a.metric && <small>v{a.version}</small>}
        </div>
        {current && bound && <small>Metric owner · {current.owner?.trim() || "Unassigned"}</small>}
        {assigned && <p role="status">Assigned to {assigned}. Run the question again for a current receipt.</p>}
        {!assigned && me && mayWrite && bound && current && !current.owner?.trim() && current.home_schema &&
          ownerTarget(data ?? [], a.connection, current) === current &&
          <AssignOwner conn={a.connection} metric={current} saved={setAssigned} />}
        {a.measure && <code>{a.measure}</code>}
        {appliedScope(a).map((line, i) => (
          <p key={i}>{line}</p>
        ))}
        {a.filters?.map((x, i) => (
          <small key={i}>{typeof x === "string" ? x : JSON.stringify(x)}</small>
        ))}
        {!!a.tables?.length && <small>From {a.tables.join(" · ")}</small>}
        {a.reproduction && <small>{a.reproduction}</small>}
        {!a.source_version && <small className={s.warn}>No saved snapshot</small>}
        {mayWrite && <div className={s.tools}>
          {current && bound && a.source_version && (a.grouped || a.value != null) && <Protect open={assurance} key={a.id} answer={a} />}
          <Button variant="secondary" onClick={() => suggest(a.question, current?.label || a.metric?.replaceAll('_', ' ') || '')}>
            Review wording
          </Button>
        </div>}
      </section>
      {context && !!a.tables?.length && (
        <div className={s.tools}>
          <Button size="xs" variant="outline" onClick={context.explore}>Explore ontology</Button>
          <Button size="xs" variant="outline" onClick={() => context.simulate(a)}>Simulate joins</Button>
        </div>
      )}
      <details key={a.id} open={!context}>
        <summary>Query details</summary>
        <small>{a.metric}</small>
        {a.plan_id && <small>Plan {a.plan_id}</small>}
        {a.source_version && <small>Snapshot {a.source_version}</small>}
        <small>Receipt {a.id}</small>
        {a.sql && <pre>{a.sql}</pre>}
      </details>
      {!!a.metric && (
        <section aria-label="Cross-surface comparison">
          <h2>Other answers</h2>
          <div className={s.tools}>
            <Button size="sm" variant="outline" aria-pressed={!same} onClick={()=>filter(false)}>Latest by surface</Button>
            {bound && <Button size="sm" variant="outline" aria-pressed={same} onClick={()=>filter(true)}>Same plan · {covered.size}</Button>}
          </div>
          {same && !!missing.length && <small>No matching plan found for {missing.join(", ")}.</small>}
          {!peers.length && !same && <small>No other visible receipts for this metric.</small>}
          {peers.map((peer) => (
            <div key={peer.id} className={s.peer}>
              <div>
                <strong>{peer.surface}</strong>
                {peer.schema !== a.schema && (
                  <small className={s.warn}>
                    Schema · {peer.schema || "default"} vs {a.schema || "default"}
                  </small>
                )}
                {appliedScope(peer).map((line, i) => (
                  <small key={i}>{line}</small>
                ))}
                <small>{formatTimestamp(peer.time, "short")}</small>
              </div>
              <div>
                {cell(peer.value)} {peer.unit}
              </div>
              <div className={peer.verdict === "equal" && peer.same_plan && !!a.source_version && peer.source_version === a.source_version ? s.good : s.warn}>
                {peer.verdict === "equal"
                  ? "Same value"
                  : peer.verdict === "different"
                    ? "Different value"
                    : "Unverified"}
                <small>
                  {peer.same_plan
                    ? "Same plan"
                    : !bound || !peer.plan_verified
                      ? "Plan unavailable"
                      : peer.definition_digest === a.definition_digest
                        ? JSON.stringify(peer.cut?.filters || []) !== JSON.stringify(a.cut?.filters || [])
                          ? "Same definition · different filters"
                          : "Same definition · different plan"
                        : "Different definition"}
                </small>
                {peer.same_plan && <small>{!peer.source_version || !a.source_version ? "Snapshot unavailable" : peer.source_version===a.source_version ? "Same snapshot" : "Different snapshots"}</small>}
              </div>
              <AnswerComparison previousId={peer.id} initialId={a.id} label={"Compare " + peer.surface} />
            </div>
          ))}
        </section>
      )}
      {a.links?.length ? (
        <details>
          <summary>Relationships</summary>
          <pre>{JSON.stringify(a.links, null, 2)}</pre>
        </details>
      ) : null}
    </article>
  );
}
