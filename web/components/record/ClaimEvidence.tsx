"use client";

import { Button } from "@/components/ui/button";
import { showRunFindings } from "@/lib/evidenceRun";
import { withUniqueKeys } from "@/lib/listKeys";
import { requestTab } from "@/lib/navigate";
import { whoLabel, type Claim } from "@/lib/record";

const WARRANT_WORDS: Record<string, string> = {
  run: "a run measured it",
  document: "a document states it",
  attestation: "a person attested it",
  claim: "it rests on another claim",
  meeting: "meeting notes",
  conversation: "conversation",
  query_history: "query history",
};

function SourceLink({ source, document }: { source: string; document: boolean }) {
  if (/^https?:\/\//i.test(source)) {
    return <a href={source} target="_blank" rel="noopener noreferrer">{document ? "Open document" : "Open source"}</a>;
  }
  // Uploads and compiled schema documents have previews. Other locators (e.g. thread:…) are references.
  if (document && (/^[a-f0-9]{32}$/i.test(source) || source.startsWith("doctree::"))) {
    return <a href={`/?tab=documents&doc=${encodeURIComponent(source)}`}>Open document</a>;
  }
  return <span>{source}</span>;
}

/** Read exactly the cited version. The run's Evidence register shows its current findings. */
export function ClaimEvidence({ claim, onOpenClaim, onOpenRun, onOpenReceipt }: {
  claim: Claim;
  onOpenClaim: (id: string) => void;
  onOpenRun?: (id: string) => void;
  onOpenReceipt?: (ref: string) => void;
}) {
  // A finding's run warrant names the receipt. The analysis itself has its own id.
  const extra = claim.extra ?? {};
  const run = [extra.investigation_id, extra.run].find((v): v is string => typeof v === "string" && !!v);
  const question = typeof extra.question === "string" ? extra.question : "";
  const conn = claim.about.kind === "connection" ? claim.about.key : undefined;
  const openRun = onOpenRun ?? ((id: string) => requestTab("chat", { run: id }));
  const receipt = onOpenReceipt ?? ((ref: string) => window.open(`/receipt/${encodeURIComponent(ref)}`, "_blank", "noopener"));
  const warrants = claim.warrants ?? [];
  return (
    <div style={{ overflowWrap: "anywhere" }}>
      {run && (
        <div className="aug-item-foot aug-fs-sm">
          <Button size="xs" variant="ghost" onClick={() => openRun(run)}>Open the run</Button>
          {extra.receipt_kind !== "chat_answer" && (
            <Button size="xs" variant="ghost" onClick={() => showRunFindings(run, question, conn)}
              title="See the current findings and supporting queries from this run">Run evidence</Button>
          )}
        </div>
      )}
      {!warrants.length && (
        <p className="aug-fs-ui aug-absent">{claim.tier === "said"
          ? "It was said, and nothing measured it: no run, document or attestation stands behind it."
          : "No warrant is recorded on this version."}</p>
      )}
      {withUniqueKeys(warrants, w => `${w.kind}:${w.ref}`).map(([key, w]) => (
        <div className="aug-item" key={key}>
          <div className="aug-fs-ui" style={{ color: "var(--t1)" }}>{w.detail || WARRANT_WORDS[w.kind] || w.kind}</div>
          {w.excerpt && <q className="aug-fs-ui">{w.excerpt}</q>}
          <div className="aug-item-foot aug-fs-sm">
            {w.detail && <span>{WARRANT_WORDS[w.kind] ?? w.kind}</span>}
            {w.kind === "attestation" && w.ref && <span>by {whoLabel(w.ref)}</span>}
            {w.ref && ["document", "conversation", "meeting"].includes(w.kind) &&
              <SourceLink source={w.ref} document={w.kind === "document"} />}
            {w.reproducible === false && <span>cannot be re-run: {w.why_not || "no reason recorded"}</span>}
            {w.kind === "run" && w.ref && !run && <Button size="xs" variant="ghost" onClick={() => openRun(w.ref)}>Open the run</Button>}
            {w.kind === "run" && w.ref && <Button size="xs" variant="ghost" onClick={() => receipt(w.ref)}>Its receipt</Button>}
            {w.kind === "claim" && w.ref && <Button size="xs" variant="ghost" onClick={() => onOpenClaim(w.ref)}>Open that claim</Button>}
          </div>
        </div>
      ))}
    </div>
  );
}
