import { type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import type { BriefingEdition, EditionBlock } from "@/lib/api";
import { spanWords, utcDayWords } from "@/lib/format";
import { parseCited } from "@/lib/briefingEdition";
import type { Recipe } from "@/lib/reportElement";
import { KeyFigures, readings } from "./KeyFigures";

export type BriefRecipe = Extract<Recipe, {kind:"brief"}>;
export function editionTitle({period}: BriefingEdition) {
  const name = ({day:"Daily",week:"Weekly",month:"Monthly",year:"Yearly"} as Record<string,string>)[period.period];
  return (name || period.label) + " briefing";
}

// Same displays for a standalone Apps report and a host that already read this edition.
export function EditionReport({edition, recipe, blocks, render, openRange}: {
  edition: BriefingEdition;
  recipe: BriefRecipe;
  blocks: EditionBlock[];
  render: (blocks: EditionBlock[]) => ReactNode;
  openRange?: (start:string, last:string) => void;
}) {
  const {period, continuity} = edition;
  const daily = period.period === "day";
  if (recipe.view === "metrics" || recipe.view === "targets")
    return <KeyFigures edition={edition} only={recipe.view}/>;
  if (recipe.item === ":dateline") {
    const {figures, comparable} = readings(edition);
    return <header data-testid="edition-dateline" className="flex flex-wrap items-baseline gap-x-4 gap-y-1 pb-2" style={{borderBottom:"1px solid var(--divide)"}}>
      <strong className="aug-fs-h2">{editionTitle(edition)}</strong>
      {period.as_of && <span>{utcDayWords(period.as_of)} {period.as_of.slice(0,4)}</span>}
      <span className="aug-fs-sm ml-auto" style={{color:"var(--t2)"}}>
        {edition.guide?.state === "draft" && "Draft guide · "}
        {daily ? utcDayWords(period.start) : spanWords(period.start, period.last_day)}
        {figures.some(comparable) && (daily ? " vs " + utcDayWords(period.previous_start) : " vs " + period.compared_with)}
      </span>
      {period.compare_withheld && <span className="aug-fs-sm w-full">{period.compare_withheld}</span>}
    </header>;
  }
  if (recipe.item === ":history") {
    const excerpt = (text: string) => parseCited(text).map(run => run.text).join("");
    if (!continuity || continuity.unavailable) return <p role="status">Earlier reporting was unavailable for this edition.</p>;
    return <section aria-label="Earlier reporting">
      <h3 className="aug-fs-h2">Earlier reporting</h3>
      <p className="aug-fs-sm" style={{color:"var(--t2)"}}>
        {daily ? "Previous day" : continuity.covered_days + " of " + continuity.days + " days covered"} · {continuity.issues?.length} of {continuity.available} available reports informed this edition. Figures are measured directly for this period.
      </p>
      <div className="grid gap-3 mt-3" style={{gridTemplateColumns:"repeat(auto-fit,minmax(min(100%,280px),1fr))"}}>
        {continuity.issues?.map(i => <article key={i.period + i.start} className="pt-2" style={{borderTop:"1px solid var(--divide)"}}>
          <strong>{i.previous ? "Previous " + i.period + " · " : ""}{spanWords(i.start,i.last_day)}</strong>
          <p>{excerpt(i.headline)}</p>
          {i.proposal && <p className="aug-fs-sm">Proposed then · {excerpt(i.proposal)}</p>}
          {i.preset === "custom" && openRange && <Button size="xs" variant="ghost"
            onClick={() => openRange(i.start, i.last_day)}>Open earlier edition</Button>}
        </article>)}
      </div>
    </section>;
  }
  return render(blocks);
}
