"use client";

import { useCallback, useEffect, useEffectEvent, useRef, useState } from "react";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { toast } from "@/components/ui/toast";
import { useExperience } from "@/lib/profiles";
import { Button } from "@/components/ui/button";
import { useInShell, usePageChrome } from "@/components/shell/PageChrome";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import type { CatalogTree } from "@/lib/api";
import { getApiBase } from "@/lib/config";
import { formatDateTime } from "@/lib/format";
import { StockTransfer, type Inventory } from "./StockTransfer";

const mirrorNames = { hubspot: "HubSpot", stripe: "Stripe", frappe: "Frappe" };
type Source = {
  provider?: keyof typeof mirrorNames;
  record: string;
  table: string;
  key?: string;
  measure: string;
  external_id: string;
  conn_id: string;
};
type Objection = {
  revision: number;
  reason: string;
  disproof: string;
  citation: number;
  without: string;
  actor: string;
};
type Wake = {
  agent: string;
  field: string;
  outcome: string;
  expected: string;
  prior: string | null;
  actual: string | null;
  reason: string;
};
type Receipt = {
  amount?: string;
  currency?: string;
  external_id?: string;
  mirror_minutes?: number;
  verified?: string;
  automatic?: boolean;
  wakes?: Wake[];
  disproof?: string;
  citation?: number;
  without?: string;
  dissent?: number[];
  conditions?: Record<string, string>;
  revision: number;
  received: string;
  actor: string;
  kind: string;
  token: string;
  source?: Source;
  issue?: string;
  field?: string;
  value?: string;
  effective?: string;
  schema?: string;
  previous?: number;
  record?: string;
  relation?: string;
  reason?: string;
  event_id?: string;
};
type Item = { connections?: string[]; subjects?: string[]; id: string; name: string; object_type: string };
type Contract = {
  engines: string[];
  read: string;
  listen_seconds: number;
  map: string;
  act: false;
  verify: string;
  valid_hours: number;
};
type Index = { items: Item[]; withheld: boolean; contract?: Contract };
type BackgroundStatus = {
  mirror_minutes?: number;
  enabled: boolean;
  due: number | null;
  attempts: number;
  checked: string | null;
  succeeded: string | null;
  repeats: number;
  error: string;
};
type Review = Item & Inventory & {
  background?: Record<string, BackgroundStatus>;
  scheduler_available?: boolean;
  agents: Record<string, { name: string; expected: string; revision: number }>;
  dissent: Objection[];
  revision: number;
  timeline: Receipt[];
  held: Receipt[];
  facts: Receipt[];
  rejection: number | null;
  evidence: number;
  approval: number | null;
  fields: Record<string, { value: string | null; reason: string; revision: number | null; owner: string }>;
  records: Record<string, { source: Source; relation: string; reason?: string }>;
  status: string;
  rule: Record<string, string>;
};
type Send = (op: string, args?: Record<string, unknown>) => void;
const row = "flex flex-wrap items-center gap-3";
const group = "grid gap-3 [grid-template-columns:repeat(auto-fit,minmax(min(165px,100%),1fr))]";
const muted = "text-xs text-[var(--t3)]";
const line = "border-t border-[var(--b1)] py-3";
const fields = "grid min-w-0 gap-1 text-xs text-[var(--t2)]";

async function request<T>(path: string, body?: object): Promise<T> {
  const res = await fetch(
    getApiBase() + "/catalog/fabric" + path,
    body
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }
      : { cache: "no-store" },
  );
  const data = await res.json();
  if (!res.ok)
    throw new Error(
      typeof data.detail === "string"
        ? data.detail
        : data.detail?.[0]?.msg || "Check your inputs and permissions.",
    );
  return data;
}

function Pick({
  name,
  value,
  set,
  options,
}: {
  name: string;
  value: string;
  set: (s: string) => void;
  options: [string, string][];
}) {
  return (
    <label className={fields}>
      {name}
      <SelectField aria-label={name} value={value} onChange={(e) => set(e.target.value)}>
        {options.map(([v, t]) => (
          <option key={v} value={v}>
            {t}
          </option>
        ))}
      </SelectField>
    </label>
  );
}
function Text({
  name,
  value,
  set,
  hint,
}: {
  name: string;
  value: string;
  set: (s: string) => void;
  hint?: string;
}) {
  return (
    <label className={fields}>
      {name}
      <Input aria-label={name} value={value} placeholder={hint} onChange={(e) => set(e.target.value)} />
    </label>
  );
}
const choices = (list: string[]): [string, string][] => list.map((s) => [s, s]);

function Mapping({
  tree,
  send,
  reported,
  contract,
}: {
  contract: Contract;
  tree: CatalogTree | null;
  send: Send;
  reported: boolean;
}) {
  const catalogs =
    tree?.sections.flatMap((s) => s.entries).filter((c) => contract.engines.includes(c.conn_type)) ?? [];
  const [values, setValues] = useState<Record<string, string>>({ version: "1" });
  const [cols, setCols] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [remap, setRemap] = useState(false);
  const { conn_id, table } = values;
  const engine = catalogs.find((c) => c.conn_id === conn_id)?.conn_type ?? "";
  const mirror = Object.hasOwn(mirrorNames, engine);
  const frappe = engine === "frappe";
  const tables =
    catalogs
      .find((c) => c.conn_id === conn_id)
      ?.schemas.flatMap((s) => s.tables.map((t) => s.name + "." + t.name)) ?? [];
  const bind = (key: string, name: string, hint?: string) => ({
    name,
    hint,
    value: values[key] || "",
    set: (value: string) => {
      if (key === "conn_id" || key === "table") {
        setCols([]);
        setError("");
        setRemap(false);
      }
      setValues((old) => ({
        ...(key === "conn_id" ? {} : key === "table" ? { conn_id } : old),
        [key]: value,
      }));
    },
  });
  useEffect(() => {
    let active = true;
    if (conn_id && table)
      request<string[]>("/columns/" + encodeURIComponent(conn_id) + "?table=" + encodeURIComponent(table))
        .then((c) => {
          if (active) {
            setCols(c);
            if (!c.length) setError("No available fields. Check the table and grants.");
          }
        })
        .catch((e) => {
          if (active) setError(e.message);
        });
    return () => {
      active = false;
    };
  }, [conn_id, table]);
  return (
    <section className="grid gap-4 rounded-[var(--r3)] border border-[var(--b2)] p-4">
      <div className={muted}>
        {reported
          ? "Reported evidence · Kept separate from connected readings."
          : [
              contract.read,
              contract.map,
              mirror
                ? "Reads the local mirror. Background sync updates the entire selected collection."
                : "Listen every " + contract.listen_seconds + "s while open",
              "Background refresh is optional for each connected field",
              contract.verify + " within " + contract.valid_hours + "h",
              !contract.act && "No write access",
            ]
              .filter(Boolean)
              .join(" · ")}
      </div>
      <div className={group}>
        {reported ? (
          <Text {...bind("name", "Source", "e.g. Billing")} />
        ) : (
          <>
            <Pick
              {...bind("conn_id", "Connection")}
              options={[["", "Choose source"], ...catalogs.map((c) => [c.conn_id, c.name] as [string, string])]}
            />
            <Pick {...bind("table", "Table")} options={[["", "Choose table"], ...choices(tables)]} />
            {frappe ? <span>Record key · name</span> :
              <Pick {...bind("key", "Record key")} options={[["", "Choose key"], ...choices(cols)]} />}
          </>
        )}
        <Text {...bind("external_id", "Record ID", frappe ? "Exact Frappe document name" : undefined)} />
        {!reported && (
          <Pick {...bind("column", "Source field")} options={[["", "Choose field"], ...choices(cols.filter(c => !frappe || c !== "name"))]} />
        )}
        <Text {...bind("field", "Business field", "e.g. Payment status")} />
        {reported && (
          <>
            <Text {...bind("value", "Reported value")} />
            <Text {...bind("event_id", "Event ID")} />
            <Text {...bind("version", "Schema version")} />
            <Text {...bind("effective", "Effective time (optional)", "ISO date and zone")} />
          </>
        )}
      </div>
      {error && <div role="alert">{error}</div>}
      {frappe && cols.length > 0 && !cols.includes("name") && <div role="alert">The document name is unavailable. Check sync and access.</div>}
      <div className={row}>
        <Button
          onClick={() =>
            send(reported ? "report" : "observe", { ...values, ...(frappe && { key: "name" }), effective: values.effective || null, remap })
          }
          disabled={
            !!error ||
            !values.field ||
            !values.external_id ||
            !(reported ? values.value && values.name && values.event_id : (frappe ? cols.includes("name") : values.key) && values.column)
          }
        >
          {reported ? "Record event" : "Grant read and verify"}
        </Button>
        <Button variant="secondary" aria-pressed={remap} onClick={() => setRemap(!remap)}>
          {remap ? "Remap confirmed" : "Confirm changed mapping"}
        </Button>
      </div>
    </section>
  );
}

function Rules({ item, send }: { item: Review; send: Send }) {
  const [expected, set] = useState(item.rule);
  return (
    <div className="grid gap-3">
      <span className={muted}>Route matches to your Inbox. A correction updates the same review.</span>
      <div className={group}>
        {Object.keys(item.fields).map((f) => (
          <Text
            key={f}
            name={f + " equals"}
            value={expected[f] ?? ""}
            set={(v) => set({ ...expected, [f]: v })}
          />
        ))}
      </div>
      <div>
        <Button
          onClick={() =>
            send("rule", {
              conditions: Object.fromEntries(
                Object.entries(expected).filter(([f, v]) => item.fields[f] && v.trim()),
              ),
            })
          }
        >
          Save rule
        </Button>
      </div>
    </div>
  );
}

function BackgroundRefresh({
  status, online, held, seconds, toggle, source, canConnect,
}: {
  status?: BackgroundStatus;
  online: boolean;
  held: boolean;
  seconds: number;
  source: Source;
  canConnect: boolean;
  toggle: (enable: boolean, minutes?: number) => void;
}) {
  const active = !!status?.enabled;
  const [minutes, setMinutes] = useState("15");
  const mirror = source.provider && mirrorNames[source.provider];
  return (
    <div className={row + " w-full justify-between"}>
      <div className={muted} role="status">
        {active ? "Background refresh on" : "Background refresh off"}
        {mirror ? (
          <div>
            Syncs all records in the shared {mirror} {source.table.split(".").at(-1)} mirror
            {active && " every " + status?.mirror_minutes + " minutes"}, even with this tab closed.
            {!canConnect && !active && " Requires connection management permission."}
          </div>
        ) : " · Every " + seconds + "s, even after closing this tab"}
        {!online && (active ? " · Scheduler offline, resumes when online" : " · Scheduler offline")}
        {status?.checked && " · Last check " + formatDateTime(status.checked)}
        {status?.succeeded && " · Last verified " + formatDateTime(status.succeeded)}
        {!!status?.repeats && " · Unchanged checks " + status.repeats}
        {status?.error && (
          <div>
            {status.error} {status.attempts > 0 && "Attempt " + status.attempts + ". "}
            Last accepted value retained.
          </div>
        )}
        {online && active && status?.due && " · Next due " + formatDateTime(new Date(status.due * 1000).toISOString())}
      </div>
      {mirror && !active && canConnect && (
        <Pick name="Provider sync interval" value={minutes} set={setMinutes}
          options={[["5", "5 minutes"], ["15", "15 minutes"], ["60", "60 minutes"]]} />
      )}
      <Button
        variant="secondary"
        disabled={!active && (!online || held || (!!mirror && !canConnect))}
        onClick={() => toggle(!active, mirror && !active ? Number(minutes) : undefined)}
      >
        {active ? "Stop background refresh" : mirror ? "Start " + mirror + " sync" : "Start background refresh"}
      </Button>
    </div>
  );
}

export function Fabric({
  tree,
  close,
  inspect = false,
  manageMirror = false,
  initialId = "",
}: {
  tree: CatalogTree | null;
  close: () => void;
  inspect?: boolean;
  manageMirror?: boolean;
  initialId?: string;
}) {
  const { canWrite, canConnect } = useExperience();
  const readOnly = inspect || !canWrite;
  const inShell = useInShell();
  usePageChrome(inspect ? {} : { title: "Business Fabric" });
  const [index, setIndex] = useState<Index>({ items: [], withheld: false });
  const [item, setItem] = useState<Review>();
  const [past, setPast] = useState(0);
  const [mode, setMode] = useState("");
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const [name, setName] = useState("");
  const [type, setType] = useState("Customer");
  const [record, setRecord] = useState("");
  const [reason, setReason] = useState("");
  const [effective, setEffective] = useState("");
  const [listen, setListen] = useState("");
  const serial = useRef(0);
  useEffect(() => {
    const channel = typeof BroadcastChannel === "undefined" ? null : new BroadcastChannel("fabric-access");
    if (!channel) return;
    channel.onmessage = ({ data }) => {
      if (typeof data !== "string") return;
      setIndex((old) => ({ ...old, items: old.items.filter((o) => o.id !== data) }));
      if (mode === "twin") setMode("");
      if (item?.id === data) {
        serial.current++;
        setItem(undefined);
        setListen("");
        setBusy(false);
        setMode("");
        setError("Review access was withdrawn.");
      }
    };
    return () => channel.close();
  }, [item?.id, mode]);
  const describe = (s: Source) =>
    (tree?.sections.flatMap((x) => x.entries).find((c) => c.conn_id === s.conn_id)?.name ||
      (s.conn_id ? "Connected" : "Reported")) +
    " · " +
    s.table +
    " · " +
    s.external_id;
  function reset() {
    setMode("");
    setRecord("");
    setReason("");
    setEffective("");
    setError("");
    setListen("");
  }
  const fetchReview = useCallback(async (n: number, id = "", through = 0) => {
    try {
      const list = await request<Index>("");
      if (n !== serial.current) return;
      setIndex(list);
      const key = id || list.items[0]?.id;
      const data = key
        ? await request<Review>("/reviews/" + key + (through ? "?through=" + through : ""))
        : undefined;
      if (n === serial.current) {
        setItem(data);
        setPast(through);
        if (!data) setMode("new");
      }
    } catch (e) {
      if (n === serial.current) {
        setIndex({ items: [], withheld: true });
        setError((e as Error).message);
      }
    } finally {
      if (n === serial.current) setBusy(false);
    }
  }, []);
  function load(id = "", through = 0) {
    reset();
    setBusy(true);
    setItem(undefined);
    return fetchReview(++serial.current, id, through);
  }
  useEffect(() => {
    const n = ++serial.current;
    void fetchReview(n, initialId);
    return () => {
      if (serial.current === n) serial.current = n + 1;
    };
  }, [fetchReview, initialId]);
  async function send(op: string, args: Record<string, unknown> = {}) {
    const mirrorAction = manageMirror && canWrite && item?.id === initialId &&
      ["refresh", "start_refresh", "stop_refresh"].includes(op) &&
      item.facts.some(f => f.token === args.record && f.source?.provider);
    if (busy || past || (readOnly && !mirrorAction)) return;
    setBusy(true);
    setError("");
    try {
      const creating = op === "create";
      const n = serial.current;
      const data = await request<Review>("/reviews/" + (creating ? "new" : item?.id), {
        op,
        revision: creating ? 0 : item?.revision,
        ...args,
      });
      if (n !== serial.current) return;
      if (op === "withdraw") {
        if (typeof BroadcastChannel !== "undefined") {
          const channel = new BroadcastChannel("fabric-access");
          channel.postMessage(item?.id);
          channel.close();
        }
        toast.success("Review access withdrawn");
        await load();
        return;
      }
      if (creating) {
        setIndex({
          ...index,
          items: [{ id: data.id, name: data.name, object_type: data.object_type }, ...index.items],
        });
        setName("");
      }
      const changed = typeof BroadcastChannel === "undefined" ? null : new BroadcastChannel("fabric-updated");
      changed?.postMessage("refresh");
      changed?.close();
      setItem(data);
      if (op === "pin_transfer" || op === "stock_location") setMode("stock");
      else if (op !== "refresh" || data.held.some((h) => h.token === listen)) reset();
    } catch (e) {
      setListen("");
      setError((e as Error).message);
      if (op !== "create") {
        setItem(undefined);
        setIndex({ items: [], withheld: true });
      }
    } finally {
      setBusy(false);
    }
  }
  // Shell refreshes and unrelated notifications must not postpone the next observation.
  const verify = useEffectEvent((token: string, connection: string) => {
    if (token === listen && !busy && !readOnly && !past)
      void send("refresh", { record: token, conn_id: connection });
  });
  const listeningConnection = item?.background?.[listen]?.enabled
    ? undefined
    : item?.facts.find((e) => e.token === listen)?.source?.conn_id;
  useEffect(() => {
    if (!listen || busy || readOnly || !listeningConnection || past || !index.contract) return;
    const timer = setTimeout(() => verify(listen, listeningConnection), index.contract.listen_seconds * 1000);
    return () => clearTimeout(timer);
  }, [listen, busy, readOnly, listeningConnection, past, index.contract]);
  // Only fetch saved receipts here. The scheduler owns the source read.
  useEffect(() => {
    if (busy || past || mode || !item || !Object.values(item.background ?? {}).some((s) => s.enabled)) return;
    let current = true;
    const n = serial.current;
    const timer = setTimeout(async () => {
      try {
        const updated = await request<Review>("/reviews/" + item.id);
        if (current && n === serial.current) setItem(updated);
      } catch (e) {
        if (!current || n !== serial.current) return;
        setItem(undefined);
        setIndex({ items: [], withheld: true });
        setError((e as Error).message);
      }
    }, 10000);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [busy, item, mode, past]);
  const toggle = (next: string) => {
    reset();
    setMode(next === mode ? "" : next);
  };
  const last = item?.timeline.at(-1);
  const linked = item && Object.entries(item.records).filter(([, r]) => r.relation === "Same object");
  return (
    <div className="h-full overflow-auto text-sm text-[var(--t1)]">
      <div className="mx-auto grid max-w-5xl gap-5 p-5 [overflow-wrap:anywhere]">
        <header className={row}>
          {!inShell && !inspect && (
            <Button variant="link" onClick={close}>
              Catalog
            </Button>
          )}
          <div className="grow">
            {(!inShell || inspect) && <h2 className="text-lg font-semibold">Business Fabric</h2>}
            <span className={muted}>
              {inspect ? "" : "Private reviews · Read-only sources"}
              {index.withheld &&
                !error &&
                (inspect ? "Some reviews are unavailable" : " · Some reviews are unavailable")}
            </span>
          </div>
          <Button variant="secondary" disabled={busy} onClick={() => load(item?.id)}>
            Reload
          </Button>
          {!readOnly && (
            <Button variant="secondary" disabled={busy || !!past} onClick={() => toggle("new")}>
              New object
            </Button>
          )}
        </header>
        {error && (
          <div role="alert" className="text-[var(--red4)]">
            {error}
          </div>
        )}
        <fieldset disabled={busy} className="grid min-w-0 gap-5">
          {readOnly && !busy && !item && !error && <span>No accessible reviews.</span>}
          {!readOnly && mode === "new" && (
            <div className="flex flex-wrap items-end gap-3">
              <Text name="Entity" value={type} set={setType} />
              <Text name="Object name" value={name} set={setName} />
              <Button
                disabled={!type.trim() || !name.trim()}
                onClick={() => send("create", { name, object_type: type })}
              >
                Create object
              </Button>
            </div>
          )}
          {item && (
            <>
              <div className="flex flex-wrap items-end justify-between gap-3">
                <Pick
                  name="Business object"
                  value={item.id}
                  set={(id) => load(id)}
                  options={index.items.map((o) => [
                    o.id,
                    o.object_type +
                      " · " +
                      o.name +
                      (index.items.some(
                        (x) => x.id !== o.id && x.object_type === o.object_type && x.name === o.name,
                      )
                        ? " · " + o.id.slice(0, 8)
                        : ""),
                  ])}
                />
                <Pick
                  name="Evidence at"
                  value={String(past)}
                  set={(v) => load(item.id, Number(v))}
                  options={[
                    ["0", "Current view"],
                    ...item.timeline
                      .slice()
                      .reverse()
                      .map((e) => [String(e.revision), "#" + e.revision + " · " + e.kind] as [string, string]),
                  ]}
                />
              </div>
              <div className="grid gap-2 rounded-[var(--r3)] bg-[var(--bg-1)] p-4" role="status">
                <div className={row}>
                  <h3 className="grow font-semibold">
                    {past ? "Decision at revision " + past : "Current assessment"}
                  </h3>
                  {past ? (
                    <Button variant="secondary" onClick={() => load(item.id)}>
                      Return to current
                    </Button>
                  ) : null}
                  {item.status !== "No rule" && (
                    <span>
                      {item.rejection
                        ? "Rejected #" + item.rejection
                        : item.approval
                          ? "Conditions met"
                          : item.status}
                      {item.approval ? " · Approved #" + item.approval : ""}
                    </span>
                  )}
                  {!readOnly &&
                    !past &&
                    item.status === "Review required" &&
                    !item.approval &&
                    !item.rejection && <Button onClick={() => send("approve")}>Approve review</Button>}
                </div>
                <Dissent item={item} />
                {Object.keys(item.rule).length > 0 && (
                  <div>
                    {Object.entries(item.rule)
                      .map(([k, v]) => k + " = " + v)
                      .join(" and ")}{" "}
                    · Internal only
                  </div>
                )}
                <div className={muted}>
                  {item.object_type} · {item.id.slice(0, 10)} ·{" "}
                  {past ? "Historical #" + past : "Revision " + item.revision}
                  {!past &&
                    last &&
                    " · " +
                      last.kind +
                      (last.previous ? (last.kind === "Repeated" ? " #" : " · Prior #") + last.previous : "")}
                  {!item.approval &&
                  item.timeline.some((e) => e.kind === "Approved" && e.revision <= (past || item.revision))
                    ? " · Approval expired"
                    : ""}
                </div>
              </div>
              {!readOnly && !past && (
                <div className={row}>
                  <Button
                    variant={mode === "connect" ? "secondary" : "default"}
                    onClick={() => toggle("connect")}
                  >
                    Connect field
                  </Button>
                  <Button variant="secondary" onClick={() => toggle("report")}>
                    Report event
                  </Button>
                  <Button variant="secondary" disabled={!Object.keys(item.records).length} onClick={() => toggle("invoice")}>
                    Record invoice
                  </Button>
                  <Button variant="secondary" disabled={!linked?.length} onClick={() => toggle("rule")}>
                    Review rule
                  </Button>
                  <Button variant="link" onClick={() => toggle("withdraw")}>
                    Withdraw access
                  </Button>
                </div>
              )}
              {!inspect && (
                <div className={row}>
                  <Button variant="secondary" onClick={() => toggle("decision")}>
                    {mode === "decision" ? "Close explanation" : "Why did the flag change?"}
                  </Button>
                  <Button variant="link" onClick={() => toggle("twin")}>
                    {mode === "twin" ? "Close twin" : "Workspace twin"}
                  </Button>
                  <Button variant="link" onClick={() => toggle("stock")}>
                    {mode === "stock" ? "Close stock transfer" : "Stock transfer"}
                  </Button>
                  {item.timeline.filter((e) => e.kind === "Rule").length >= 2 && (
                    <Button variant="link" onClick={() => toggle("replay")}>
                      {mode === "replay" ? "Close replay" : "Replay policies"}
                    </Button>
                  )}
                  <Button variant="link" onClick={() => toggle("agents")}>
                    {mode === "agents" ? "Close agents" : "Entity agents"}
                  </Button>
                  {!past &&
                    !readOnly &&
                    item.status === "Review required" &&
                    !item.approval &&
                    !item.rejection && (
                      <Button variant="link" onClick={() => toggle("dissent")}>
                        Record dissent
                      </Button>
                    )}
                </div>
              )}
              {mode === "twin" && <Twin item={item} through={past || item.revision} />}
              {mode === "stock" && !inspect && <StockTransfer key={item.id+":"+item.revision+":"+past}
                item={item} writable={!past && !readOnly && !busy} send={send} request={request}/>}
              {mode === "replay" && <Replay item={item} through={past || item.revision} />}
              {mode === "agents" && (
                <Agents item={item} through={past || item.revision} send={send} writable={!readOnly && !past} />
              )}
              {mode === "dissent" && <Challenge item={item} send={send} />}
              {mode === "withdraw" && (
                <section className={row}>
                  Stop background refresh and permanently close this review and its history. Encrypted receipts are retained.
                  <Button variant="secondary" onClick={reset}>
                    Cancel
                  </Button>
                  <Button onClick={() => send("withdraw")}>Confirm withdrawal</Button>
                </section>
              )}
              {index.contract && (mode === "connect" || mode === "report") && (
                <Mapping
                  contract={index.contract}
                  key={mode}
                  tree={tree}
                  send={send}
                  reported={mode === "report"}
                />
              )}
              {!inspect && mode === "decision" && <Decision key={item.id + ":" + item.revision + ":" + past} item={item} past={past} />}
              {mode === "invoice" && !past && !readOnly && <Invoice item={item} send={send} />}
              {mode === "rule" && <Rules item={item} send={send} />}
              {item.held.map((h) => (
                <div key={h.token} role="alert">
                  {h.field} held · {h.issue} Last accepted value retained.
                </div>
              ))}
              {Object.keys(item.fields).length > 0 && (
                <section>
                  <h3 className="mb-2 font-semibold">Resolved fields</h3>
                  {Object.entries(item.fields).map(([f, field]) => {
                    const candidates = item.facts.filter(
                      (e) =>
                        e.field === f && e.source && item.records[e.source.record].relation === "Same object",
                    );
                    const chosen = candidates.find((e) => e.revision === field.revision);
                    return (
                      <div className={line + " " + row} key={f}>
                        <div className="grow">
                          {f} · <strong>{field.value ?? "Unverified"}</strong>
                          <div className={muted}>
                            {field.reason}
                            {chosen?.source
                              ? " · " +
                                describe(chosen.source) +
                                " · " +
                                chosen.source.measure +
                                " #" +
                                field.revision
                              : ""}
                          </div>
                        </div>
                        {!readOnly && !past && (candidates.length > 1 || field.owner) && (
                          <Pick
                            name={"Authority for " + f}
                            value={field.owner}
                            set={(v) => send("authority", { field: f, record: v })}
                            options={[
                              ["", "Require agreement"],
                              ...candidates.map(
                                ({ source: s }) => [s!.record, describe(s!)] as [string, string],
                              ),
                            ]}
                          />
                        )}
                      </div>
                    );
                  })}
                </section>
              )}
              <section>
                <div className={row + " mb-2"}>
                  <h3 className="grow font-semibold">Source records</h3>
                  {!past && item.timeline.some((e) => e.kind === "Relationship") && (
                    <Button variant="link" onClick={() => toggle("compare")}>
                      {mode === "compare" ? "Close comparison" : "Compare relationships"}
                    </Button>
                  )}
                </div>
                {mode === "compare" && (
                  <CompareLinks key={item.id + item.revision} item={item} describe={describe} />
                )}
                {!Object.keys(item.records).length && (
                  <span className={muted}>
                    Connect one field or record a reported event to begin this review.
                  </span>
                )}
                {Object.entries(item.records).map(([id, r]) => (
                  <div key={id} className={line + " grid gap-2"}>
                    <div className={row}>
                      <div className="grow">
                        {describe(r.source)}
                        <div className={muted}>{r.reason}</div>
                      </div>
                      <span>{r.relation}</span>
                      {!readOnly && !past && (
                        <Button
                          variant="secondary"
                          onClick={() => {
                            reset();
                            setRecord(record === id ? "" : id);
                          }}
                        >
                          Review link
                        </Button>
                      )}
                    </div>
                    {record === id && (
                      <div className={row}>
                        <Text
                          name="Review evidence"
                          value={reason}
                          set={setReason}
                          hint="Why are these related?"
                        />
                        <label className={fields}>
                          Link effective from
                          <Input
                            type="datetime-local"
                            value={effective}
                            onChange={(e) => setEffective(e.target.value)}
                          />
                        </label>
                        {["Same object", "Related payer", "Separate", "Review"].map((rel) => (
                          <Button
                            key={rel}
                            variant="secondary"
                            disabled={!reason.trim() || r.relation === rel}
                            onClick={() =>
                              send("link", {
                                record: id,
                                relation: rel,
                                reason,
                                effective: effective ? new Date(effective).toISOString() : null,
                              })
                            }
                          >
                            {rel === "Review" ? "Undo link" : rel}
                          </Button>
                        ))}
                      </div>
                    )}
                    {item.facts
                      .filter((e) => e.source?.record === id)
                      .map((e) => (
                        <div className={row} key={e.token}>
                          <span className="grow">
                            {e.field} · {e.value}{" "}
                            <span className={muted}>
                              {e.source?.conn_id ? "from " + e.source.measure + " · " : ""}#{e.revision}
                              {e.verified && e.source?.provider && " · Mirror synced " + formatDateTime(e.verified)}
                            </span>
                          </span>
                          {(!readOnly || (manageMirror && canWrite && item.id === initialId && e.source?.provider)) && !past && e.source?.conn_id && (
                            <>
                              <Button
                                variant="link"
                                onClick={() => send("refresh", { record: e.token, conn_id: e.source?.conn_id })}
                              >
                                {e.source.provider ? "Read saved mirror" : "Verify again"}
                              </Button>
                              {!e.source.provider && !item.background?.[e.token]?.enabled && (
                                <Button
                                  variant="secondary"
                                  onClick={() => setListen(listen === e.token ? "" : e.token)}
                                >
                                  {listen === e.token
                                    ? "Stop listening · " + index.contract?.listen_seconds + "s"
                                    : "Listen"}
                                </Button>
                              )}
                              <BackgroundRefresh
                                source={e.source}
                                canConnect={canConnect}
                                status={item.background?.[e.token]}
                                online={!!item.scheduler_available}
                                held={item.held.some((h) => h.token === e.token)}
                                seconds={index.contract?.listen_seconds ?? 30}
                                toggle={(enable, mirror_minutes) =>
                                  send(enable ? "start_refresh" : "stop_refresh", { record: e.token, mirror_minutes })
                                }
                              />
                            </>
                          )}
                        </div>
                      ))}
                  </div>
                ))}
              </section>
              <section>
                <h3 className="mb-2 font-semibold">Event history</h3>
                {item.timeline
                  .slice(0, past || item.revision)
                  .reverse()
                  .map((e) => (
                    <div className={line + " grid gap-1"} key={e.revision}>
                      <div className={row}>
                        <Button variant="link" onClick={() => load(item.id, e.revision)}>
                          #{e.revision} · {e.kind}
                        </Button>
                        {e.source ? describe(e.source) : e.relation || e.field}
                        {e.kind === "Invoice" && <span>{e.external_id} · {e.amount} {e.currency} · {e.effective}</span>}
                        {e.disproof && (
                          <span>
                            Test the alternative · {e.disproof} · Simulated result without #{e.citation} · {e.without}
                          </span>
                        )}
                        {!!e.dissent?.length && <span>Dissent · #{e.dissent.join(", #")}</span>}
                        {e.wakes?.map((w) => (
                          <span key={w.field}>
                            {w.agent} · {w.outcome}
                          </span>
                        ))}
                        {e.field && e.source ? " · " + e.field + " " + e.value : ""} {e.issue || e.reason}
                      </div>
                      <div className={muted}>
                        {e.mirror_minutes && "Provider sync every " + e.mirror_minutes + " minutes · "}
                        {e.verified && "Mirror synced " + formatDateTime(e.verified) + " · "}
                        {e.automatic && "Background refresh · "}
                        {e.event_id && e.event_id + " · "}
                        {e.schema && e.schema + " · "}
                        {e.effective && "Effective " + formatDateTime(e.effective) + " · "}Received{" "}
                        {formatDateTime(e.received)} · {e.actor}
                      </div>
                    </div>
                  ))}
              </section>
            </>
          )}
        </fieldset>
      </div>
    </div>
  );
}

export function ReviewDialog({ close, initialId, manageMirror }: { close: () => void; initialId?: string; manageMirror?: boolean }) {
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) close();
      }}
    >
      <DialogContent maxWidth="880px">
        <DialogTitle>Review evidence</DialogTitle>
        <DialogDescription>These private records are separate from the answer’s sources. They stay out of the conversation.</DialogDescription>
        <div style={{ maxHeight: "70vh", overflow: "auto" }}>
          <Fabric inspect manageMirror={manageMirror} initialId={initialId} tree={null} close={close} />
        </div>
      </DialogContent>
    </Dialog>
  );
}

type Edge = Pick<Receipt, "relation" | "reason" | "revision" | "received" | "effective" | "actor">;
type Comparison = { revision: number; edges: { record: string; then: Edge | null; later: Edge }[] };
function CompareLinks({ item, describe }: { item: Review; describe: (s: Source) => string }) {
  const [effective, setEffective] = useState("");
  const [known, setKnown] = useState("");
  const [answer, setAnswer] = useState<Comparison>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function compare() {
    setBusy(true);
    setAnswer(undefined);
    setError("");
    try {
      const params = new URLSearchParams({ effective: new Date(effective).toISOString() });
      if (known) params.set("known", new Date(known).toISOString());
      const result = await request<Comparison>("/reviews/" + item.id + "/relationships?" + params);
      if (result.revision !== item.revision) throw new Error("This review changed. Reload before comparing.");
      setAnswer(result);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="grid gap-3 rounded-[var(--r3)] border border-[var(--b2)] p-4">
      <div className="flex flex-wrap items-end gap-3">
        <label className={fields}>
          Effective at · local time
          <Input
            type="datetime-local"
            value={effective}
            onChange={(e) => {
              setEffective(e.target.value);
              setAnswer(undefined);
            }}
            disabled={busy}
          />
        </label>
        <label className={fields}>
          Known by · blank for now
          <Input
            type="datetime-local"
            value={known}
            onChange={(e) => {
              setKnown(e.target.value);
              setAnswer(undefined);
            }}
            disabled={busy}
          />
        </label>
        <Button onClick={compare} disabled={busy || !effective}>
          Compare links
        </Button>
      </div>
      {error && <div role="alert">{error}</div>}
      {answer &&
        (answer.edges.length === 0 ? (
          <p>No relationships were effective at that time.</p>
        ) : (
          answer.edges.map((edge) => (
            <div key={edge.record} className={line}>
              <div className="mb-3 font-semibold">{describe(item.records[edge.record].source)}</div>
              <div className={group}>
                {[edge.then, edge.later].map((e, i) => (
                  <div key={i} className="grid content-start gap-1">
                    <span className={muted}>{i ? "With later evidence" : "Known at the time"}</span>
                    <strong>{e ? e.relation + " · #" + e.revision : "No link recorded"}</strong>
                    {e && (
                      <>
                        <span>{e.reason}</span>
                        <span className={muted}>
                          Recorded {formatDateTime(e.received)} · {e.actor}
                        </span>
                      </>
                    )}
                  </div>
                ))}
              </div>
            </div>
          ))
        ))}
    </section>
  );
}

export function FabricDecision({
  id,
  evidence,
  done,
}: {
  id: string;
  evidence: string;
  done: (message: string) => void;
}) {
  const { allows, canWrite, canAnalyze } = useExperience();
  const [item, set] = useState<Review>();
  const [busy, lock] = useState(false);
  const [reason, edit] = useState("");
  const [error, fail] = useState("");
  const allowed = allows("catalog") && allows("inbox") && canWrite && canAnalyze;
  useEffect(() => {
    if (!allowed) return;
    let current = true;
    request<Review>("/reviews/" + id)
      .then((data) => {
        if (!current) return;
        if (
          data.status !== "Review required" ||
          data.approval ||
          data.rejection ||
          String(data.evidence) !== evidence
        )
          fail("The evidence changed. Reopen the current review.");
        else set(data);
      })
      .catch((e) => {
        if (current) fail(e.message);
      });
    return () => {
      current = false;
    };
  }, [id, evidence, allowed]);
  async function decide(op: string) {
    if (!item || busy) return;
    lock(true);
    try {
      await request("/reviews/" + id, { op, revision: item.revision, reason: op === "reject" ? reason : "" });
      done(op === "approve" ? "Review approved" : "Review rejected");
    } catch (e) {
      fail((e as Error).message);
    } finally {
      lock(false);
    }
  }
  if (!allowed) return <p>Business reviews unavailable.</p>;
  if (error) return <div role="alert">{error}</div>;
  if (!item) return <p>Reading current evidence…</p>;
  return (
    <section className="grid gap-3 text-sm [overflow-wrap:anywhere]">
      <strong>Confirm the match · #{item.revision}</strong>
      <Dissent item={item} />
      {Object.keys(item.rule).map((field) => {
        const f = item.fields[field];
        const receipt = item.facts.find((r) => r.revision === f?.revision);
        return (
          <div className={line} key={field}>
            {field} · <strong>{f.value}</strong>
            <div className={muted}>
              {receipt?.source?.table} · {receipt?.source?.external_id} · {f.reason}
            </div>
          </div>
        );
      })}
      <p>
        Approval records an internal decision. Changed evidence reopens the review if it still matches. No
        source is updated.
      </p>
      <Text name="Reason for rejection" value={reason} set={edit} />
      <div className={row}>
        <Button disabled={busy} onClick={() => decide("approve")}>
          Approve #{item.revision}
        </Button>
        <Button disabled={busy || !reason.trim()} variant="secondary" onClick={() => decide("reject")}>
          Reject #{item.revision}
        </Button>
      </div>
    </section>
  );
}

export function RelatedReviews({
  connection,
  question,
  open,
}: {
  connection: string;
  question: string;
  open: (id: string) => void;
}) {
  const [items, setItems] = useState<Item[]>([]);
  useEffect(() => {
    let active = true;
    // Match here. Do not send conversation content to the catalog or any evidence to the model.
    request<Index>("")
      .then((list) => {
        if (active) setItems(Array.isArray(list.items) ? list.items : []);
      })
      .catch(() => {
        if (active) setItems([]);
      });
    const channel = typeof BroadcastChannel === "undefined" ? null : new BroadcastChannel("fabric-access");
    if (channel) channel.onmessage = ({ data }) => setItems((old) => old.filter((i) => i.id !== data));
    return () => {
      active = false;
      channel?.close();
    };
  }, []);
  const words = (s: string) =>
    s
      .toLowerCase()
      .split(/[^\p{L}\p{N}]+/u)
      .filter((w) => w.length >= 3);
  const tokens = new Set(words(question));
  const matches = items.filter((i) => {
    if (i.connections?.length && !i.connections.includes(connection)) return false;
    const name = words(i.name);
    return (
      (name.length > 0 && name.every((w) => tokens.has(w))) ||
      !!i.subjects?.some((s) => words(s).some((w) => tokens.has(w) || tokens.has(w.replace(/s$/, ""))))
    );
  });
  if (!matches.length) return null;
  // Keep the latest link per name. The picker retains every distinct object.
  const visible = matches
    .filter((m, i) => matches.findIndex((other) => other.name === m.name) === i)
    .slice(0, 2);
  return (
    <div className={row + " mt-2"}>
      <span className={muted}>Related private records</span>
      {visible.map((m) => (
        <Button key={m.id} variant="link" size="xs" onClick={() => open(m.id)}>
          {m.name}
        </Button>
      ))}
      {matches.length > visible.length && (
        <Button size="xs" variant="link" onClick={() => open(matches[0].id)}>
          All reviews
        </Button>
      )}
    </div>
  );
}

const inset = "grid gap-3 rounded-[var(--r3)] border border-[var(--b1)] p-4";
function Dissent({ item }: { item: Review }) {
  return item.dissent?.map((d) => (
    <div key={d.revision} className={line}>
      <strong>
        Dissent #{d.revision} · {d.actor}
      </strong>
      <p>{d.reason}</p>
      <p>Test the alternative · {d.disproof}</p>
      <p className={muted}>
        Simulated result without the record cited at #{d.citation} · {d.without}
      </p>
    </div>
  ));
}
function Challenge({ item, send }: { item: Review; send: Send }) {
  const options = Object.keys(item.rule).map(
    (k) => [String(item.fields[k].revision), k + " · #" + item.fields[k].revision] as [string, string],
  );
  const [cite, select] = useState(options[0]?.[0] ?? "");
  const [why, edit] = useState("");
  const [test, change] = useState("");
  return (
    <section className={inset} aria-label="Challenge an input">
      <strong>Challenge a decision input</strong>
      <Pick name="Evidence to challenge" value={cite} set={select} options={options} />
      <Text name="Alternative explanation" value={why} set={edit} />
      <Text name="What would disprove it?" value={test} set={change} />
      <div>
        <Button
          disabled={
            !cite || !why.trim() || !test.trim() || why.trim().toLowerCase() === test.trim().toLowerCase()
          }
          onClick={() => send("dissent", { reason: why, disproof: test, citation: Number(cite) })}
        >
          Save and test without this record
        </Button>
      </div>
    </section>
  );
}
function Agents({
  item,
  through,
  send,
  writable,
}: {
  item: Review;
  through: number;
  send: Send;
  writable: boolean;
}) {
  const available = Object.keys(item.fields).filter((f) => !Object.hasOwn(item.agents, f));
  const [field, select] = useState(available[0] ?? "");
  const [name, edit] = useState("");
  const [expected, set] = useState(item.fields[field]?.value ?? "");
  const wakes = item.timeline
    .slice(0, through)
    .reverse()
    .flatMap((e) => (e.wakes ?? []).map((w) => ({ ...w, revision: e.revision })));
  return (
    <section className={inset} aria-label="Entity agents">
      <div className={row}>
        <strong className="grow">{item.name} · Field monitoring</strong>
        <span className={muted}>Read only · {wakes.length} runs</span>
      </div>
      {Object.entries(item.agents).map(([f, a]) => (
        <div key={f} className={row}>
          <strong>{a.name}</strong>
          <span className="grow">
            {f} · Expected {a.expected}
          </span>
          {writable && (
            <Button variant="secondary" onClick={() => send("unassign", { field: f })}>
              Stop {a.name}
            </Button>
          )}
        </div>
      ))}
      {writable && !!available.length && (
        <>
          <div className={group}>
            <Text name="Agent name" value={name} set={edit} />
            <Pick
              name="Watch field"
              options={choices(available)}
              value={field}
              set={(v) => {
                select(v);
                set(item.fields[v].value ?? "");
              }}
            />
            <Text name="Expected value" value={expected} set={set} />
          </div>
          <div>
            <Button
              disabled={!name.trim() || !expected.trim() || !available.includes(field)}
              onClick={() => send("assign", { field, name, value: expected })}
            >
              Assign agent
            </Button>
          </div>
        </>
      )}
      {!Object.keys(item.fields).length && <p>Link a record to monitor its fields.</p>}
      {!wakes.length && <p className={muted}>Agents check changes to their assigned field on this object.</p>}
      {wakes.map((w) => (
        <div key={w.revision + "-" + w.field} className={line}>
          <div className={row}>
            <strong className="grow">
              {w.agent} · #{w.revision}
            </strong>
            {w.outcome}
          </div>
          {w.field} · {w.prior ?? "Unknown"} → {w.actual ?? "Unknown"} · Expected {w.expected}
          <div className={muted}>{w.reason}</div>
        </div>
      ))}
    </section>
  );
}

function useSnapshot<T>(path: string): { data?: T; error?: string } {
  const [response, save] = useState<{ path: string; data?: T; error?: string }>();
  useEffect(() => {
    let current = true;
    request<T>(path)
      .then((data) => {
        if (current) save({ path, data });
      })
      .catch((e) => {
        if (current) save({ path, error: e.message });
      });
    return () => {
      current = false;
    };
  }, [path]);
  return response?.path === path ? response : {};
}
type TwinRow = {
  id: string;
  name: string;
  type: string;
  revision: number;
  rule: Review["rule"];
  status: string;
  approval: number | null;
  rejection: number | null;
  fields: Review["fields"];
  agents: Record<string, string>;
  links: { record: string; table: string; key: string; relation: string; reason: string }[];
};
function describeRule(rule: Review["rule"]) {
  return Object.entries(rule)
    .map(([k, v]) => k + " = " + v)
    .join(" and ");
}
function Twin({ item, through }: { item: Review; through: number }) {
  const { data, error } = useSnapshot<{ objects: TwinRow[]; received: string; withheld: boolean }>(
    "/reviews/" + item.id + "/twin?through=" + through,
  );
  const [filter, search] = useState("");
  if (!data) return <p role="status">{error || "Reading authorized objects…"}</p>;
  const visible = data.objects.filter((o) =>
    (o.name + " " + o.type).toLowerCase().includes(filter.trim().toLowerCase()),
  );
  return (
    <section aria-label="Workspace twin" className={inset}>
      <div className={row}>
        <div className="grow">
          <strong>
            Workspace twin · {item.name} #{through}
          </strong>
          <div className={muted}>
            {formatDateTime(data.received)} · {data.objects.length} accessible objects · Read only
          </div>
        </div>
        <Text name="Find object" value={filter} set={search} />
      </div>
      {data.withheld && <span className={muted}>Some objects are withheld under current access.</span>}
      {!visible.length && <p>No matching objects</p>}
      <div className="max-h-[50vh] overflow-auto">
        {visible.map((o) => (
          <div key={o.id} className={line}>
            <div className={row}>
              <strong>{o.name}</strong>
              <span className={"grow " + muted}>
                {o.type} · #{o.revision} · {o.id.slice(0, 8)}
              </span>
              {o.approval ? "Approved #" + o.approval : o.rejection ? "Rejected #" + o.rejection : o.status}
            </div>
            {!!Object.keys(o.rule).length && <p className={muted}>Rule · {describeRule(o.rule)}</p>}
            <div className="mt-2 grid gap-2 md:grid-cols-2">
              <div>
                {o.links.map((l) => (
                  <div key={l.record} className="border-l-2 border-[var(--b1)] pl-3">
                    {l.table} · {l.key}
                    <div className={muted}>
                      {l.relation}
                      {l.reason ? " · " + l.reason : ""}
                    </div>
                  </div>
                ))}
              </div>
              <div>
                {Object.entries(o.fields).map(([k, f]) => (
                  <div key={k}>
                    {k} · <strong>{f.value ?? "Unverified"}</strong>
                    <div className={muted}>
                      {f.reason}
                      {f.revision ? " · #" + f.revision : ""}
                      {Object.hasOwn(o.agents, k) ? " · " + o.agents[k] : ""}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}

type ReplayResult = {
  received: string;
  inputs: Record<string, Review["fields"][string] | null>;
  results: { revision: number; conditions: Review["rule"]; status: string }[];
  approval: number | null;
  rejection: number | null;
  status: string;
};
function Replay({ item, through }: { item: Review; through: number }) {
  const rules = item.timeline
    .filter((e) => e.conditions)
    .map(
      (e) => [String(e.revision), "#" + e.revision + " · " + describeRule(e.conditions!)] as [string, string],
    );
  const [left, base] = useState(rules[rules.length - 2][0]);
  const [right, variant] = useState(rules[rules.length - 1][0]);
  const { data, error } = useSnapshot<ReplayResult>(
    "/reviews/" + item.id + "/replay?through=" + through + "&left=" + left + "&right=" + right,
  );
  return (
    <section className={inset} aria-label="Policy replay">
      <div>
        <strong>Policy replay · Evidence #{through}</strong>
        <p className={muted}>Choose a different date with Evidence at. Only the rules change.</p>
      </div>
      <div className={group}>
        <Pick
          name="First rule"
          value={left}
          options={rules}
          set={(v) => {
            if (v === right) variant(left);
            base(v);
          }}
        />
        <Pick
          name="Second rule"
          value={right}
          options={rules}
          set={(v) => {
            if (v === left) base(right);
            variant(v);
          }}
        />
      </div>
      {!data ? (
        <p role="status">{error || "Replaying rules…"}</p>
      ) : (
        <>
          <div className={group}>
            {data.results.map((r) => (
              <div className="grid gap-1 rounded-[var(--r3)] bg-[var(--bg-1)] p-3" key={r.revision}>
                <span className={muted}>
                  Rule #{r.revision} · {r.revision > through ? "Introduced later" : "Available then"}
                </span>
                <strong>{r.status}</strong>
                {describeRule(r.conditions)}
              </div>
            ))}
          </div>
          <div>
            Recorded ·{" "}
            {data.approval
              ? "Approved #" + data.approval
              : data.rejection
                ? "Rejected #" + data.rejection
                : data.status}{" "}
            · {formatDateTime(data.received)}
          </div>
          {Object.entries(data.inputs).map(([k, v]) => (
            <p key={k} className={muted}>
              {k} · {v?.value ?? "Unknown"} · {v?.reason ?? "No evidence"}
              {v?.revision ? " · #" + v.revision : ""}
            </p>
          ))}
        </>
      )}
    </section>
  );
}

function Invoice({ item, send }: { item: Review; send: Send }) {
  return <form className={group} onSubmit={e => {
    e.preventDefault();
    const data = new FormData(e.currentTarget);
    send("invoice", { ...Object.fromEntries(data), effective: new Date(String(data.get("effective"))).toISOString() });
  }}>
    <label className={fields}>Billed record
      <SelectField name="record">{Object.entries(item.records).map(([id, {source}]) =>
        <option key={id} value={id}>{source.table} · {source.external_id}</option>)}</SelectField>
    </label>
    <label className={fields}>Invoice ID<Input required name="external_id" maxLength={100} /></label>
    <label className={fields}>Event time (local)<Input required type="datetime-local" step="1" name="effective" /></label>
    <label className={fields}>Amount<Input required name="amount" inputMode="decimal" /></label>
    <label className={fields}>Currency<Input required name="currency" placeholder="USD" pattern="[A-Z]{3}" /></label>
    <Button type="submit">Save private event</Button>
  </form>;
}

type LinkCut = {relation: string; reason: string; revision: number; effective: string; until?: string; recorded: string; late: boolean};
type DecisionCut = { status: string; rule?: number; links: Record<string, LinkCut | null>;
  fields: Record<string, { expected: string; actual: string | null; reason: string; revision?: number }> };
type Attribution = {invoice: string; revision: number; group: string; amount: string; currency: string; event: string; record: string; edge: LinkCut | null};
type Explanation = { original: DecisionCut; restated: DecisionCut; today: DecisionCut; decision: string;
  latest_links: DecisionCut; current_with_original_rule: DecisionCut | null; received: string; as_of: string;
  reconciled: boolean; changes: (Attribution & { after: string; corrected_edge: LinkCut | null })[];
  totals: {month: string; currency: string; group: string; original: string; restated: string; today: string}[];
  missing: string[]; original_invoices: Attribution[]; restated_invoices: Attribution[]; today_invoices: Attribution[] };

function Decision({item, past}: {item: Review; past: number}) {
  const lastCorrection = item.timeline.findLast(e => e.kind === "Relationship");
  const [base, setBase] = useState(String(past || Math.max(1, (lastCorrection?.revision || item.revision + 1) - 1)));
  const [cut, setCut] = useState(String(item.revision));
  const [mode, setMode] = useState("event");
  const path = "/reviews/" + item.id + "/decision?through=" + base + "&corrected=" + cut + "&mode=" + mode;
  const [answer, setAnswer] = useState<{path: string; data?: Explanation; error?: string}>();
  useEffect(() => {
    let active = true;
    request<Explanation>(path).then(data => { if (active) setAnswer({path, data}); },
      err => { if (active) setAnswer({path, error: err.message}); });
    return () => { active = false; };
  }, [path]);
  const result = answer?.path === path ? answer : undefined;
  const d = result?.data;
  const options = item.timeline.map(e => [String(e.revision), "#" + e.revision + " · " + e.kind + " · " + formatDateTime(e.received)] as [string,string]);
  const label = (id: string) => {
    const s = item.records[id]?.source || item.timeline.find(e => e.source?.record === id)?.source;
    return s ? s.table + " · " + s.external_id : id;
  };
  const evidence = (e?: LinkCut | null) => e ? "#" + e.revision + " · " + e.relation + " · " + e.reason +
    " · From " + e.effective + (e.until ? " until " + e.until + " (exclusive)" : "") +
    " · Recorded " + e.recorded + (e.late ? " · Backdated" : "") : "No retained link";
  return <section className={line + " grid gap-4"} aria-label="Decision explanation">
    <div className={group}>
      <Pick name="As known at" value={base} set={s => { setBase(s); if (+s > +cut) setCut(s); }} options={options} />
      <Pick name="Use links through" value={cut} set={setCut} options={options.filter(([s]) => +s >= +base)} />
      <Pick name="Assign invoices by" value={mode} set={setMode} options={[["event","Event time"],["period_end","Month end (UTC)"],["current","Current at each assessment"]]} />
    </div>
    {result?.error && <p role="alert">{result.error}</p>}
    {!result && <p role="status">Checking retained evidence…</p>}
    {d && <>
      <p>At {formatDateTime(d.received)} the recorded assessment was <strong>{d.decision}</strong>.
        {" "}{!d.original.rule ? "" : d.original.status === d.restated.status ? "The selected mapping change alone leaves the assessment unchanged." :
          "Changing only the links moves the assessment from " + d.original.status + " to " + d.restated.status + "."}</p>
      {Object.entries(d.original.links).map(([id, before]) => {
        const after = d.restated.links[id];
        if (before?.revision === after?.revision) return null;
        return <p key={id}><strong>{label(id)}</strong> · {before?.relation || "Unlinked"} → {after?.relation || "Unlinked"}.
          {after && <> {after.reason} (revision #{after.revision}, effective {formatDateTime(after.effective)})</>}</p>;
      })}
      {Object.entries(d.original.fields).map(([key, before]) => {
        const after = d.restated.fields[key];
        if (!after || (before.actual === after.actual && before.revision === after.revision)) return null;
        return <p key={key}>Rule #{d.original.rule} needs <strong>{key} = {before.expected}</strong>.
          {" "}The original evidence gave {before.actual ?? "no value"}{before.revision && " at #" + before.revision}.
          {" "}With the revised links the value is {after.actual ?? "unknown"}. {after.reason}</p>;
      })}
      {d.missing.map(text => <p key={text} role="alert">{text}</p>)}
      <div className={group}>{([["As known", d.original],["Restated", d.restated],["Today", d.today]] as const).map(([name, state]) =>
        <article key={name} className="grid content-start gap-2 rounded-[var(--r3)] bg-[var(--bg-1)] p-3">
          <h4 className="font-semibold">{name} · {state.status}</h4>
          {state.rule && <p className={muted}>Rule #{state.rule}</p>}
          {Object.entries(state.fields).map(([key, f]) => <div key={key}>{key} · {f.actual ?? "Unknown"} (expected {f.expected})
            <p className={muted}>{f.reason} {f.revision && " · #" + f.revision}</p></div>)}
          <details><summary>Source links</summary>{Object.entries(state.links).map(([id,e]) =>
            <p className={muted + " py-1 break-words"} key={id}>{label(id)} · {evidence(e)}</p>)}</details>
        </article>)}</div>
      <p className={muted}>All later links on original evidence · {d.latest_links.status}. Current evidence and freshness with original rule · {d.current_with_original_rule?.status || "No retained rule"}. Current rule · {d.today.status}. Checked {formatDateTime(d.as_of)}.</p>
      {d.changes.map(r => <details key={r.revision}><summary>{r.invoice} · {r.amount} {r.currency} · {r.group} → {r.after}</summary>
        <p>{label(r.record)} · {r.event}</p><p>{evidence(r.edge)}</p><p>{evidence(r.corrected_edge)}</p></details>)}
      {!!d.totals.length && <div className="overflow-auto"><h4 className="font-semibold">{d.changes.length} moved · {d.reconciled ? "Totals reconcile by month and currency" : "Reconciliation unavailable"}</h4>
        <table className="w-full text-left tabular-nums"><thead><tr>{["Month (UTC)", "Currency", "Link", "As known", "Restated", "Today"].map(s => <th key={s} className="p-2">{s}</th>)}</tr></thead>
          <tbody>{d.totals.map(t => <tr key={t.month+t.currency+t.group}>{[t.month,t.currency,t.group,t.original,t.restated,t.today].map((v,i) => <td key={i} className="p-2">{v}</td>)}</tr>)}</tbody></table>
        {([["Original",d.original_invoices],["Restated",d.restated_invoices],["Today",d.today_invoices]] as const).map(([title,rows]) =>
          <details key={title}><summary>{title} invoice evidence ({rows.length})</summary>{rows.map(r =>
            <p key={r.revision} className={line}>{r.invoice} · {label(r.record)} · {r.event} · {r.amount} {r.currency} · {r.group} · {evidence(r.edge)}</p>)}</details>)}
      </div>}
    </>}
  </section>;
}
