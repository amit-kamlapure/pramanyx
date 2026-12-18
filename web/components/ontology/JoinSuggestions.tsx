import { useMemo, useState } from "react";
import type { OntologyGraph } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select";

import { assess } from "./JoinEvidence";

export type Link = { target: string; left: string; right: string; relationship: string };
type Route = { steps: Link[]; pivots: number; uncertain: number; expands: number; inferred: number; optional: number };

export function adjacency(graph: OntologyGraph) {
  const edges = new Map<string, Link[]>();
  for (const [relationship, r] of Object.entries(graph.relationships)) {
    if (
      r.via ||
      (r.traversal && r.traversal !== "join") ||
      !r.from_col ||
      !r.to_col ||
      !graph.entities[r.from_entity] ||
      !graph.entities[r.to_entity] ||
      r.from_entity === r.to_entity
    )
      continue;
    function append(source: string, target: string, left: string, right: string) {
      const list = edges.get(source) ?? [];
      list.push({ relationship, target, left, right });
      edges.set(source, list);
    }
    append(r.from_entity, r.to_entity, r.from_col, r.to_col);
    append(r.to_entity, r.from_entity, r.to_col, r.from_col);
  }
  return edges;
}

// Keep the search bounded even on dense metadata graphs. A partial search is labelled in the UI.
function routes(graph: OntologyGraph, edges: ReturnType<typeof adjacency>, path: string[], goal: string, incoming?: string) {
  const found: Route[] = [];
  if (!goal) return { found, limited: false };
  let budget = 12000;
  const visited = new Set(path);
  function walk(from: string, route: Route) {
    for (const step of edges.get(from) ?? []) {
      if (--budget < 0) return;
      if (visited.has(step.target)) continue;
      const rel = graph.relationships[step.relationship];
      const { reason, measured, shape } = assess(graph, from, step);
      if (reason) continue;
      const expands = shape.endsWith(":N");
      // Entering and leaving a parent on the same key relates siblings.
      // A short route through that parent can change the question entirely.
      const shared = (route.steps.at(-1)?.right ?? incoming) === step.left;
      const next = {
        pivots: route.pivots + Number(shared),
        uncertain: route.uncertain + Number(!measured || (rel.value_overlap == null && rel.join_confidence !== "declared")),
        steps: [...route.steps, step],
        expands: route.expands + Number(expands),
        inferred:
          route.inferred + Number(rel.join_confidence === "inferred" || rel.join_confidence === "exact"),
        optional: route.optional + Number(graph.entities[from].properties[step.left]?.is_nullable ||
          (from === rel.from_entity && rel.nullable)),
      };
      if (step.target === goal) found.push(next);
      else if (visited.size < 4) {
        visited.add(step.target);
        walk(step.target, next);
        visited.delete(step.target);
      }
    }
  }
  walk(path[path.length - 1], { steps: [], pivots: 0, uncertain: 0, expands: 0, inferred: 0, optional: 0 });
  found.sort(
    (a, b) =>
      a.pivots - b.pivots ||
      a.uncertain - b.uncertain ||
      a.expands - b.expands ||
      a.inferred - b.inferred ||
      a.optional - b.optional ||
      a.steps.length - b.steps.length ||
      a.steps
        .map((s) => s.relationship)
        .join("|")
        .localeCompare(b.steps.map((s) => s.relationship).join("|")),
  );
  return { found, limited: budget < 0 };
}

export function JoinSuggestions({
  graph,
  edges,
  path,
  incoming,
  apply,
}: {
  graph: OntologyGraph;
  edges: ReturnType<typeof adjacency>;
  path: string[];
  incoming?: string;
  apply: (links: Link[]) => void;
}) {
  const [goal, setGoal] = useState("");
  const { found, limited } = useMemo(() => routes(graph, edges, path, goal, incoming), [graph, edges, path, goal, incoming]);
  const from = path[path.length - 1];
  const excluded = (edges.get(from) ?? []).filter(s => s.target === goal)
    .map(s => assess(graph, from, s).reason).filter(Boolean);
  return (
    <section aria-label="Find a join path" className="grid gap-2">
      <label className="grid gap-1">
        Find a path to
        <SelectField
          aria-label="Destination entity"
          value={goal || "__none"}
          onChange={(e) => setGoal(e.target.value === "__none" ? "" : e.target.value)}
        >
          <option value="__none">Choose a destination…</option>
          {Object.keys(graph.entities)
            .filter((n) => !path.includes(n))
            .sort()
            .map((n) => (
              <option key={n} value={n}>
                {n}
              </option>
            ))}
        </SelectField>
      </label>
      {goal && (
        <div role="status" className="grid gap-2">
          {limited && <p>Search limit reached. Choose an intermediate step to narrow the search.</p>}
          {!found.length && (
            <p>No key-backed path within four joins. Try other keys under Join from {from}.</p>
          )}
          {!!excluded.length && (
            <p style={{ color: "var(--t2)" }}>
              Set aside {excluded.length} direct {excluded.length === 1 ? "join" : "joins"} · {Array.from(new Set(excluded)).join(" · ")}.
              Review under Join from {from}.
            </p>
          )}
          {found.length > 1 && (
            <p style={{ color: "var(--t2)" }}>
              Multiple paths · Showing {Math.min(3, found.length)} of {found.length}. Check which records you mean.
              Paths through shared keys rank lower, then paths with missing evidence or fanout.
            </p>
          )}
          <div
            className="grid gap-3"
            style={{ gridTemplateColumns: "repeat(auto-fit,minmax(min(100%,220px),1fr))" }}
          >
            {found.slice(0, 3).map((r, i) => (
              <div
                key={JSON.stringify(r.steps)}
                className="flex flex-col gap-2 p-3"
                style={{ border: "1px solid var(--b1)", borderRadius: "var(--r2)", overflowWrap: "anywhere" }}
              >
                <strong>{[from, ...r.steps.map((s) => s.target)].join(" → ")}</strong>
                {r.steps.map((s, j) => (
                  <span key={s.relationship} style={{ color: "var(--t2)" }}>
                    {j + 1} · {s.left} = {s.right}
                    <span className="block aug-fs-xs">{assess(graph, j ? r.steps[j-1].target : from, s).summary}</span>
                  </span>
                ))}
                {!!r.expands && (
                  <span style={{ color: "var(--amb4)" }}>One source row may match several rows.</span>
                )}
                {!!r.inferred && <span>Check inferred or name-based keys.</span>}
                {!!r.optional && <span>Null keys may drop rows.</span>}
                {r.steps.map((s, j) => {
                  const pivot = j ? r.steps[j-1].target : from;
                  return s.left === (j ? r.steps[j-1].right : incoming) ? (
                    <span key={pivot} style={{ color: "var(--amb4)" }}>
                      May include other records sharing the same {pivot}.{s.left}.
                    </span>
                  ) : null;
                })}
                <Button className="mt-auto" variant="outline" size="sm" onClick={() => apply(r.steps)}>
                  {found.length === 1 ? "Use path" : "Use path " + (i + 1)}
                </Button>
              </div>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}
