"use client";

import { useEffect, useState } from "react";
import type { components } from "@/lib/api.gen";
import { getApiBase } from "@/lib/config";
import { countNoun, formatCount, formatDateTime } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { FormDialog } from "@/components/ui/dialog";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";

type Plan = components["schemas"]["Plan"];
type Estimate = {
  original_high_usd?: string | null;
  low_usd: string | null;
  high_usd: string | null;
  missing: string[];
  estimated_usage: { result_bytes: number };
};
type Basis = { revision: number; card: Plan["card"]; mode: Plan["mode"]; estimate: Estimate };
type Quote = Basis & { warnings: string[]; allowed: boolean };
export type RunCost = Basis & {
  history_id?: string | null;
  bill_difference_usd?: string | null;
  ticket: string;
  opened: string;
  reserved_usd: string | null;
  invoiced_usd?: string | null;
  resolution: null | {
    outcome: string;
    overrun_usd: string | null;
    measured: {
      usd: string | null;
      missing: string[];
      usage: { statements: number; result_bytes: number };
      components: Record<string, string | null>;
    };
    attempts: unknown[];
  };
};
type Summary = {
  revision: number;
  plan: Plan | null;
  runs: RunCost[];
  bills: { period_start: string; recorded: string; total: string; unallocated: string }[];
};
const money = (value: string | null | undefined) => (value == null ? "Unknown" : "$" + value);
const labels: Record<string, string> = {
  platform: "Platform",
  statement: "Statement",
  egress_per_mib: "Transfer",
  idle_per_minute: "Idle time",
  tokens_per_thousand: "AI tokens",
};
const missing = (keys: string[]) =>
  keys.length ? "Missing rates for " + keys.map((k) => labels[k] ?? k).join(", ") : "";

function BasisLine({ data }: { data: Basis }) {
  const { card, estimate: q } = data;
  return (
    <>
      <span>
        {card.source} · {card.currency} · effective {card.effective} · revision {data.revision}
      </span>
      <span>
        {data.mode === "enforced" ? "Reservation limit enforced" : "Advisory only"} · actual cost can exceed
        the estimate.
      </span>
      <span>
        Estimate {money(q.low_usd)}
        {q.low_usd !== q.high_usd && " – " + money(q.high_usd)} ·{" "}
        {formatCount(q.estimated_usage.result_bytes)} expected bytes
      </span>
      {q.original_high_usd != null && (
        <span>Original reservation · {money(q.original_high_usd)} before retry</span>
      )}
      {q.missing.length > 0 && <span>{missing(q.missing)}</span>}
    </>
  );
}

export function CostBreakdown({ data }: { data: RunCost }) {
  const r = data.resolution;
  return (
    <section
      aria-label="SQL run cost"
      className="aug-fs-sm"
      style={{ display: "grid", gap: 5, overflowWrap: "anywhere", fontVariantNumeric: "tabular-nums" }}
    >
      <strong>SQL run cost · {r?.outcome ?? "Pending settlement"}</strong>
      <span>Cost ID · {data.ticket}</span>
      {data.history_id && <span>Query run · {data.history_id}</span>}
      <BasisLine data={data} />
      <span>Still reserved · {money(data.reserved_usd)}</span>
      {r && (
        <>
          <span>Measured usage at card rates · {money(r.measured.usd)}</span>
          <span>
            {countNoun(r.measured.usage.statements, "SQL dispatch", "SQL dispatches")} ·{" "}
            {countNoun(r.measured.usage.result_bytes, "result byte")} ·{" "}
            {countNoun(r.attempts.length, "attempt")}
          </span>
          <span>
            {Object.entries(r.measured.components)
              .filter(([, v]) => v == null || Number(v) > 0)
              .map(
                ([k, v]) =>
                  (labels[k] ?? k) +
                  " " +
                  (v != null && Number(v) > 0 && Number(v) < 0.01
                    ? "< $0.01"
                    : money(v?.replace(/(\.\d\d\d*?)0+$/, "$1"))),
              )
              .join(" · ")}
          </span>
          {r.measured.missing.length > 0 && <span>{missing(r.measured.missing)}</span>}
          {Number(r.overrun_usd) > 0 && (
            <strong style={{ color: "var(--amb4)" }}>Over estimate by {money(r.overrun_usd)}</strong>
          )}
        </>
      )}
      <span>
        Linked bill lines ·{" "}
        {data.invoiced_usd === undefined
          ? "Billing permission required"
          : data.invoiced_usd === null
            ? "None recorded"
            : money(data.invoiced_usd)}
      </span>
      {data.bill_difference_usd != null && (
        <span>Linked charges minus card cost · {money(data.bill_difference_usd)}</span>
      )}
    </section>
  );
}

function usePrivate<T>(path: string, active = true) {
  const [result, set] = useState<{ path: string; data: T } | { path: string; error: string }>();
  useEffect(() => {
    if (!active) {
      set(undefined);
      return;
    }
    const c = new AbortController();
    fetch(getApiBase() + path, { cache: "no-store", signal: c.signal })
      .then(async (res) => {
        if (!res.ok) throw Error();
        const data = await res.json();
        if (!c.signal.aborted) set({ path, data });
      })
      .catch(() => {
        if (!c.signal.aborted) set({ path, error: "Cost information unavailable." });
      });
    return () => c.abort();
  }, [path, active]);
  return result?.path === path ? result : undefined;
}

export function ReceiptCost({ id }: { id: string }) {
  const state = usePrivate<RunCost | null>("/receipt/" + encodeURIComponent(id) + "/run-cost");
  if (state && "error" in state) return <span>{state.error}</span>;
  return state?.data ? <CostBreakdown data={state.data} /> : null;
}

export function EstimateSql({
  run,
  count,
  disabled,
}: {
  run: (revision: number) => void;
  count: number;
  disabled: boolean;
}) {
  const [open, set] = useState(false);
  const state = usePrivate<Quote | null>("/usage/sql/estimate", open);
  return (
    <>
      <Button variant="ghost" size="xs" disabled={disabled} onClick={() => set(true)}>
        Estimate
      </Button>
      <FormDialog
        width={465}
        open={open}
        onOpenChange={set}
        title="SQL cost estimate"
        description="The local budget is checked again before each statement starts."
      >
        {!state ? (
          "Checking rates…"
        ) : "error" in state ? (
          state.error
        ) : !state.data ? (
          "No SQL price card is configured. Provider charges are unknown."
        ) : (
          <>
            <strong>Per statement · {formatCount(count)} selected</strong>
            <BasisLine data={state.data} />
            <span>
              Transfer uses the size of the returned rows as compact JSON. Provider scan and network charges
              can differ.
            </span>
            {state.data.warnings.map((w) => (
              <span key={w} role="status">
                {w}
              </span>
            ))}
            <Button
              disabled={!state.data.allowed || disabled}
              onClick={() => {
                if (state.data) {
                  set(false);
                  run(state.data.revision);
                }
              }}
            >
              Run at reviewed rates
            </Button>
          </>
        )}
      </FormDialog>
    </>
  );
}

export function SqlSpend() {
  const [open, set] = useState(false);
  const [version, refresh] = useState(0);
  const state = usePrivate<Summary>("/usage/sql?refresh=" + version, open);
  return (
    <>
      <Button size="xs" variant="outline" onClick={() => set(true)}>
        SQL costs
      </Button>
      <FormDialog
        title="SQL costs"
        description="Your last 25 metered runs and the organization’s recorded weekly bills."
        open={open}
        onOpenChange={set}
      >
        {!state ? (
          "Loading…"
        ) : "error" in state ? (
          state.error
        ) : (
          <>
            <PlanForm data={state.data} saved={() => refresh((v) => v + 1)} />
            {state.data.runs.length === 0 && <span>No metered runs for this account.</span>}
            {state.data.runs.map((r) => (
              <div key={r.ticket} style={{ borderTop: "1px solid var(--b1)", paddingTop: 10 }}>
                <span>{formatDateTime(r.opened)}</span>
                <CostBreakdown data={r} />
              </div>
            ))}
            {state.data.bills.map((b) => (
              <span key={b.recorded}>
                Week of {b.period_start} · {money(b.total)} recorded · {money(b.unallocated)} unallocated
              </span>
            ))}
          </>
        )}
      </FormDialog>
    </>
  );
}

const fields = [
  ["source", "Rate source", "text"],
  ["effective", "Effective date", "date"],
  ["platform", "Platform per run"],
  ["statement", "Per SQL dispatch"],
  ["egress_per_mib", "Per MiB returned"],
  ["included_bytes", "Included bytes per run", "number"],
  ["expected_bytes", "Expected bytes per dispatch", "number"],
  ["idle_per_minute", "Per idle minute"],
  ["tokens_per_thousand", "Per 1,000 AI tokens"],
  ["org_daily", "Organization per UTC day"],
  ["person_daily", "Each person per UTC day"],
] as const;

function PlanForm({ data, saved }: { data: Summary; saved: () => void }) {
  const [edit, set] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, fail] = useState("");
  const p = data.plan;
  const initial: Record<string, string | number | null | undefined> = {
    ...p?.card,
    org_daily: p?.org_daily,
    person_daily: p?.person_daily,
    expected_bytes: p?.expected_bytes,
  };
  async function save(plan: Plan | null) {
    setBusy(true);
    fail("");
    try {
      const r = await fetch(getApiBase() + "/usage/sql/plan", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ revision: data.revision, plan }),
      });
      if (!r.ok)
        throw Error(
          r.status === 403
            ? "Organization management permission required."
            : r.status === 409
              ? "Pricing changed. Reopen SQL costs to review it."
              : "Check the effective date, USD rates and daily limits.",
        );
      saved();
    } catch (e) {
      fail(e instanceof Error ? e.message : "Unable to save the plan.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <span>
        {p
          ? p.card.source +
            " · " +
            p.mode +
            " · daily organization " +
            (p.org_daily ? money(p.org_daily) : "unlimited") +
            " · each person " +
            (p.person_daily ? money(p.person_daily) : "unlimited")
          : "No SQL price card configured."}
      </span>
      <Button size="xs" variant="outline" onClick={() => set(true)}>
        Edit SQL price card
      </Button>
      <FormDialog
        title="SQL price card"
        open={edit}
        onOpenChange={set}
        busy={busy}
        description="USD planning rates for SQL Editor and builder runs, counts and pages. Blank rates mean unknown. Use zero only for included services."
      >
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const values = new FormData(e.currentTarget);
            const text = (key: string) => String(values.get(key) ?? "").trim();
            const rate = (key: string) => text(key) || null;
            void save({
              expected_bytes: Number(text("expected_bytes")),
              org_daily: rate("org_daily"),
              person_daily: rate("person_daily"),
              mode: text("enforce") ? "enforced" : "advisory",
              card: {
                source: text("source"),
                effective: text("effective"),
                currency: "USD",
                platform: rate("platform"),
                statement: rate("statement"),
                included_bytes: Number(text("included_bytes")),
                egress_per_mib: rate("egress_per_mib"),
                tokens_per_thousand: rate("tokens_per_thousand"),
                idle_per_minute: rate("idle_per_minute"),
              },
            });
          }}
          style={{ display: "grid", gap: 12 }}
        >
          <div
            style={{
              display: "grid",
              gap: 10,
              gridTemplateColumns: "repeat(auto-fit,minmax(min(220px,100%),1fr))",
            }}
          >
            {fields.map(([key, label, type]) => (
              <label key={key} className="aug-fs-sm">
                {label}
                <Input
                  type={type ?? "text"}
                  name={key}
                  defaultValue={initial[key] ?? (key === "included_bytes" ? 0 : "")}
                  required={!!type}
                  min={type === "number" ? 0 : undefined}
                />
              </label>
            ))}
          </div>
          <span>
            Transfer uses compact JSON result bytes. Model tokens and idle time apply only to measured
            activity. Costs round once per run to the nearest cent.
          </span>
          <label>
            <Checkbox name="enforce" defaultChecked={p?.mode === "enforced"} /> Enforce reservation limits
          </label>
          <span>
            Advisory limits only warn. Enforcement declines unknown estimates or insufficient funds before
            dispatch. Actual usage can exceed the reservation.
          </span>
          {error && <span role="alert">{error}</span>}
          <Button type="submit" disabled={busy}>
            Save price card
          </Button>
          {p && (
            <Button type="button" variant="outline" disabled={busy} onClick={() => void save(null)}>
              Stop pricing future runs and remove SQL limits
            </Button>
          )}
        </form>
      </FormDialog>
    </>
  );
}
