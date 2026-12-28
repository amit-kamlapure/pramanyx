"use client";

import { useState } from "react";
import type { QueryDraft } from "@/components/charts/queryEditorModel";
import { Button } from "@/components/ui/button";
import { startQueryDashboard, type SavedQuery } from "@/lib/api";
import { dashboardValue, MAX_LABEL, MAX_VALUES, WIRE_NAME } from "@/lib/dashboards/catalog";
import { askToOpenDashboard } from "@/lib/dashboards/start";

/** Use the values from the finished run, even if a widget has since changed. */
export function dashboardDefaults(params: Record<string, unknown>, defs: SavedQuery["param_defs"]) {
  if (Object.keys(params).length > MAX_VALUES) throw new Error(`Use at most ${MAX_VALUES} parameters.`);
  return Object.fromEntries(Object.entries(params).map(([name, value]) => {
    const def = defs?.[name] as { label?: string; widget?: string } | undefined;
    const kind = Array.isArray(value) ? "list" : typeof value === "boolean" ? "yesno"
      : typeof value === "number" ? "number" : def?.widget === "date" ? "date" : "text";
    const label = (def?.label?.trim() || name[0]?.toUpperCase() + name.slice(1).replaceAll("_", " ")).slice(0, MAX_LABEL);
    const parsed = dashboardValue.safeParse({ label, kind, value, from: { by: "reader" } });
    if (!WIRE_NAME.test(name) || !parsed.success || value == null || value === "")
      throw new Error(`Check the name and value of :${name} before creating a dashboard.`);
    return [name, { ...parsed.data, value: parsed.data.value }] as const;
  }));
}

export function SavedChartAction({ source, draft, params, filtered, truncated }: {
  source: SavedQuery; draft: QueryDraft | null; params: Record<string, unknown>; filtered: boolean; truncated: boolean;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [href, setHref] = useState("");
  async function create() {
    if (busy) return;
    setError("");
    setBusy(true);
    try {
      if (filtered) throw new Error("Move grid filters into the saved SQL and run it again.");
      if (truncated) throw new Error("Run the complete result or add an explicit limit to the saved SQL.");
      if (!draft || draft.shown.as === "table" || (draft.viz.transform && draft.viz.transform !== "none"))
        throw new Error("Choose a chart without a display transform, or calculate it in SQL.");
      const values = dashboardDefaults(params, source.param_defs);
      const id = await startQueryDashboard(source.connection_id, {
        title: source.name, sql: source.sql, query_ref: source.id, shown: draft.shown, viz: { ...draft.viz }, values,
      });
      askToOpenDashboard(source.connection_id, id);
      const url = new URL("/", window.location.href);
      url.search = new URLSearchParams({ tab: "intelligence", layer: "dashboards", conn: source.connection_id, dashboard: id }).toString();
      const workspace = new URLSearchParams(window.location.search).get("workspace_id");
      if (workspace) url.searchParams.set("workspace_id", workspace);
      setHref(url.href);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create this dashboard.");
    } finally { setBusy(false); }
  }
  return (
    <div className="aug-fs-sm" style={{ display: "flex", alignItems: "center", gap: 8, paddingRight: 32, flexWrap: "wrap" }}>
      {href ? <a href={href} target="_blank" rel="noopener noreferrer">Open private dashboard ↗</a> :
        <Button size="xs" variant="outline" disabled={busy} onClick={create}
          title="Create a private draft using this chart and the last run’s parameters as reader defaults">
          {busy ? "Creating…" : "Create dashboard"}
        </Button>}
      {error && <span role="alert" style={{ color: "var(--red4)" }}>{error}</span>}
    </div>
  );
}
