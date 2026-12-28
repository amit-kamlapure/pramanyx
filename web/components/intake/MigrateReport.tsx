"use client";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Input } from "@/components/ui/input";
import example from "@/lib/portableExample.json";
import { send } from "./portableApi";
import { RetailTemplate, retailReady, type ReportBinding, type RetailSetup } from "./RetailTemplate";

const pretty = (doc: unknown) => JSON.stringify(doc, null, 2);
const retail = {
  format: "inventory/1",
  definition: example,
  principals: ["steward", "unrestricted", "western"],
  query: {
    id: "monthly_sales",
    query_text: "SELECT MEASURE(net_sales) AS net_sales FROM order_book",
    data_source_id: "orders",
  },
  dashboard: {
    title: "Monthly revenue",
    dataset_query_id: "monthly_sales",
    metric: "net_sales",
    start: "2024-02-01",
    end: "2024-02-29",
    as_of: "2024-03-15",
    filter: "period",
  },
};
type Review = {
  status: string;
  review: string;
  identity?: string;
  template: ReportBinding;
  requirements: string[];
  issues: string[];
  dependencies: Record<string, string[]>;
  items: { asset: string; status: string; reason: string }[];
  layout: { dashboard: typeof retail.dashboard };
  definition?: object;
};

export function MigrateReport({ path, refresh }: { path: string; refresh: () => Promise<void> }) {
  const [contents, setContents] = useState("");
  const [mapping, setMapping] = useState("");
  const [setup, setSetup] = useState<RetailSetup>();
  const [plan, setPlan] = useState<Review>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  function load(raw: string, draftMapping = "") {
    setContents(raw);
    setMapping(draftMapping);
    setSetup(undefined);
    setError("");
    setStatus("");
    setPlan(undefined);
  }
  function invalidate() {
    setError("");
    setPlan((current) =>
      current && { ...current, review: "", issues: [], identity: "", definition: undefined },
    );
  }
  async function inspect(mode: "retail" | "inventory" | "review" | "apply") {
    const inventory = mode === "retail" || mode === "inventory";
    const raw = mode === "retail" || setup ? pretty(retail) : contents;
    setError("");
    setBusy(true);
    setStatus("");
    const approval = mode === "apply" ? plan?.review : "";
    // Keep the editable form in place if the destination rejects a binding.
    if (setup) invalidate();
    else setPlan(undefined);
    try {
      const result = await send<Review>(path + "/migration", {
        contents: raw,
        mapping: inventory ? null : setup?.binding ?? JSON.parse(mapping),
        approval,
      });
      if (approval) {
        setPlan(undefined);
        setStatus(
          result.status === "identical"
            ? "Already installed. No changes."
            : "Report installed. Open Reports to run it.",
        );
        await refresh();
      } else {
        setPlan(result);
        if (mode === "retail") setSetup({ binding: result.template, confirmed: {} });
        else if (!setup && !mapping) setMapping(pretty(result.template));
      }
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  const blocked = plan?.items.some((x) => x.status === "blocked");
  const ready = setup ? retailReady(setup) : !!mapping;
  const assets = plan && (
    <>
      {plan.items.map((x, i) => (
        <div key={i}>
          {x.asset} · {x.status} {x.reason}
        </div>
      ))}
      {Object.entries(plan.dependencies).map(([k, v]) => (
        <div key={k}>
          {k} ← {v.join(", ")}
        </div>
      ))}
    </>
  );
  return (
    <>
      <strong>Move one filtered report</strong>
      <div>
        Use a redacted inventory or an exported report. Review the query, dates, and local roles before
        importing. Schedules and deliveries stay off.
      </div>
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
        <Button size="xs" disabled={busy} variant="secondary" onClick={() => load(pretty(retail))}>
          Load example inventory
        </Button>
        <Button
          size="xs"
          disabled={busy}
          variant="secondary"
          onClick={() => (setup ? load(contents, mapping) : inspect("retail"))}
        >
          {setup ? "Back to inventory" : "Retail template"}
        </Button>
      </div>
      {!setup && (
        <>
          <Input
            aria-label="Open report file"
            type="file"
            accept=".json"
            disabled={busy}
            onChange={async (e) => {
              const file = e.target.files?.[0];
              e.target.value = "";
              if (!file) return;
              load("");
              if (file.size > 2097152) {
                setError("Choose a file up to 2 MiB.");
                return;
              }
              setBusy(true);
              try {
                load(await file.text());
              } catch {
                setError("Could not read the file.");
              } finally {
                setBusy(false);
              }
            }}
          />
          <Textarea
            aria-label="Report inventory or package"
            rows={5}
            disabled={busy}
            value={contents}
            onChange={(e) => load(e.target.value)}
          />
          <div>
            <Button size="sm" disabled={busy || !contents} onClick={() => inspect("inventory")}>
              Inspect inventory
            </Button>
          </div>
        </>
      )}
      {plan && (
        <div data-testid="migration-plan" style={{ display: "grid", gap: 8, overflowWrap: "anywhere" }}>
          <strong>
            {plan.layout.dashboard.title} · {plan.layout.dashboard.metric} · {plan.layout.dashboard.start} –{" "}
            {plan.layout.dashboard.end}
          </strong>
          {setup && !blocked ? (
            <details>
              <summary>Inventory and dependencies</summary>
              {assets}
            </details>
          ) : (
            assets
          )}
          {!blocked && (
            <>
              {setup ? (
                <RetailTemplate
                  setup={setup}
                  dashboard={plan.layout.dashboard}
                  busy={busy}
                  onChange={(next) => {
                    setSetup(next);
                    invalidate();
                  }}
                />
              ) : (
                <>
                  <div>
                    Map each role to a distinct existing group. Required roles include{" "}
                    {plan.requirements.join(", ")}. Review the schema, table and column names.
                  </div>
                  <Textarea
                    aria-label="Report destination mapping"
                    rows={8}
                    disabled={busy}
                    value={mapping}
                    onChange={(e) => {
                      setMapping(e.target.value);
                      invalidate();
                    }}
                  />
                </>
              )}
              {plan.issues.map((x, i) => (
                <div key={i}>{x}</div>
              ))}
              <div>
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={busy || !ready}
                  onClick={() => inspect("review")}
                >
                  Review destination
                </Button>
              </div>
              {plan.review && ready && (
                <>
                  <div>
                    Destination · {plan.status} · package {plan.identity?.slice(0, 12)}
                  </div>
                  <pre style={{ maxHeight: 200, overflow: "auto" }}>{pretty(plan.definition)}</pre>
                  <div>
                    <Button size="sm" disabled={busy} onClick={() => inspect("apply")}>
                      Confirm report import
                    </Button>
                  </div>
                </>
              )}
            </>
          )}
        </div>
      )}
      {status && <div role="status">{status}</div>}
      {error && <div role="alert">{error}</div>}
    </>
  );
}

export function ExportReport({ path, id }: { path: string; id: string }) {
  const [error, setError] = useState("");
  async function download() {
    setError("");
    try {
      const data = await send(path + "/migration/" + encodeURIComponent(id));
      const href = URL.createObjectURL(new Blob([pretty(data)], { type: "application/json" }));
      const link = document.createElement("a");
      link.href = href;
      link.download = id + ".report.json";
      link.click();
      setTimeout(() => URL.revokeObjectURL(href), 1000);
    } catch (e) {
      setError(String(e));
    }
  }
  return (
    <div>
      <Button size="xs" variant="secondary" onClick={download}>
        Export report
      </Button>
      {error && <div role="alert">{error}</div>}
    </div>
  );
}
