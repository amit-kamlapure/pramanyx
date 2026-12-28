"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { FormDialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { EstimateSql } from "@/components/SqlCost";
import { send, type Item, type Run } from "./portableApi";
import { MigrateReport, ExportReport } from "./MigrateReport";
import { PortableMetric } from "./PortableMetric";
import { ReportRoutes } from "./ReportRoutes";
import { formatMoney, formatCount } from "@/lib/format";
import example from "@/lib/portableExample.json";

type Inventory = { items: Item[]; admin: boolean; adapters: Record<string, string>[] };
type Plan = {
  issues: string[];
  review: string;
  status: string;
  meaning: string;
  differences: { path: string; from: unknown; to: unknown }[];
  dependencies: Record<string, string[]>;
};
const pretty = (value: unknown) => JSON.stringify(value, null, 2);

function displayValue(raw: unknown, unit: string, exact: boolean) {
  if (raw == null || raw === "NULL") return "Undefined";
  const value = Number(raw);
  if (!exact && Number.isFinite(value) && Math.abs(value) < Number.MAX_SAFE_INTEGER / 100) {
    if (unit === "count") return formatCount(value);
    if (unit === "USD minor units" || unit === "USD minor units / count")
      return formatMoney(value / 100, "$");
  }
  return String(raw) + " " + unit;
}

function Report({ item, conn }: { item: Item; conn: string }) {
  const [period, setPeriod] = useState({ start: item.start, end: item.end, as_of: item.end });
  const [exact, setExact] = useState(false);
  const [result, setResult] = useState<Run>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function run(price_revision?: number) {
    setResult(undefined);
    setBusy(true);
    setError("");
    try {
      setResult(
        await send<Run>("/query/portable/" + conn, {
          ...period,
          id: item.id,
          revision: item.revision,
          price_revision,
        }),
      );
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "end" }}>
        {(["start", "end", "as_of"] as const).map((field, i) => (
          <label key={field}>
            {["From", "Through", "As of"][i]}
            <Input
              type="date"
              disabled={busy}
              value={period[field]}
              onChange={(e) => {
                setPeriod({ ...period, [field]: e.target.value });
                setResult(undefined);
              }}
            />
          </label>
        ))}
        <Button size="sm" disabled={busy} onClick={() => run()}>
          Run report
        </Button>
        <EstimateSql run={run} count={1} disabled={busy} />
      </div>
      <ReportRoutes
        key={JSON.stringify(period)}
        item={item}
        conn={conn}
        period={item.readable ? period : undefined}
        busy={busy}
        onBusy={setBusy}
        onResult={setResult}
      />
      {error && <span role="alert">{error}</span>}
      {result && (
        <div data-testid="portable-results">
          {result.columns.slice(1).map((key, i) => (
            <div
              key={key}
              data-measure={key}
              style={{
                display: "flex",
                justifyContent: "space-between",
                gap: 8,
                paddingBlock: 6,
                borderBottom: "1px solid var(--b1)",
                fontVariantNumeric: "tabular-nums",
              }}
            >
              {item.labels[key]}
              <strong>{displayValue(result.rows[0][i + 1], item.units[key], exact)}</strong>
            </div>
          ))}
          <Button size="xs" variant="ghost" onClick={() => setExact(!exact)}>
            {exact ? "Show formatted values" : "Show source units"}
          </Button>
          {result.caveats?.length ? (
            <p className="aug-fs-sm" style={{ color: "var(--t2)" }}>
              {result.caveats.join(" · ")}
            </p>
          ) : null}
          {result.receipt_id && <small>Receipt {result.receipt_id}</small>}
        </div>
      )}
    </>
  );
}

export function PortableDefinitions({ connId, schema }: { connId: string; schema?: string }) {
  const [open, setOpen] = useState(false);
  return (
    <div>
      <Button variant="secondary" size="sm" onClick={() => setOpen(true)} disabled={!connId}>
        Portable definitions
      </Button>
      <FormDialog
        open={open}
        onOpenChange={setOpen}
        width={830}
        title="Portable definitions"
        description="Run a reviewed definition under your current access. Only an administrator can map a destination."
      >
        {open && <Workspace key={connId} conn={encodeURIComponent(connId)} schema={schema} />}
      </FormDialog>
    </div>
  );
}

function Workspace({ conn, schema }: { conn: string; schema?: string }) {
  const path = "/intake/portable/" + conn;
  const [inventory, setInventory] = useState<Inventory>();
  const [definition, setDefinition] = useState("");
  const [binding, setBinding] = useState("");
  const [plan, setPlan] = useState<Plan>();
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [provider, setProvider] = useState("unity");
  const [sample, setSample] = useState("");
  const [parsed, setParsed] = useState("");
  const [tab, setTab] = useState("Reports");
  useEffect(() => {
    let live = true;
    send<Inventory>(path)
      .then((d) => {
        if (live) setInventory(d);
      })
      .catch((e) => {
        if (live) setError(String(e));
      });
    return () => {
      live = false;
    };
  }, [path]);
  function clear() {
    setError("");
    setPlan(undefined);
    setStatus("");
  }
  function edit(d: unknown, b: unknown) {
    clear();
    setDefinition(pretty(d));
    setBinding(pretty(b));
    setTab("Map a definition");
  }
  async function review(approval = "") {
    clear();
    setBusy(true);
    try {
      const data = await send<Plan>(path, {
        definition: JSON.parse(definition),
        binding: JSON.parse(binding),
        approval,
      });
      if (!approval) {
        setPlan(data);
        return;
      }
      setStatus(data.status === "identical" ? "Already imported. No changes." : "Definition imported.");
      setInventory(await send<Inventory>(path));
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  async function parse() {
    setError("");
    setParsed("");
    setBusy(true);
    try {
      setParsed(pretty(await send(path + "/sample", { provider, payload: JSON.parse(sample) })));
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <div style={{ display: "flex", gap: 8 }}>
        {[
          "Reports",
          ...(inventory?.admin ? ["Map a definition", "Move report"] : []),
          "Catalog support",
        ].map((t) => (
          <Button
            key={t}
            size="sm"
            variant={t === tab ? "secondary" : "ghost"}
            disabled={busy}
            aria-pressed={t === tab}
            onClick={() => {
              setTab(t);
              if (inventory) setError("");
            }}
          >
            {t}
          </Button>
        ))}
      </div>
      {tab === "Move report" && inventory?.admin && (
        <MigrateReport path={path} refresh={async () => setInventory(await send<Inventory>(path))} />
      )}
      {tab === "Reports" && inventory && (
        <>
          {!inventory.items.length && <p>No definitions available under your current access.</p>}
          {inventory.items.map((item) => (
            <section key={item.id + "-" + item.revision} style={{ display: "grid", gap: 12 }}>
              <strong>
                {item.id.replaceAll("_", " ")} · revision {item.revision}
              </strong>
              {item.reviewer && (
                <div>
                  Reviewed by {item.reviewer} · Meaning {item.meaning.slice(0, 12)}{" "}
                  <Button size="xs" variant="ghost" onClick={() => edit(item.definition, item.binding)}>
                    Review or export
                  </Button>
                </div>
              )}
              {item.dashboard && (
                <>
                  <strong>{item.dashboard.title}</strong>
                  {item.readable && (
                    <PortableMetric
                      item={item}
                      metric={item.dashboard.metric}
                      defaults={item.dashboard}
                      conn={decodeURIComponent(conn)}
                    />
                  )}
                  {inventory.admin && <ExportReport path={path} id={item.id} />}
                </>
              )}
              {item.readable ? (
                <Report item={item} conn={conn} />
              ) : (
                <Registration item={item} conn={conn} />
              )}
            </section>
          ))}
        </>
      )}
      {tab === "Map a definition" && inventory?.admin && (
        <>
          <div>
            Only the definition travels. Keep source names and existing group IDs in the local mapping.
            Leave credentials out of both fields.
          </div>
          <div style={{ display: "flex", gap: 8 }}>
            <Button
              size="xs"
              variant="ghost"
              disabled={busy || !!definition || !!binding}
              onClick={() =>
                edit(example, {
                  schema_name: schema || "main",
                  tables: {
                    orders: {
                      table: "orders",
                      columns: Object.fromEntries(
                        Object.keys(example.sources.orders.fields).map((k) => [k, k]),
                      ),
                    },
                  },
                  groups: {},
                })
              }
            >
              Load retail example
            </Button>
            <Button
              size="xs"
              variant="ghost"
              disabled={busy || !definition}
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(definition);
                  setStatus("Definition copied.");
                } catch {
                  setError("Select and copy the definition text manually.");
                }
              }}
            >
              Copy definition
            </Button>
          </div>
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(min(270px, 100%),1fr))",
              gap: 12,
            }}
          >
            <label>
              Portable definition (JSON)
              <Textarea
                aria-label="Portable definition"
                disabled={busy}
                rows={11}
                value={definition}
                onChange={(e) => {
                  clear();
                  setDefinition(e.target.value);
                }}
              />
            </label>
            <label>
              Local mapping (JSON)
              <Textarea
                aria-label="Local mapping"
                disabled={busy}
                rows={11}
                value={binding}
                onChange={(e) => {
                  clear();
                  setBinding(e.target.value);
                }}
              />
            </label>
          </div>
          <div>
            <Button size="sm" disabled={busy || !definition || !binding} onClick={() => review()}>
              Review mapping
            </Button>
          </div>
          {plan && (
            <div data-testid="portable-plan" style={{ overflowWrap: "anywhere" }}>
              <strong>
                {plan.status} · Meaning {plan.meaning.slice(0, 12)}
              </strong>
              {plan.issues.map((issue, i) => (
                <div key={i}>{issue}</div>
              ))}
              {plan.differences.map((change) => (
                <div key={change.path}>
                  {change.path} · {JSON.stringify(change.from)} → {JSON.stringify(change.to)}
                </div>
              ))}
              {Object.entries(plan.dependencies).map(([k, v]) => (
                <div key={k}>
                  {k} ← {v.join(", ")}
                </div>
              ))}
              {plan.review && (
                <Button size="sm" disabled={busy} onClick={() => review(plan.review)}>
                  Confirm import
                </Button>
              )}
            </div>
          )}
          {status && <span role="status">{status}</span>}
        </>
      )}
      {tab === "Catalog support" && inventory && (
        <>
          <div style={{ overflowX: "auto" }}>
            <table>
              <thead>
                <tr>
                  {["Adapter", "Discovery", "Reads", "Snapshots", "Writes", "Policy"].map((h) => (
                    <th key={h}>{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {inventory.adapters.map((row) => (
                  <tr key={row.adapter}>
                    {["adapter", "discovery", "reads", "snapshots", "writes", "policy"].map((k) => (
                      <td key={k} style={{ padding: 6 }}>
                        {row[k]}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {inventory.admin && (
            <>
              <div>Test a redacted metadata sample. This makes no provider request.</div>
              <div>
                {["unity", "glue", "iceberg_rest"].map((p, i) => (
                  <Button
                    size="xs"
                    variant={provider === p ? "secondary" : "ghost"}
                    disabled={busy}
                    key={p}
                    onClick={() => {
                      setProvider(p);
                      setParsed("");
                    }}
                  >
                    {["Unity", "Glue", "Iceberg REST"][i]}
                  </Button>
                ))}
              </div>
              <Textarea
                aria-label="Metadata sample"
                rows={4}
                value={sample}
                disabled={busy}
                onChange={(e) => {
                  setSample(e.target.value);
                  setParsed("");
                }}
              />
              <Button disabled={!sample || busy} onClick={parse}>
                Check sample
              </Button>
              {parsed && <pre style={{ overflow: "auto" }}>{parsed}</pre>}
            </>
          )}
        </>
      )}
      {error && <span role="alert">{error}</span>}
    </>
  );
}

function Registration({ item, conn }: { item: Item; conn: string }) {
  const [busy, setBusy] = useState(false);
  return (
    <>
      <p>Reader access required to run this report.</p>
      <ReportRoutes item={item} conn={conn} busy={busy} onBusy={setBusy} onResult={() => {}} />
    </>
  );
}
