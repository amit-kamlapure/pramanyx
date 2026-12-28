"use client";

import { Loading } from "@/components/ui/states";
import { createContext, useContext, lazy, Suspense, type ReactNode } from "react";
import { useExperience } from "@/lib/profiles";
import { reportConfig, sameSource } from "@/lib/reportElement";
import { portableReport } from "@/lib/dashboards/catalog";
import { usePublication } from "./PublishedVisuals";
import { PortableReport } from "./PortableReport";
import { EditionReport, type BriefRecipe } from "./EditionReport";
import type { BriefingEdition, EditionBlock } from "@/lib/api";

// The host has already read and authorised a snapshot. Resolve it once for all its modules.
export const ReportSnapshot = createContext<{
  edition: BriefingEdition;
  reports: BriefRecipe[];
  renderBlocks: (blocks: EditionBlock[]) => ReactNode;
  openRange?: (start: string, last: string) => void;
} | null>(null);

export type ReportProps = { connectionId: string; schema?: string; report?: unknown; label: string };

export function useReport({ connectionId, report }: ReportProps) {
  const { ready, workspace, allows, signedIn, canAnalyze, scope } = useExperience();
  const publication = usePublication();
  const snapshot = useContext(ReportSnapshot);
  const portableScope = ready && signedIn && canAnalyze && workspace && connectionId && allows("dashboards")
    && !publication && !snapshot ? scope : undefined;
  const portable = portableScope ? portableReport.safeParse(report).data : undefined;
  const parsed = reportConfig.safeParse(report);
  const r = parsed.data;
  const available = r && r.connection === connectionId && r.workspace === workspace &&
    (r.kind === "story" || (r.kind === "brief" && allows("intelligence")) ||
      (r.kind === "answer" && allows("conversations")));
  return { ready, workspace, snapshot, recipe: available ? r : undefined, portableScope,
    portable: portable && portable.connection === connectionId && portable.workspace === workspace ? portable : undefined };
}

const ElementView = lazy(() => import("@/components/elements/ElementView").then(m=>({default:m.ElementView})));

export function ReportContent(props: ReportProps) {
  const { ready, recipe, portable, portableScope, snapshot } = useReport(props);
  if (!ready) return <Loading what="report" />;
  if (portable) return <PortableReport key={JSON.stringify([portableScope, portable])} report={portable} />;
  if (!recipe) return <p>This report is unavailable in your workspace.</p>;
  if (snapshot && recipe.kind==="brief") {
    const {edition, reports, renderBlocks, openRange} = snapshot;
    if (!reports.some(r=>r.stamp===recipe.stamp && r.view===recipe.view && sameSource(r,recipe)))
      return <p>This report does not belong to the selected edition.</p>;
    const blocks = (edition.blocks ?? []).filter(b=>b.id===recipe.item && b.type!=="decision");
    return <EditionReport edition={edition} recipe={recipe} blocks={blocks} render={renderBlocks} openRange={openRange}/>;
  }
  return <div className="min-w-0 overflow-auto">
    <Suspense fallback="Reading report…"><ElementView recipe={recipe} title={props.label} /></Suspense>
  </div>;
}
