"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { requestTab } from "@/lib/navigate";
import { useExperience } from "@/lib/profiles";
import { useVisiblePoll } from "@/lib/useVisiblePoll";
import { WorkspaceIssue } from "./WorkspaceIssue";
import { BriefingEdition } from "./BriefingEdition";
import { workspaceSources, type BriefingConnection, type WorkspaceSources } from "./workspaceSources";

type Props = {
  connections: BriefingConnection[];
  workspaceId?: string;
  onDeepAnalysis: (question: string, connection: string) => void;
};

export function WorkspaceBriefing(props: Props) {
  const { ready, allows, scope, profile } = useExperience();
  if (!ready || !allows("intelligence")) return null;
  // Revoke the previous sources synchronously on identity or membership changes.
  // The shell recreates the connections array on every render.
  const identity = JSON.stringify([scope, profile.briefing_group, props.workspaceId, props.connections.map(c => [c.id, c.name])]);
  return <CatalogBriefing key={identity} {...props} />;
}

function CatalogBriefing({ connections, workspaceId, onDeepAnalysis }: Props) {
  const { allows } = useExperience();
  const [catalog, setCatalog] = useState<WorkspaceSources>();
  const members = useRef(connections);
  const generation = useRef({ currentRead: 0 });
  function refresh() {
    const ticket = ++generation.current.currentRead;
    void workspaceSources(members.current).then(next => {
      if (ticket === generation.current.currentRead) setCatalog(previous =>
        JSON.stringify(previous) === JSON.stringify(next) ? previous : next);
    });
  }
  useEffect(() => {
    const reads = generation.current;
    refresh();
    return () => { reads.currentRead++; };
  }, []);
  useVisiblePoll(refresh, 60_000);

  if (!catalog) return <EmptyState icon="brief" title="Checking workspace sources…" />;
  const { sources, unavailable } = catalog;
  const warning = unavailable.length > 0 && (
    <div role="status" style={{ padding: "8px 16px" }}>
      Couldn’t check Catalog for {unavailable.join(", ")}.{" "}
      <Button size="xs" variant="secondary" onClick={refresh}>Retry</Button>
    </div>
  );
  if (!sources.length) return (
    <EmptyState icon="brief" title={warning ? "Workspace sources unavailable" : "No sources enabled for Briefing"}>
      {warning || <>Turn on Analysis for a schema in Catalog and enable Briefing for its connection.{" "}
        {allows("catalog") && <Button size="sm" variant="secondary" onClick={() => requestTab("catalog")}>Open Catalog</Button>}
      </>}
    </EmptyState>
  );
  const source = sources[0];
  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%", minHeight: 0 }}>
      {warning}
      <div style={{ flex: 1, minHeight: 0 }}>
        {sources.length > 1
          ? <WorkspaceIssue sources={sources} workspaceId={workspaceId} onDeepAnalysis={onDeepAnalysis} />
          : <BriefingEdition workspaceWide connectionId={source.connectionId} schema={source.schema} workspaceId={workspaceId}
          onDeepAnalysis={q => onDeepAnalysis(q, source.connectionId)} />}
      </div>
    </div>
  );
}
