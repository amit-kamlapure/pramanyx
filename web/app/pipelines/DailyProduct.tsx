import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { getApiBase } from "@/lib/config";
import { formatCount, formatTimestampWithOffset as stamp } from "@/lib/format";

type Source = { table: string; columns: Record<string, string> };
type Definition = {
  fact_table: string; fact_key: string; day_column: string; amount_column: string;
  foreign_key: string; dimension_table: string; dimension_key: string; metric: string;
};
type Snapshot = {
  raw_id: string; captured_at: string; definition: Definition; owner: string;
  fact_count: number; dimension_count: number;
};
type Partition = { day: string; version: string; row_count: number; revenue: string; captured_at: string };
type Check = { name: string; status: string; violations?: number; checked_at?: string; check_id?: string };
type RepairGaps = { missing_selected_days?: string[]; missing_retained_days?: string[] };
type Release = Snapshot & RepairGaps & {
  revision: number; release_id: string; status: "held" | "published"; checked_at: string;
  action: string; metric: string; checks: Check[];
};
type Plan = RepairGaps & {
  plan_id: string; owner: string; metric: string; captured_at: string; expected_revision: number;
  raw_id: string; inputs: string[]; days: string[]; delivery_suppressed: boolean; alerts_suppressed: boolean;
  impacted_outputs: { day: string; action: string; previous_version?: string; previous_rows: number }[];
  estimated_work: { fact_rows: number; dimension_rows: number; partitions_to_retain: number; partitions_to_rebuild: number };
};
type Loaded = { current: (Release & { partitions: Partition[] }) | null; snapshots: Snapshot[]; history: Release[] };
const blank: Definition = { fact_table: "", fact_key: "", day_column: "", amount_column: "",
  foreign_key: "", dimension_table: "", dimension_key: "", metric: "" };
const grid = { gridTemplateColumns: "repeat(auto-fit, minmax(170px, 1fr))" };
const muted = { color: "var(--t2)" };
const panel = { border: "1px solid var(--b1)", borderRadius: "var(--r2)", padding: 16, minWidth: 0 };
const validId = /^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$/;
const keyType = /^(VARCHAR|U?(INTEGER|(TINY|SMALL|BIG|HUGE)INT))$/;
const amountType = /^(U?(INTEGER|(TINY|SMALL|BIG|HUGE)INT)|DECIMAL\()/;

class Refusal extends Error {
  constructor(readonly status: number, message: string) { super(message); }
}
async function read<T>(url: string, body?: object): Promise<T> {
  const response = await fetch(url, { cache: "no-store",
    ...(body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }) });
  const data = await response.json().catch(() => { throw new Error("Could not read the release record."); });
  if (!response.ok) throw new Refusal(response.status,
    typeof data.detail === "string" ? data.detail : "Check the source fields, product name and selected days.");
  return data;
}
function Choice({ label, value, options, pick }: {
  label: string; value: string; options: string[]; pick: (next: string) => void;
}) {
  return <label className="grid gap-1">{label}
    <SelectField aria-label={label} value={value} onChange={e => pick(e.target.value)}>
      <option value="" disabled>Choose…</option>
      {options.map(option => <option key={option} value={option}>{option}</option>)}
    </SelectField>
  </label>;
}

function SourceFields({ spec, sources, change }: {
  spec: Definition; sources: Source[]; change: (definition: Definition) => void;
}) {
  const columns = (table: string) => sources.find(s => s.table === table)?.columns ?? {};
  const fact = columns(spec.fact_table);
  const keys = Object.keys(fact).filter(k => keyType.test(fact[k]));
  const tables = sources.map(s => s.table);
  const dimension = columns(spec.dimension_table);
  return <div className="grid gap-3" style={grid}>
    <label className="grid gap-1">Metric name
      <Input value={spec.metric} maxLength={120} onChange={e => change({ ...spec, metric: e.target.value })} />
    </label>
    <Choice label="Fact table" value={spec.fact_table} options={tables}
      pick={fact_table => change({ ...blank, metric: spec.metric, fact_table })} />
    <Choice label="Unique row key" value={spec.fact_key} options={keys}
      pick={fact_key => change({ ...spec, fact_key })} />
    <Choice label="Day" value={spec.day_column} options={Object.keys(fact).filter(k => fact[k] === "DATE")}
      pick={day_column => change({ ...spec, day_column })} />
    <Choice label="Revenue column" value={spec.amount_column} options={Object.keys(fact).filter(k => amountType.test(fact[k]))}
      pick={amount_column => change({ ...spec, amount_column })} />
    <Choice label="Foreign key" value={spec.foreign_key} options={keys}
      pick={foreign_key => change({ ...spec, foreign_key, dimension_key: "" })} />
    <Choice label="Dimension table" value={spec.dimension_table} options={tables.filter(k => k !== spec.fact_table)}
      pick={dimension_table => change({ ...spec, dimension_table, dimension_key: "" })} />
    <Choice label="Dimension key" value={spec.dimension_key}
      options={Object.keys(dimension).filter(k => dimension[k] === fact[spec.foreign_key])}
      pick={dimension_key => change({ ...spec, dimension_key })} />
  </div>;
}

function rows(n: number, kind = "") {
  return formatCount(n) + " " + kind + (n === 1 ? "row" : "rows");
}

function RepairGapNotice({ gaps }: { gaps: RepairGaps }) {
  const selected = gaps.missing_selected_days ?? [];
  const retained = gaps.missing_retained_days ?? [];
  if (!selected.length && !retained.length) return null;
  return <div className="grid gap-1">
    <strong>This snapshot lacks rows needed for the repair.</strong>
    <div className="max-h-32 overflow-auto">
      {selected.length > 0 && <p>Selected dates without rows · {selected.join(", ")}</p>}
      {retained.length > 0 && <p>Published dates missing outside the selection · {retained.join(", ")}</p>}
    </div>
    <p>Check the dates or choose another snapshot. If the source intentionally removed a day,
      use “Check and publish” to rebuild all days from the verified snapshot.</p>
  </div>;
}

function RepairReview({ plan, confirm }: { plan: Plan; confirm: () => void }) {
  const work = plan.estimated_work;
  const safe = plan.delivery_suppressed && plan.alerts_suppressed;
  return <section aria-label="Repair review" className="grid gap-2" style={panel}>
    <strong>{plan.metric} · Revision {formatCount(plan.expected_revision)} · {plan.owner}</strong>
    <p>{plan.inputs.join(" + ")} · Captured {stamp(plan.captured_at)}</p>
    {plan.missing_selected_days?.length || plan.missing_retained_days?.length ?
      <div role="alert"><RepairGapNotice gaps={plan} /></div> : <>
        <p>Check {rows(work.fact_rows, "fact ")} and {rows(work.dimension_rows, "dimension ")}.
          Rebuild {formatCount(work.partitions_to_rebuild)} days and keep {formatCount(work.partitions_to_retain)} unchanged.</p>
        {plan.impacted_outputs.map(row => <div key={row.day}>{row.day} · {row.action}
          {row.previous_version && " · " + rows(row.previous_rows) + " · " + row.previous_version.slice(0, 8)}</div>)}
        <p>{safe ? "Alerts and deliveries are suppressed for this repair." : "Cannot verify delivery suppression."}</p>
        <div><Button disabled={!safe} onClick={confirm}>Confirm repair</Button></div>
      </>}
  </section>;
}

function Published({ current }: { current: NonNullable<Loaded["current"]> }) {
  const [count, show] = useState(30);
  return <section aria-label="Published totals" className="grid gap-2" style={panel}>
    <div className="flex justify-between flex-wrap gap-2">
      <strong>{current.metric} · Revision {formatCount(current.revision)}</strong>
      <span style={muted}>{current.owner} · Published {stamp(current.checked_at)}</span>
    </div>
    <Table><TableHeader><TableRow>
      <TableHead>Day</TableHead><TableHead>Revenue</TableHead><TableHead>Rows</TableHead>
      <TableHead>Source captured</TableHead><TableHead>Version</TableHead>
    </TableRow></TableHeader><TableBody>
      {current.partitions.slice(0, count).map(p => <TableRow key={p.version}>
        <TableCell>{p.day}</TableCell><TableCell>{p.revenue}</TableCell><TableCell>{formatCount(p.row_count)}</TableCell>
        <TableCell>{stamp(p.captured_at)}</TableCell><TableCell title={p.version}>{p.version.slice(0, 8)}</TableCell>
      </TableRow>)}
    </TableBody></Table>
    {count < current.partitions.length && <Button variant="secondary" onClick={() => show(count + 30)}>Show more days</Button>}
  </section>;
}

function Checks({ release, summary = false }: { release: Release; summary?: boolean }) {
  const failed = new Set(release.checks.filter(c => c.status === "fail").map(c => c.name));
  const checks = summary ? release.checks.filter(c => {
    if (c.status === "pass") return false;
    // The join and the quality rule can flag the same missing key.
    return c.status !== "fail" || !c.name.startsWith("quality_") ||
      !failed.has(c.name.replace("quality_", "null_"));
  }) : release.checks;
  return <div className="grid gap-1">
    <RepairGapNotice gaps={release} />
    {checks.map(check => <div key={check.check_id ?? check.name}>
      {check.name.replaceAll("_", " ")} · {check.status}
      {check.violations != null && check.violations > 0 && " · " + formatCount(check.violations) + (check.violations === 1 ? " violation" : " violations")}
    </div>)}
  </div>;
}

async function loadProduct(url: string): Promise<Loaded> {
  const [current, snapshots, history] = await Promise.all([
    read<Loaded["current"]>(url), read<Snapshot[]>(url + "/snapshots"), read<Release[]>(url + "/history"),
  ]);
  if ((history.find(h => h.status === "published")?.release_id ?? null) !== (current?.release_id ?? null))
    throw new Error("The product changed while loading. Refresh to see the latest revision.");
  return { current, snapshots, history };
}

export function DailyProduct({ conn, setBusy }: { conn: string; setBusy: (busy: boolean) => void }) {
  const base = getApiBase() + "/pipelines/" + encodeURIComponent(conn);
  const list = base + "/data-products";
  const [sources, setSources] = useState<Source[]>([]);
  const [ids, setIds] = useState<string[]>([]);
  const [selected, select] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [spec, change] = useState(blank);
  const [loaded, show] = useState<Loaded | null>(null);
  const [raw, pick] = useState("");
  const [dates, edit] = useState("");
  const [plan, review] = useState<Plan | null>(null);
  const [restore, ask] = useState<Release | null>(null);
  const [loading, wait] = useState(true);
  const [error, report] = useState("");
  const [reload, refresh] = useState(0);
  const [preferred, prefer] = useState("");

  useEffect(() => {
    let active = true;
    wait(true);
    setBusy(true);
    show(null);
    review(null);
    ask(null);
    edit("");
    async function open() {
      const [options, products] = await Promise.all([
        read<Source[]>(base + "/product-sources").catch(e => {
          if (!(e instanceof Refusal) || ![422, 503].includes(e.status)) throw e;
          // Previously published data has its own policy checks. A catalog
          // outage should not prevent those checks or hide a dated result.
          if (active) report(e.message);
          return [];
        }), read<string[]>(list),
      ]);
      const id = selected ?? products[0] ?? "";
      if (id && !products.includes(id)) throw new Error("Product unavailable. Refresh to see accessible products.");
      const record = id ? await loadProduct(list + "/" + encodeURIComponent(id)) : null;
      if (!active) return;
      setSources(options);
      setIds(products);
      show(record);
      pick(record?.snapshots.find(s => s.raw_id === preferred)?.raw_id ?? record?.snapshots[0]?.raw_id ?? "");
    }
    open().catch(e => {
      if (active) { setSources([]); setIds([]); report(e.message); }
    }).finally(() => {
      if (active) { wait(false); setBusy(false); }
    });
    return () => { active = false; };
  }, [base, list, selected, preferred, reload, setBusy]);

  const id = selected ?? ids[0] ?? "";
  const current = loaded?.current;
  const last = loaded?.history[0];
  const snapshot = loaded?.snapshots.find(s => s.raw_id === raw);
  const fields = [spec.fact_key, spec.foreign_key, spec.day_column, spec.amount_column];
  const canCreate = validId.test(name) && !ids.includes(name) && Object.values(spec).every(v => v.trim())
    && new Set(fields).size === fields.length;
  const expected_revision = current?.revision ?? 0;
  const days = dates.split(",").map(day => day.trim());
  const canPlan = days.every(d => /^\d{4}-\d{2}-\d{2}$/.test(d)) && new Set(days).size === days.length;

  function reset(next: string | null, capture = "") {
    show(null);
    select(next);
    prefer(capture);
    refresh(n => n + 1);
    report("");
    setName("");
    change(blank);
  }
  async function run(action: string, body: object) {
    const target = id || name;
    if (loading || !validId.test(target)) return;
    wait(true);
    setBusy(true);
    report("");
    review(null);
    ask(null);
    const url = list + "/" + encodeURIComponent(target) + "/" + action;
    try {
      if (action === "repair/plan") {
        review(await read<Plan>(url, body));
      } else {
        const result = await read<Snapshot>(url, body);
        reset(target, result.raw_id);
      }
    } catch (e) {
      if (e instanceof Refusal && e.status === 409) reset(id);
      else if (!(e instanceof Refusal) || e.status !== 422) {
        show(null);
        setIds([]);
        setSources([]);
      }
      report(e instanceof Error ? e.message : "Refresh to verify the last attempt.");
    } finally {
      wait(false);
      setBusy(false);
    }
  }

  return <div className="grid gap-3">
    {error && <p role="alert">{error}</p>}
    {loading && <p role="status">Checking product…</p>}
    <fieldset className="grid gap-3 min-w-0" disabled={loading}>
      <div className="flex gap-2 flex-wrap items-end">
        {ids.length > 0 && <label className="grid gap-1">Product
          <SelectField aria-label="Product" disabled={loading} value={id} onChange={e => reset(e.target.value)}>
            <option value="">New product</option>
            {ids.map(key => <option key={key} value={key}>{key}</option>)}
          </SelectField>
        </label>}
        <Button variant="secondary" onClick={() => reset(ids.includes(id) ? id : null)}>Refresh products</Button>
      </div>
      {!id && sources.length > 0 && <>
        <label className="grid gap-1">Product identifier
          <Input placeholder="daily_revenue" maxLength={80} value={name} onChange={e => setName(e.target.value)} />
        </label>
        {name && (!validId.test(name) || ids.includes(name)) && <p>Choose a unique name starting with a letter or digit. Only letters, digits, underscores and hyphens are allowed.</p>}
        <SourceFields spec={spec} sources={sources} change={change} />
        {fields.every(Boolean) && new Set(fields).size < 4 && <p>Choose four distinct fact columns.</p>}
        <div><Button disabled={!canCreate} onClick={() => run("capture", spec)}>Capture snapshot</Button></div>
      </>}
      {!loading && !error && !sources.length && <p>No accessible source tables found.</p>}
      {loaded && snapshot && <>
        <section className="grid gap-2" style={panel} aria-label="Source snapshots">
          <div className="flex items-end flex-wrap gap-2">
            <label className="grid gap-1">Source snapshot
              <SelectField aria-label="Source snapshot" disabled={loading} value={raw}
                onChange={e => { pick(e.target.value); review(null); ask(null); edit(""); report(""); }}>
                {loaded.snapshots.map(s => <option key={s.raw_id} value={s.raw_id}>
                  {stamp(s.captured_at) + " · " + s.raw_id.slice(0, 8)}
                </option>)}
              </SelectField>
            </label>
            <Button variant="secondary" onClick={() => run("capture", snapshot.definition)}>Capture snapshot</Button>
            <Button onClick={() => run("rebuild", { raw_id: raw, expected_revision })}>Check and publish</Button>
          </div>
          <p>{snapshot.definition.metric} · Sum of {snapshot.definition.amount_column} by {snapshot.definition.day_column} · {snapshot.owner}</p>
          <p style={muted}>{snapshot.definition.fact_table}.{snapshot.definition.foreign_key} ({rows(snapshot.fact_count)})
            {" → "}{snapshot.definition.dimension_table}.{snapshot.definition.dimension_key} ({rows(snapshot.dimension_count)})</p>
        </section>
        {last?.status === "held" && <section style={panel} role="status">
          <strong>Publication held · {stamp(last.checked_at)} · {last.raw_id.slice(0, 8)}</strong>
          {current && <p>Revision {formatCount(current.revision)} remains published.</p>}
          <Checks release={last} summary />
        </section>}
        {current ? <>
          <Published key={current.release_id} current={current} />
          <div className="flex items-end flex-wrap gap-2">
            <label className="grid gap-1 flex-1">Days to repair, separated by commas
              <Input value={dates} placeholder="YYYY-MM-DD, YYYY-MM-DD"
                onChange={e => { edit(e.target.value); review(null); ask(null); }} />
            </label>
            <Button variant="secondary" disabled={!canPlan} onClick={() => run("repair/plan",
              { raw_id: raw, expected_revision, days })}>Preview repair</Button>
          </div>
          {plan && <RepairReview plan={plan} confirm={() => run("repair/execute",
            { raw_id: raw, expected_revision, days, plan_id: plan.plan_id })} />}
        </> : <p>No published totals yet.</p>}
        {loaded.history.length > 0 && <section aria-label="Release history" className="grid gap-2">
          <strong>Release history</strong>
          {loaded.history.map(r => <details key={r.release_id} style={panel}>
            <summary>{r.status === "published" ? "Revision " + formatCount(r.revision) : "Held"} · {r.action} · {stamp(r.checked_at)} · {r.raw_id.slice(0, 8)}</summary>
            <p>{r.owner} · Captured {stamp(r.captured_at)}</p>
            <Checks release={r} />
            {current && r.status === "published" && r.release_id !== current.release_id &&
              (restore?.release_id === r.release_id ? <div className="flex gap-2 flex-wrap items-center">
                <p>Replace all published days with revision {formatCount(r.revision)}?</p>
                <Button onClick={() => run("rollback", { expected_revision, release_id: r.release_id })}>Confirm restore</Button>
                <Button variant="secondary" onClick={() => ask(null)}>Cancel</Button>
              </div> : <Button variant="secondary" onClick={() => { ask(r); review(null); }}>Restore revision</Button>)}
          </details>)}
        </section>}
      </>}
    </fieldset>
  </div>;
}
