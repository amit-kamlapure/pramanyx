"use client";
import { useState } from "react";
import { RetailCase } from "./RetailCase";
import { Tooltip } from "@/components/ui/tooltip";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { EstimateSql } from "@/components/SqlCost";
import { formatCount, formatMoney } from "@/lib/format";
import { send, type Run, type Item } from "./portableApi";

type Dates = { start: string; end: string; as_of: string };
type Props = { conn: string; item: Item; metric: string; defaults: Dates };
export function PortableMetric(props: Props) {
  const { conn, item, metric, defaults } = props;
  if (!item.readable || !Object.hasOwn(item.labels, metric))
    return <div role="alert">This metric is unavailable under your current access.</div>;
  return (
    <MetricRead
      key={JSON.stringify([conn, item.id, item.revision, item.meaning, metric, defaults])}
      {...props}
    />
  );
}

function MetricRead({ conn, item, metric, defaults }: Props) {
  const [dates, setDates] = useState<Dates>({
    start: defaults.start,
    end: defaults.end,
    as_of: defaults.as_of,
  });
  const [busy, setBusy] = useState(false);
  const [read, setRead] = useState<Run>();
  const [sql, setSQL] = useState("");
  const [error, setError] = useState("");
  function clear() {
    setRead(undefined);
    setSQL("");
    setError("");
  }
  async function submit(statement: boolean, price_revision?: number) {
    clear();
    setBusy(true);
    try {
      const body = { ...dates, id: item.id, revision: item.revision };
      const cid = encodeURIComponent(conn);
      if (statement) {
        setSQL((await send<{ sql: string }>("/intake/portable/" + cid + "/statement", body)).sql);
      } else {
        const result = await send<Run>("/query/portable/" + cid, { ...body, price_revision });
        if (!result.columns.includes(metric) || result.rows.length !== 1 || !result.receipt_id)
          throw new Error("Could not verify this result.");
        setRead(result);
      }
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  const raw = read?.rows[0]?.[read.columns.indexOf(metric)];
  const v = Number(raw);
  const unit = item.units[metric];
  const shown =
    raw == null || raw === "NULL"
      ? "Undefined"
      : !Number.isFinite(v) || Math.abs(v) >= Number.MAX_SAFE_INTEGER / 100
        ? String(raw) + " " + unit
        : unit === "count"
          ? formatCount(v)
          : unit === "USD minor units" || unit === "USD minor units / count"
            ? formatMoney(v / 100, "$")
            : String(raw) + " " + unit;
  const policy = read?.caveats?.filter((s) => s.includes("row policy")) ?? [];
  return (
    <div
      data-testid="portable-metric"
      style={{
        display: "grid",
        gap: 12,
        minWidth: 0,
        padding: 14,
        border: "1px solid var(--b1)",
        borderRadius: "var(--r3)",
      }}
    >
      <div>
        <strong className="aug-fs-h2">{item.labels[metric]}</strong>
        <span className="aug-fs-sm" style={{ color: "var(--t2)" }}>
          {" "}
          · {(item.saved_query ?? item.id).replaceAll("_", " ")} · revision {item.revision}
        </span>
      </div>
      <div style={{ display: "flex", gap: 8, alignItems: "end", flexWrap: "wrap" }}>
        {(["start", "end", "as_of"] as const).map((key, i) => (
          <label key={key}>
            {["From", "Through", "As of"][i]}
            <Input
              type="date"
              value={dates[key]}
              disabled={busy}
              onChange={(e) => {
                clear();
                setDates({ ...dates, [key]: e.target.value });
              }}
            />
          </label>
        ))}
        <Button size="sm" disabled={busy} onClick={() => submit(false)}>
          Run metric
        </Button>
        <EstimateSql run={(rev) => submit(false, rev)} count={1} disabled={busy} />
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => submit(true)}>
          Show saved SQL
        </Button>
      </div>
      {metric === "net_sales" && item.dashboard?.metric === metric && (
        <RetailCase
          key={JSON.stringify(dates)}
          conn={conn}
          period={{ ...dates, id: item.id, revision: item.revision }}
        />
      )}
      {error && <div role="alert">{error}</div>}
      {sql && (
        <>
          <div>Compiled for your mapped role. Current source policies also apply at execution.</div>
          <pre style={{ maxHeight: 180, overflow: "auto", whiteSpace: "pre-wrap" }}>{sql}</pre>
        </>
      )}
      {read && (
        <div>
          <strong
            className="aug-fs-display"
            data-testid="metric-value"
            style={{ fontVariantNumeric: "tabular-nums" }}
          >
            {shown}
          </strong>
          <div
            className="aug-fs-sm"
            style={{ display: "flex", alignItems: "center", gap: 8, color: "var(--t2)" }}
          >
            Receipt {read.receipt_id}
            {policy.length > 0 && (
              <Tooltip content={policy.join(" · ")}>
                <Button size="xs" variant="ghost">
                  Access filters applied
                </Button>
              </Tooltip>
            )}
          </div>
          {read.caveats
            ?.filter((c) => !policy.includes(c))
            .map((c, i) => (
              <div key={i}>{c}</div>
            ))}
        </div>
      )}
    </div>
  );
}
