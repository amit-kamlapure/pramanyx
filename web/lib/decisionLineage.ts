import { getApiBase } from "./config";

export type LineageEdge = {
  source: string;
  target: string;
  relation: string;
  status: "verified" | "inferred" | "missing";
};

type Walk = { edges: LineageEdge[]; truncated: boolean };
export type DecisionTrace = Walk & { root: string; saved: boolean };
export type ColumnTrace = Walk & { withheld: boolean };

async function read<T>(id: string, suffix: string, method = "GET"): Promise<T> {
  const url = `${getApiBase()}/record/decisions/${encodeURIComponent(id)}/lineage${suffix}`;
  const response = await fetch(url, { method, cache: "no-store" });
  if (!response.ok) throw new Error("Lineage unavailable");
  return response.json();
}

export const decisionTrace = (id: string, save = false) =>
  read<DecisionTrace>(id, "", save ? "POST" : "GET");

export const columnRecipients = (id: string, column: string) =>
  read<ColumnTrace>(id, "/recipients?" + new URLSearchParams({ column }));
