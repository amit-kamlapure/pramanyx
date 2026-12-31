"use client";

import { useState } from "react";
import { AnswerChartCard } from "@/components/answer/AnswerChartCard";
import { comparisonData, type ComparisonStory } from "@/components/charts/vega/comparisonStory";
import { Button } from "@/components/ui/button";

export function ComparisonFigure({ story, findingId }: { story: ComparisonStory; findingId: string }) {
  const [selected, select] = useState("");
  const measure = story.measures.find(m => m.id === selected) ?? story.measures[0];

  return (
    <section aria-label={story.title} style={{ minWidth: 0, paddingBlock: 6 }}>
      <div className="aug-text-ui font-semibold">{story.title}</div>
      {story.measures.length > 1 && (
        <div role="group" aria-label="Measure" className="flex flex-wrap gap-1.5 mt-2">
          {story.measures.map(m => (
            <Button key={m.id} size="xs" variant={m === measure ? "default" : "secondary"} aria-pressed={m === measure}
                    onClick={() => select(m.id)}>{m.title}</Button>
          ))}
        </div>
      )}
      <div style={{ overflowX: "auto" }}>
        <div style={{ minWidth: 340 }}>
          <AnswerChartCard target={findingId} key={measure.id} title={measure.title} {...comparisonData(story, measure)}
            custom={!story.bridge && measure.unit === "pp" ? { yTitle: measure.title.replace(/ · pp$/, " (pp)") } : undefined}
            defaultShowLabels />
        </div>
      </div>
      {story.bridge && <p className="aug-text-ui">Net change <strong>{measure.points.at(-1)?.display}</strong></p>}
      {measure.omitted?.length ? <p className="aug-text-xs text-zinc-400">
        {measure.omitted.join(", ")} · No comparable value
      </p> : null}
      <span aria-live="polite" className="sr-only">
        {measure.title} · {measure.points.map(p => p.label + " " + p.display).join(", ")}
      </span>
    </section>
  );
}
