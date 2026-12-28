import { Loading } from "@/components/ui/states";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select";
import { Input } from "@/components/ui/input";
import { formatTimestamp, formatPreciseNumber } from "@/lib/format";
import { appliedScope, read, useRead, type Receipt } from "./data";
import s from "./workspace.module.css";

type Item = Receipt & {
  agent_id?: string;
  paired?: boolean;
  predicates?: string[] | null;
  impact?: { dashboards: string[]; schedules: string[]; questions: string[]; incomplete: boolean };
  agent_question?: string;
  expected: string;
  versionId: string;
  created: string;
  label: string;
  definition_digest: string;
};
type Row = {
  id: string;
  expected: string;
  actual?: string;
  delta?: string;
  reason: string;
  expression?: string;
  predicate?: string;
  examples?: { key: unknown[]; before: string | null; after: string | null }[];
  contrast?: { key: unknown[]; chosen: string | null; other: string | null }[];
  role?: string;
  alternative?: string;
};
type Run = { event: string; at: string; blocked: number; rows: Row[]; revision: string };
type Board = { items: Item[]; history: Run[] };
const url = (conn: string, action = "") =>
  "/answer-assurance" + action + "?connection_id=" + encodeURIComponent(conn);
const number = (v?: string) =>
  v === undefined
    ? "—"
    : String(Number(v)) === v
      ? formatPreciseNumber(Number(v), { maximumSignificantDigits: 17 })
      : v;

export function Protect({ answer, open }: { answer: Receipt; open: (id:string)=>void }) {
  const [message, notify] = useState("");
  const [busy, wait] = useState(false);
  const [added, set] = useState(false);
  const { data, error } = useRead<Board>(url(answer.connection));
  if (error) return <span role="alert">Could not check protection. {error}</span>;
  if (!data) return <span role="status">Checking protection…</span>;
  const protectedItem = data?.items.find(i=>i.id===answer.id || (i.metric===answer.metric && i.schema===answer.schema &&
    JSON.stringify(i.cut || {})===JSON.stringify(answer.cut || {})));
  if (added || protectedItem)
    return (
      <Button variant="outline" onClick={()=>open(protectedItem?.id||answer.id)}>
        {protectedItem && protectedItem.id !== answer.id ? "View protected baseline" : "Protected · View in Assurance"}
      </Button>
    );
  return (
    <>
      <Button
        variant="outline"
        disabled={busy}
        title="Keep an encrypted baseline and block releases that change this answer"
        onClick={async () => {
          wait(true);
          notify("");
          try {
            await read(url(answer.connection, "/protect"), undefined, { receipt: answer.id });
            set(true);
          } catch (e) {
            notify((e as Error).message);
          } finally {
            wait(false);
          }
        }}
      >
        {busy ? "Verifying…" : "Protect answer"}
      </Button>
      {message && (
        <span role="alert" className={s.warn}>
          {message}
        </span>
      )}
    </>
  );
}

function Results({ run, items }: { run: Run; items: Item[] }) {
  return (
    <section className={s.box} aria-label="Replay results">
      <div className={s.tools}>
        <strong className={run.blocked ? s.warn : s.good}>
          {run.blocked
            ? "Blocked · " + run.blocked + " of " + run.rows.length
            : "Passed · " + run.rows.length + " of " + run.rows.length}
        </strong>
        <small>
          {run.event} · {formatTimestamp(run.at)} {run.revision && " · " + run.revision.slice(0, 10)}
        </small>
      </div>
      {run.rows.map((row) => {
        const item = items.find((i) => i.id === row.id);
        return (
          <div key={row.id} className={s.checkRow}>
            <div>
              <strong>{item?.question}</strong>
              <small>
                {(item && appliedScope(item).join(" · ")) || "All rows"} · {item?.surface}
              </small>
              {row.reason && <div className={s.warn}>{row.reason}</div>}
              {row.examples?.map(e => <div key={JSON.stringify(e.key)}>{JSON.stringify(e.key)} · {e.before ?? "null"} → {e.after ?? "null"}</div>)}
              {row.contrast?.map(e => <div key={JSON.stringify(e.key)}>{JSON.stringify(e.key)} · {row.role} {e.chosen ?? "null"} · {row.alternative} {e.other ?? "null"}</div>)}
              {row.expression && (
                <details>
                  <summary>Calculation</summary>
                  <code>
                    {row.expression} {row.predicate}
                  </code>
                </details>
              )}
            </div>
            <div>
              <small>Baseline</small>
              <span>{number(row.expected)}</span>
            </div>
            <div>
              <small>Replay</small>
              <span>{number(row.actual)}</span>
            </div>
            <div>
              <small>Change</small>
              <strong className={row.reason ? s.warn : s.good}>{number(row.delta)}</strong>
            </div>
          </div>
        );
      })}
    </section>
  );
}

function AgentCheck({ item, refresh }: { item: Item; refresh: () => void }) {
  const { data } = useRead<{ agents: { name: string; id: string }[] }>(
    "/agents/custom/routing?connection_id=" + encodeURIComponent(item.connection),
  );
  const [question, edit] = useState(item.agent_id ? "" : [item.question, ...appliedScope(item)].join(" · "));
  const [agent, select] = useState("");
  const [busy, wait] = useState(false);
  const [error, fail] = useState("");
  if (!data?.agents.length && !item.agent_id) return null;
  return (
    <details>
      <summary>{item.agent_id ? "Agent protection active" : "Protect against agent changes"}</summary>
      {item.agent_id ? (
        <p>
          {data?.agents.find((a) => a.id === item.agent_id)?.name || "Linked agent"} · {item.agent_question}
        </p>
      ) : (
        <>
          <p>
            Run the question now and before instruction changes or reactivation. Uses your model provider.
            Only a matching answer can be linked.
          </p>
          <SelectField
            aria-label="Agent to check"
            value={agent}
            disabled={busy}
            onChange={(e) => {
              select(e.target.value);
              fail("");
            }}
          >
            <option value="">Choose agent</option>
            {data?.agents.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
          </SelectField>
        </>
      )}
      <div className={s.tools}>
        <Input
          disabled={busy}
          aria-label={item.agent_id ? "Reason for disconnecting" : "Agent question"}
          placeholder={item.agent_id ? "Reason for disconnecting" : "Business question"}
          maxLength={500}
          value={question}
          onChange={(e) => {
            edit(e.target.value);
            fail("");
          }}
        />
        <Button
          variant="outline"
          disabled={busy || !question.trim() || (!item.agent_id && !agent)}
          onClick={async () => {
            wait(true);
            fail("");
            try {
              await read(url(item.connection, "/agent"), undefined, {
                receipt: item.id,
                agent_id: item.agent_id ? "" : agent,
                question,
              });
              refresh();
            } catch (e) {
              fail((e as Error).message.split(" Open Coworker")[0]);
            } finally {
              wait(false);
            }
          }}
        >
          {busy ? "Checking…" : item.agent_id ? "Disconnect agent" : "Test and link"}
        </Button>
      </div>
      {error && (
        <p role="alert" className={s.warn}>
          {error}
        </p>
      )}
    </details>
  );
}

function RoleChoice({item}: {item: Item}) {
  const [status, setStatus] = useState("");
  async function save(shared: boolean) {
    try {
      await read(url(item.connection, shared ? "/role/shared" : "/role"), undefined, {receipt: item.id});
      setStatus(shared ? "Owner approval recorded for this metric and dataset." : "Saved for your questions about this metric and dataset.");
    } catch (e) { setStatus((e as Error).message); }
  }
  return <section className={s.box}>
    <strong>Use {String(item.cut?.by)} when the relationship is unspecified</strong>
    <p>Review the two results above. Explicit choices always take precedence.</p>
    <div className={s.tools}>
      <Button variant="outline" onClick={() => void save(false)}>Remember for me</Button>
      <Button variant="outline" onClick={() => void save(true)}>Approve as metric owner</Button>
    </div>
    {status && <p role="status">{status}</p>}
  </section>;
}

function Revision({
  item,
  items,
  refresh,
  recent,
}: {
  item: Item;
  items: Item[];
  refresh: () => void;
  recent?: Run;
}) {
  const [measure, type] = useState(item.measure || "");
  const [label, rename] = useState(item.label);
  const [predicates, setPredicates] = useState(item.predicates?.join("\n") || "");
  const [run, show] = useState<Run>();
  const [busy, wait] = useState(false);
  const [error, fail] = useState("");
  const [attempted, setAttempted] = useState(false);
  const [reason, explain] = useState("");
  function reset() {
    setAttempted(false);
    show(undefined);
    fail("");
  }
  async function act(action: "preview" | "save" | "remove") {
    wait(true);
    reset();
    setAttempted(true);
    try {
      if (action === "remove") {
        await read(url(item.connection, "/protect"), undefined, { receipt: item.id, removal_reason: reason });
        refresh();
        return;
      }
      const result = await read<Run>(url(item.connection, "/revision"), undefined, {
        receipt: item.id,
        definition_digest: item.definition_digest,
        ...(item.predicates && predicates !== item.predicates.join("\n")
          ? {predicates: predicates.split("\n").map(p => p.trim()).filter(Boolean)} : {}),
        measure,
        label,
        save: action === "save",
      });
      if (action === "save") {
        refresh();
        return;
      }
      show(result);
    } catch (e) {
      const message = (e as Error).message;
      if (action === "save" && message.includes("Release blocked by")) {
        try {
          const board = await read<Board>(url(item.connection));
          const latest = board.history[0];
          if (latest?.blocked && latest.rows.some((row) => row.id === item.id)) show(latest);
        } catch {
          /* The failed save still has a visible verdict. */
        }
      }
      fail(message.split(" Open Coworker")[0]);
    } finally {
      wait(false);
    }
  }
  return (
    <>
      <section className={s.box}>
        <h2>Check a metric change</h2>
        {item.measure ? (
          <>
            <div className={s.pair}>
              <label>
                Display name
                <Input
                  aria-label="Display name"
                  disabled={busy}
                  value={label}
                  onChange={(e) => {
                    rename(e.target.value);
                    reset();
                  }}
                />
              </label>
              <label>
                Measure
                <Input
                  aria-label="Measure"
                  disabled={busy}
                  value={measure}
                  onChange={(e) => {
                    type(e.target.value);
                    reset();
                  }}
                />
              </label>
            </div>
            <div className={s.tools}>
              {item.predicates && <label>Population filters · one per line
                <textarea aria-label="Population filters" disabled={busy} value={predicates}
                  onChange={e => { setPredicates(e.target.value); reset(); }} />
              </label>}
              <Button disabled={busy || !measure.trim() || !label.trim()} onClick={() => act("preview")}>
                Preview impact
              </Button>
              <Button
                variant="outline"
                disabled={
                  busy ||
                  !measure.trim() ||
                  !label.trim() ||
                  (measure === item.measure && label === item.label && predicates === (item.predicates?.join("\n") || ""))
                }
                onClick={() => act("save")}
              >
                Check and save
              </Button>
              <small>
                Saving reruns every protected filter. Changes that break a check stay unpublished.
              </small>
            </div>
          </>
        ) : (
          <small>Use the metric editor to revise this statement.</small>
        )}
        {error && (
          <p role="alert" className={s.warn}>
            {error}
          </p>
        )}
      </section>
      {run && <Results run={run} items={items} />}
      {!attempted && recent && (
        <div>
          <h2>Latest check on this connection</h2>
          <Results run={recent} items={items} />
        </div>
      )}
      {item.impact && <section className={s.box}>
        <strong>Visible uses of this metric</strong>
        <p>Dashboards · {item.impact.dashboards.join(", ") || "None found"}</p>
        <p>Schedules · {item.impact.schedules.join(", ") || "None found"}</p>
        <p>Agent questions · {item.impact.questions.join(", ") || "None found"}</p>
        {item.impact.incomplete && <p className={s.warn}>Some references could not be checked.</p>}
      </section>}
      {item.paired && <RoleChoice key={item.id} item={item} />}
      {!item.grouped && <AgentCheck item={item} refresh={refresh} />}
      <details>
        <summary>Protection settings</summary>
        <p>Remove this question only for an intentional change. The reason is recorded.</p>
        <div className={s.tools}>
          <Input
            aria-label="Reason for removal"
            value={reason}
            placeholder="Reason for removal"
            onChange={(e) => explain(e.target.value)}
          />
          <Button variant="outline" disabled={!reason.trim() || busy} onClick={() => act("remove")}>
            Remove protection
          </Button>
        </div>
      </details>
    </>
  );
}

export function Assurance({ conn, inspect, initial, focused }: { focused?: boolean; initial?:string; conn: string; inspect: (id: string) => void }) {
  const [rev, reload] = useState(0);
  const [completed, mark] = useState("");
  const { data, error } = useRead<Board>(url(conn) + "&refresh=" + rev);
  const [selected, select] = useState(initial || "");
  const [busy, wait] = useState(false);
  const [message, notify] = useState("");
  const items = (data?.items || []).map((i) => ({ ...i, connection: conn }));
  const item = items.find((i) => i.id === selected) || (focused ? undefined : items[0]);
  const refresh = () => reload((x) => x + 1);
  const recent = data?.history[0];
  return (
    <div className={focused ? s.focused : s.split}>
      {!focused && <aside className={s.list}>
        <h2>Protected questions · {items.length}</h2>
        {items.map((i) => (
          <Button key={i.id} variant="ghost" aria-pressed={i.id === item?.id} onClick={() => select(i.id)}>
            {i.question}
            <small>
              {appliedScope(i).join(" · ") || "All rows"} · {number(i.expected)}
            </small>
          </Button>
        ))}
      </aside>}
      <div className={s.detail}>
        <div className={s.tools}>
          <h1>Answer assurance</h1>
          {recent && recent.at === completed && <small role="status">Replay complete</small>}
          {item && (
            <Button
              variant="outline"
              style={{ marginLeft: "auto" }}
              disabled={busy}
              onClick={async () => {
                wait(true);
                notify("");
                try {
                  const run = await read<Run>(url(conn, "/replay"), undefined, {});
                  mark(run.at);
                  refresh();
                } catch (e) {
                  notify((e as Error).message);
                } finally {
                  wait(false);
                }
              }}
            >
              {busy ? "Checking…" : "Replay all"}
            </Button>
          )}
        </div>
        {(error || message) && <p role="alert">{error || message}</p>}
        {!data && !error && <Loading what="protections" />}
        {data && !item && (
          <p>
            {focused ? "This answer is no longer protected." : "Choose Protect answer on a verified receipt to keep its snapshot for release checks."}
          </p>
        )}
        {item && (
          <div className={s.checks}>
            <section>
              <strong>{item.question}</strong> · {appliedScope(item).join(" · ") || "All rows"}
              <small>
                {item.schema} · {item.surface} · Receipt {item.id} · Snapshot {item.versionId.slice(0, 12)} ·{" "}
                <Button variant="ghost" size="xs" onClick={() => inspect(item.id)}>
                  Original receipt
                </Button>
              </small>
            </section>
            <Revision recent={recent} key={item.id + rev} item={item} items={items} refresh={refresh} />
            {data && data.history.length > 1 && (
              <details>
                <summary>Earlier checks · {data.history.length - 1}</summary>
                {data.history.slice(1).map((h) => (
                  <Results key={h.at} run={h} items={items} />
                ))}
              </details>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
