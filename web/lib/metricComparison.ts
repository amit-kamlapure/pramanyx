import type { Metric, MetricQueryResult } from "./api";
import { getApiBase } from "./config";
import { ALL, homeOf, sameDataset } from "./semanticMetrics";

export type Bound = MetricQueryResult & { semantic_plan: NonNullable<MetricQueryResult["semantic_plan"]> };
type Read = { total: Bound; groups?: Bound };
export type ComparisonResult = {
  consistency: "postgres_repeatable_read" | "duckdb_transaction" | "unverified";
  reads: [Read, Read];
};

function revision(data: Bound) {
  const { definition_digest, connection_id, schema, dependencies, policy } = data.semantic_plan;
  return JSON.stringify([definition_digest, connection_id, schema, dependencies, policy]);
}

function validate(data: Bound | undefined, metric: Metric, dimension: string) {
  const plan = data?.semantic_plan;
  const scope = homeOf(metric);
  if (!data || !plan || !metric.definition_digest || plan.definition_digest !== metric.definition_digest ||
      plan.metric !== metric.name || data.metric !== metric.name || plan.connection_id !== metric.connection ||
      (scope !== ALL && !sameDataset(scope, plan.schema))) {
    throw new Error("The approved definition changed or could not be verified. Refresh Metrics and compare again.");
  }
  const width = dimension ? 2 : 1;
  if (data.columns.length !== width || (!dimension && data.rows.length !== 1) ||
      data.rows.some(row => row.length !== width) || data.by.length !== width - 1 ||
      (dimension && data.by[0] !== dimension)) {
    throw new Error("This measure returned an unexpected result shape. Check it under Grouped.");
  }
  if (data.rows.length > 200) throw new Error("Over 200 groups. Choose a smaller breakdown or compare totals.");
}

export async function compareMetrics(left: Metric, right: Metric, by: string): Promise<ComparisonResult> {
  const scope = homeOf(left);
  const response = await fetch(`${getApiBase()}/metrics/compare`, {
    method: "POST", cache: "no-store", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      conn_id: left.connection, schema_name: scope === ALL ? null : scope, dimension: by || null,
      metrics: [left, right].map(({ name, definition_digest }) => ({ name, definition_digest })),
    }),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new Error(typeof data?.detail === "string" ? data.detail : "Could not compare these metrics.");
  if (!["postgres_repeatable_read", "duckdb_transaction", "unverified"].includes(data?.consistency) ||
      !Array.isArray(data.reads) || data.reads.length !== 2) {
    throw new Error("Source consistency could not be checked. Compare again.");
  }
  const pair: ComparisonResult = data;
  pair.reads.forEach(({ total, groups }, index) => {
    const metric = index ? right : left;
    validate(total, metric, "");
    if (by) validate(groups, metric, by);
    if (groups && (!by || revision(groups) !== revision(total))) {
      throw new Error("Access or definitions changed between reads. Compare again.");
    }
  });
  const [a, b] = pair.reads.map(r => r.total.semantic_plan);
  if (a.schema !== b.schema || a.policy !== b.policy) throw new Error("The two results have different access or dataset scopes.");
  return pair;
}
