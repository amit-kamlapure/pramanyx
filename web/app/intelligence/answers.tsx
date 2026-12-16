import { Protect } from "./assurance";
import { Brief } from "./brief";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { AnswerComparison } from "@/components/AnswerComparison";
import { formatTimestamp, formatPreciseNumber } from "@/lib/format";
import type { MetricDimensions } from "@/lib/api";
import { SelectField } from "@/components/ui/select";
import { appliedScope, read, useRead, type Receipt, type Page, type Ask } from "./data";
import s from "./workspace.module.css";

export type Metric = {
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

function Measure({
  question,
  m,
  conn,
  inspect,
  ask,
}: {
  question?: string;
  m: Metric;
  conn: string;
  inspect: (id: string) => void;
  ask?: Ask;
}) {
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
  function resetResult() {
    save(undefined);
    fail("");
  }
  const [result, save] = useState<Result>();
  const [error, fail] = useState("");
  const [busy, wait] = useState(false);
  async function run() {
    wait(true);
    save(undefined);
    fail("");
    try {
      const r = await read<Result>("/metrics/query", undefined, {
        metric: m.name,
        connection_id: conn,
        schema_name: m.home_schema === "*" ? undefined : m.home_schema,
        coworker_digest: m.definition_digest,
        filters: path ? [{ path, op, value: value.trim() }] : [],
      });
      const p = r.semantic_plan;
      if (
        !p?.id ||
        (path &&
          (p.cut?.filters?.length !== 1 ||
            p.cut.filters[0]?.path !== path ||
            p.cut.filters[0]?.op !== op ||
            p.cut.filters[0]?.value !== value.trim())) ||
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
      save(r);
    } catch (e) {
      fail(String(e));
    } finally {
      wait(false);
    }
  }
  return (
    <article className={s.detail}>
      <small>
        Approved definition · v{m.version} {m.owner && " · " + m.owner}
      </small>
      <h1>{words(m)}</h1>
      {question && (
        <div className={s.box}>
          <strong>{question}</strong>
          <p className={s.warn}>Only the filters you select below apply to the saved metric.</p>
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
        <Button disabled={busy || (!!path && !value.trim())} onClick={run}>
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

export function Answers({
  active,
  conn,
  initial,
  inspectChat,
  ask,
  suggest,
}: {
  conn: string;
  initial: string;
  active: boolean;
  inspectChat?: () => void;
  ask?: Ask;
  suggest: (q: string) => void;
}) {
  const [q, search] = useState("");
  const [selected, select] = useState(initial);
  const [offset, page] = useState(0);
  const { data, error } = useRead<Page>(history(conn) + "&offset=" + offset + "&q=" + encodeURIComponent(q));
  const ref = selected || data?.items[0]?.id;
  const details = useRead<Page>(ref ? history(conn) + "&q=" + encodeURIComponent(ref) : "");
  const answer = details.data?.items.find((a) => a.id === ref && a.connection === conn);
  return (
    <div className={s.split}>
      <aside className={s.list}>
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
      </aside>
      {/* Keep search and selection, but reload approval and protection after Assurance edits. */}
      {!active ? null : answer ? (
        <Evidence key={answer.id} answer={answer} ask={ask} suggest={suggest} />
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

function Evidence({ answer: a, ask, suggest }: { answer: Receipt; ask?: Ask; suggest: (q: string) => void }) {
  const { data, error } = useRead<Metric[]>(a.metric ? registry(a.connection) : "");
  const current = data?.find(
    (m) => m.name === a.metric && m.status === "approved" && m.definition_digest === a.definition_digest,
  );
  const bound = !!(a.plan_id && a.definition_digest && a.sql);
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
        {current && bound && a.source_version && a.value != null && <Protect key={a.id} answer={a} />}
        {ask && (
          <Button
            variant="secondary"
            onClick={() =>
              ask(
                "Follow up on “" +
                  a.question +
                  "”" +
                  (a.metric ? " using " + a.metric + " v" + a.version : ""),
                a.connection,
              )
            }
          >
            Ask Coworker
          </Button>
        )}
        <Button variant="secondary" onClick={() => suggest(a.question)}>
          Review wording
        </Button>
        {bound && a.metric && a.value != null && (
          <Brief
            answer={a}
            formatted={[cell(a.value), a.unit].filter(Boolean).join(" ")}
            current={!!current}
          />
        )}
      </div>
      <div className={s.pair}>
        <section className={s.box}>
          <h2>Metric provenance</h2>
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
          {a.metric && (
            <p>
              {a.metric} · v{a.version}
            </p>
          )}
          {a.plan_id && <small>Plan {a.plan_id.slice(0, 12)}</small>}
          {a.measure && <p>{a.measure}</p>}
          {appliedScope(a).map((line, i) => (
            <p key={i}>{line}</p>
          ))}
          {a.filters?.map((x, i) => (
            <small key={i}>{typeof x === "string" ? x : JSON.stringify(x)}</small>
          ))}
        </section>
        <section className={s.box}>
          <h2>Source evidence</h2>
          {a.tables?.map((t) => (
            <p key={t}>{t}</p>
          ))}
          <small>
            {a.source_version ? "Snapshot " + a.source_version.slice(0, 12) : "No saved snapshot"}
          </small>
          <small>Receipt {a.id.slice(0, 12)}</small>
        </section>
      </div>
      {!!a.peers?.length && (
        <section aria-label="Cross-surface comparison">
          <h2>Same metric across Pramanyx</h2>
          <small>Latest visible answer per surface in the last 250 receipts.</small>
          {a.peers.map((peer) => (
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
              <div className={peer.verdict === "equal" && peer.same_plan ? s.good : s.warn}>
                {peer.verdict === "equal"
                  ? "Same value"
                  : peer.verdict === "different"
                    ? "Different value"
                    : "Unverified"}
                <small>
                  {peer.same_plan
                    ? "Same plan"
                    : !peer.plan_id || !peer.definition_digest
                      ? "Plan unavailable"
                      : peer.definition_digest === a.definition_digest
                        ? JSON.stringify(peer.cut?.filters || []) !== JSON.stringify(a.cut?.filters || [])
                          ? "Same definition · different filters"
                          : "Same definition · different plan"
                        : "Different definition"}
                </small>
              </div>
              <AnswerComparison previousId={peer.id} initialId={a.id} label={"Compare " + peer.surface} />
            </div>
          ))}
        </section>
      )}
      {a.sql && (
        <>
          <h2>Executed SQL</h2>
          <pre>{a.sql}</pre>
        </>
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
