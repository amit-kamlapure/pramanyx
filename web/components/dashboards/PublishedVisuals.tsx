"use client";

import { createContext, useContext } from "react";
import type { DashboardCard } from "@/lib/api";
import { getApiBase } from "@/lib/config";
import type { ComponentName, DashboardQueryDef } from "@/lib/dashboards/catalog";

type Reader = { reader: string; scope: string };
export function accessOf(value: object): Reader | undefined {
  return (value as { reader_access?: Reader }).reader_access;
}

type Read = <T>(load: () => Promise<T>) => Promise<T>;
const direct: Read = load => load();
export type Publication = {
  reader: string;
  scope: string;
  version: number;
  card: NonNullable<DashboardCard["publication"]>;
  check: () => Promise<void>;
  read: Read;
};

/** A single open publication. Simultaneous cells share one audience lookup.
 * A later completion must never join a check that began before its result. */
export function openPublication(card: Publication["card"], access: Reader,
  current: () => Promise<boolean>, withdrawn: () => void): Publication {
  let pending: Promise<void> | undefined;
  let closed = false;
  const check = () => {
    pending ??= Promise.resolve().then(async () => {
      pending = undefined;
      const allowed = !closed && await current().catch(() => false);
      if (!allowed || closed) {
        if (!closed) { closed = true; withdrawn(); }
        throw new Error("This publication or your access changed. Reopen the app.");
      }
    });
    return pending;
  };
  const read: Read = async load => {
    await check();
    try { return await load(); }
    finally { await check(); }
  };
  return { reader: access.reader, scope: access.scope, version: card.version, card, read, check };
}

export const PublicationContext = createContext<Publication | null>(null);
export const usePublication = () => useContext(PublicationContext);
export const usePublishedRead = () => usePublication()?.read ?? direct;

export function publishedPieceUrl({ card }: Publication, kind: "questions" | "images", id: string, first?: string) {
  const params = new URLSearchParams({ connection_id: card.connection, owner: card.owner,
    dashboard_id: card.dashboard, version: String(card.version) });
  if (first) params.set("first", first);
  return `${getApiBase()}/dashboards/${kind}/${encodeURIComponent(id)}?${params}`;
}

type Piece = { type: string; props: Record<string, unknown> };

export function VisualSource({ source }: { source: string }) {
  const publication = usePublication();
  if (!publication) return null;
  const live = source.startsWith("Live");
  const reader = `${publication.reader} · v${publication.version}`;
  const label = `${source} · ${live ? "" : "Viewed by "}${reader}`;
  return <div className="aug-fs-xs" data-testid="visual-source" title={live ? `${source} · Runs as ${reader}` : label}
    style={{ color: "var(--t2)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", padding: "2px 4px" }}>
    {label}
  </div>;
}

/** Identify the data source separately from the fixed version of the layout. */
export function visualSource(type: ComponentName, props: Record<string, unknown>,
  queries?: Record<string, DashboardQueryDef> | null, elements?: Record<string, Piece>): string {
  switch (type) {
    case "Note": case "Image": return "Fixed at publication";
    case "Question": return "Latest saved answer · No rerun";
    case "CustomApp": return "Live reads in published app";
    case "AddRow": return "Live sheet records";
    case "ChooseOne": return "Live object choices";
    case "ReportView": {
      const report = props.report as { kind?: string; source?: string; view?: string } | undefined;
      if (report?.kind === "portable") return "Private metric · Withheld";
      if (report?.kind === "story") return "Fixed at publication";
      if (report?.kind === "answer") return "Saved answer · No rerun";
      if (report?.kind !== "brief") return "Report unavailable";
      return report.source || report.view === "metrics" || report.view === "targets"
        ? "Latest saved edition" : "Fixed edition";
    }
    case "QueryView": case "ScenarioCompare": {
      const view = type === "QueryView" ? props : elements?.[String(props.view)]?.props;
      const query = queries?.[String(view?.query)];
      return query?.op === "metric" && query.args.worker_receipt ? "Fixed sample" : "Live query";
    }
    case "MetricsLedger": return "Live metrics and saved readings";
    case "GlobalFilter": return "Live filter";
    case "Card": case "ObjectTable": case "ObjectDetail": case "ObjectFigure": case "ObjectChart":
    case "ObjectBreakdown": case "MetricBreakdown": case "ObjectList": case "ObjectMap":
    case "ObjectTimeline": case "ObjectSearch": case "ProcessBoard": return "Live data";
    default: return "";
  }
}
