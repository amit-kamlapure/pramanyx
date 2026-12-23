"use client";

import { useState } from "react";
import { Gate, useLoad } from "@/components/record/kit";
import { Button } from "@/components/ui/button";
import { formatTimestamp } from "@/lib/format";
import { preferenceSummary, resolvePreference } from "@/lib/record";

export function PreferenceSummary({ changed }: { changed: (message: string) => void }) {
  const summary = useLoad(preferenceSummary, []);
  const [pending, setPending] = useState(false);
  const [problem, setProblem] = useState("");
  async function resolve(id: string, revision: string) {
    setPending(true); setProblem("");
    try {
      await resolvePreference(id, revision);
      changed("Preference resolved. Other readings are in your history.");
    } catch (e) { setProblem(e instanceof Error ? e.message : String(e)); }
    finally { setPending(false); summary.reload(); }
  }
  return <div data-testid="preference-summary" className="aug-fs-sm" style={{ display: "grid", gap: 6 }}>
    <strong>Suggested summary</strong>
    <div>Only active preferences are quoted. Use “Topic = value” to compare readings of the same topic.</div>
    <Gate load={summary} what="preference summary">{data => <>
      {!data.claims.length && <div>No active preferences.</div>}
      {data.claims.map(group => <div key={group.revision} className="aug-item" style={{ overflowWrap: "anywhere" }}>
        {group.conflict ? <>
          <strong>{group.topic} · Conflicting evidence</strong>
          <div>Omitted from the summary. Keep one reading to retire the others from future answers.</div>
        </> : <strong>{group.claim}</strong>}
        {group.sources.map(s => <div key={s.id} style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 8 }}>
          {group.conflict && <span>{s.text}</span>}
          <span>Source {s.id} · {formatTimestamp(s.at)}</span>
          {group.conflict && <Button size="xs" variant="outline" disabled={pending || summary.loading}
            onClick={() => resolve(s.id, group.revision)}>Keep this reading</Button>}
        </div>)}
      </div>)}
    </>}</Gate>
    {problem && <div role="alert">{problem}</div>}
  </div>;
}
