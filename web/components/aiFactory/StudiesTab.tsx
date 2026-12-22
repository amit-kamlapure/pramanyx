"use client";

import { useEffect, useState } from "react";
import { Card, MUTED, ROW } from "@/components/clarity/kit";
import { Button } from "@/components/ui/button";
import { formatTimestamp } from "@/lib/format";
import { useExperience } from "@/lib/profiles";

import { requestStudy, StudyForm, StudyResult, type Study } from "./StudyForm";

export function StudiesTab() {
  const { workspace } = useExperience();
  return <Studies key={workspace} />;
}

function Studies() {
  const [kind, setKind] = useState<"forecast" | "prompts" | "recent">("forecast");
  const [index, setIndex] = useState<{ id: string; created_at: string }[]>();
  const [study, setStudy] = useState<Study>();
  const [error, setError] = useState("");
  const [id, setId] = useState("");
  useEffect(() => {
    if (kind !== "recent") return;
    let live = true;
    setError(""); setStudy(undefined);
    if (!id) requestStudy<typeof index>("").then(items => { if (live) setIndex(items); })
      .catch(e => { if (live) setError(String(e)); });
    else requestStudy<Study>("/" + encodeURIComponent(id)).then(value => { if (live) setStudy(value); })
      .catch(e => { if (live) setError(String(e)); });
    return () => { live = false; };
  }, [kind, id]);
  return <Card label="Private experiments" right="Validation only">
    <div style={{ ...ROW, marginBottom: 16 }}>
      {(["forecast", "prompts", "recent"] as const).map((mode, i) =>
        <Button key={mode} size="sm" variant={kind === mode ? "default" : "secondary"}
          aria-pressed={kind === mode} onClick={() => { setKind(mode); setId(""); }}>
          {["Forecast", "Prompt comparison", "Study history"][i]}
        </Button>)}
    </div>
    {kind !== "recent" ? <StudyForm key={kind} kind={kind} /> : <>
      {error && <span role="alert">{error}</span>}
      <div style={{ ...ROW, marginBottom: 16 }}>
        {index?.map(s => <Button key={s.id} variant="secondary" size="xs" aria-pressed={s.id === id}
          onClick={() => setId(s.id)}>{formatTimestamp(s.created_at)} · {s.id.slice(-8)}</Button>)}
        {!error && !index?.length && <span style={MUTED}>{index ? "No studies in this scope." : "Reading studies…"}</span>}
      </div>
      {study && <StudyResult study={study} />}
    </>}
  </Card>;
}
