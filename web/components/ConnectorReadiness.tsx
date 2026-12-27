"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { getConnections, type Connection } from "@/lib/api";
import type { ConnectorDeclaration } from "@/lib/connectors.gen";
import { formatTimestampWithOffset } from "@/lib/format";

// One workspace-scoped list feeds both the check history and Combine sources.
type Result = { workspaceId?: string; connections: Connection[]; state: "ready" | "unavailable" };

export function useConnectionChecks(workspaceId?: string) {
  const [result, setResult] = useState<Result | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    setResult(null);
    getConnections(signal, true).then(connections => {
      if (!Array.isArray(connections) || connections.some(c =>
        typeof c?.id !== "string" || typeof c.name !== "string" || typeof c.conn_type !== "string"
      )) throw new Error("Invalid connection list");
      if (!signal.aborted) setResult({ workspaceId, connections, state: "ready" });
    }).catch(() => {
      if (!signal.aborted) setResult({ workspaceId, connections: [], state: "unavailable" });
    });
    return () => controller.abort();
  }, [workspaceId, attempt]);

  // Hide the previous workspace's rows even on the render before effect cleanup.
  const current = result?.workspaceId === workspaceId ? result : null;
  return {
    connections: current?.connections ?? [],
    state: current?.state ?? "loading",
    retry: () => setAttempt(n => n + 1),
  };
}

// Historical test environments from Phase-0/connectors.csv. Installed versions
// are not returned by /connectors/types. Capability declarations stay generated.
const evidence: Partial<Record<string, { limits: string; driver: string; trial: string }>> = {
  postgres: {
    limits: "Writes are unsupported. Query history requires pg_stat_statements. Profiles show driver timings only. Live schema checks don’t establish table freshness.",
    driver: "psycopg2-binary 2.9.12",
    trial: "A timeout and a simulated disconnect both cancelled a running query on local PostgreSQL 18.6. Remote cancellation remains untested.",
  },
  bigquery: {
    limits: "ILIKE is unsupported in GoogleSQL. This connector doesn’t import key constraints or field descriptions. Project query history requires bigquery.jobs.list. Live metadata doesn’t establish ingestion time.",
    driver: "google-cloud-bigquery 3.41.0",
    trial: "Job cancellation passed with a mock only. The test account lacked project history access.",
  },
  gsheets: {
    limits: "Live updates and private sheets are unsupported. Checks read the loaded snapshot. Its load time can differ from the check time.",
    driver: "duckdb 1.5.2",
    trial: "Local interrupts, corrupt cache handling and partial-sheet checks passed. Cancelling a remote fetch remains untested.",
  },
};

function checkLabel(value: Connection["last_check"]) {
  if (value === null) return "No successful check recorded";
  // A missing field (older server) or malformed ledger timestamp is inconclusive.
  if (typeof value !== "string" || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)$/.test(value)
    || !Number.isFinite(Date.parse(value))) return "Check time unavailable";
  return "Last successful check " + formatTimestampWithOffset(value);
}

export function ConnectorReadiness({ connector, checks }: {
  connector: ConnectorDeclaration;
  checks: ReturnType<typeof useConnectionChecks>;
}) {
  const { type, label, metadata, supportTier } = connector;
  const prior = evidence[type];
  const visible = checks.connections.filter(c => c.conn_type === type);
  return (
    <section aria-label={label + " readiness"} className="aug-fs-sm space-y-2"
      style={{ color: "var(--t2)", overflowWrap: "anywhere" }}>
      <p><strong>{supportTier === "preview" ? "Preview" : supportTier === "core" ? "Core" : "Supported"}</strong>
        {" · "}Column discovery {metadata.columns} · Primary keys {metadata.primary_keys}
        {" · "}Foreign keys {metadata.foreign_keys} · Comments {metadata.comments}</p>
      {prior && <>
        <p>{prior.limits}</p>
        <div role="status">
          {checks.state === "loading" ? "Loading connection checks…"
            : checks.state === "unavailable" ? <>
              Connection checks unavailable.{" "}
              <Button type="button" variant="secondary" size="xs" onClick={checks.retry}>Retry</Button>
            </>
            : visible.length === 0 ? <>No visible {label} connections in this workspace.</>
            : visible.map(c => <p key={c.id}>{c.name} · {checkLabel(c.last_check)}</p>)}
        </div>
        <p>In Catalog, open the connection’s Settings and use Test connection to check column types and a read-only query.
          Later failures leave the last success in place.</p>
        <details>
          <summary className="cursor-pointer">Prior tests · {prior.driver}</summary>
          <p>In the test environment, schema discovery, column types, SQL, charts and SQL after restart passed. {prior.trial}</p>
        </details>
      </>}
    </section>
  );
}
