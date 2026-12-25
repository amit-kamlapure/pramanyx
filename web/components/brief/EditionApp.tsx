import { useMemo, type ReactNode } from "react";
import type { BriefingEdition, EditionBlock, EditionStoryline } from "@/lib/api";
import type { DashboardSpec } from "@/lib/dashboards/edit";
import { MAX_LABEL } from "@/lib/dashboards/catalog";
import { ComposedDashboard } from "@/components/dashboards/ComposedDashboard";
import { editionTitle, type BriefRecipe } from "@/components/dashboards/EditionReport";
import { ReportSnapshot } from "@/components/dashboards/ReportContent";
import { briefChoices } from "@/components/elements/sources";
import { Button } from "@/components/ui/button";

type Scope = Parameters<typeof briefChoices>[1];

// Use the same source picker as Apps. Neither model prose nor result rows go into the spec.
export function editionSpec(edition: BriefingEdition, scope: Scope): DashboardSpec {
  const title = editionTitle(edition);
  const elements: DashboardSpec["elements"] = {
    app: {type:"Cockpit", props:{title}, children:["overview"]},
    overview: {type:"Section", props:{title, columns:1}, children:[]},
  };
  const blocks = edition.blocks ?? [];
  // Legacy responses can omit the write stamp. An in-memory report still needs
  // a key. Such a recipe cannot be re-opened as a saved, versioned story.
  const choices = briefChoices(edition.generated_at ? edition : {...edition,generated_at:edition.period.key}, scope);
  function add(item:string, view:BriefRecipe["view"]="original", section="overview") {
    const choice = choices.find(({recipe:r})=> r.kind==="brief" && r.item===item && r.view===view && !r.source);
    if (!choice) return;
    if (!elements[section]) {
      elements[section] = {type:"Section", props:{title:section==="analysis"?"Behind the numbers":title, columns:1}, children:[]};
      elements.app.children.push(section);
    }
    const id = section + "_" + elements[section].children.length;
    elements[section].children.push(id);
    const label = choice.name.trim().slice(0,MAX_LABEL) || "Report";
    elements[id] = {type:"ReportView", props:{label, report:choice.recipe, size:"full"}, children:[]};
  }
  add(":dateline");
  for (const b of blocks) if (b.type==="lead") add(b.id);
  add("metrics","metrics");
  add("targets","targets");
  for (const b of blocks) if (b.type!=="decision" && b.type!=="lead") add(b.id,"original","analysis");
  add(":history","original","history");
  return {root:"app", elements};
}

export function EditionApp({edition, scope, blocks, draw, stories, onStory, followThrough, openRange}: {
  edition: BriefingEdition;
  scope: Scope;
  blocks: EditionBlock[];
  draw: (blocks: EditionBlock[], actions?: ReactNode) => ReactNode;
  stories: EditionStoryline[];
  followThrough: ReactNode;
  onStory: (id: string) => void;
  openRange?: (start:string, last:string) => void;
}) {
  const spec = useMemo(()=>editionSpec(edition,scope),[edition,scope]);
  const decisions = blocks.filter(b=>b.type==="decision");
  const heading = ({week:"Next week’s priorities", month:"Next month’s priorities", year:"Strategic priorities"} as Record<string,string>)[edition.period.period] ?? "Today’s priorities";
  const reports = Object.values(spec.elements).filter(e=>e.type==="ReportView").map(e=>e.props.report as BriefRecipe);
  const related = stories.map(story=>{
    const candidates = blocks.filter(b=>b.type!=="decision" && b.type!=="lead" && story.blocks.includes(b.id));
    const block = candidates.find(b=>b.source===story.anchor) ?? candidates[0];
    const metric = edition.period.measured?.find(f=>f.id===story.anchor);
    const label = metric?.label || story.stage_name || story.owner || story.head;
    return {story, item:block?.id, label};
  });
  function actions(item?:string) {
    const matches = related.filter(entry=>entry.item===item);
    if (!matches.length) return null;
    return <div className="flex flex-wrap gap-2">
      {matches.map(({story,label})=><Button key={story.id} size="xs" variant="ghost"
        className="h-auto whitespace-normal text-left" title={story.head}
        onClick={()=>onStory(story.id)}>{label} · {story.decision?.taken ? "Review decision" : story.owner || "Assign owner"}</Button>)}
    </div>;
  }
  return <ReportSnapshot.Provider value={{edition, reports, openRange,
    renderBlocks:list=>draw(list,actions(list[0]?.id))}}>
    <ComposedDashboard spec={spec} cards={[]} connectionId={scope.connection} schema={scope.schema}
      host={{range:{status:edition.period.measured?.some(f=>f.status!=="final")?"provisional":"final"},cards:{}}}
      doors={{onRefresh:()=>{},afterSection:key=>key==="overview" && <>
        {decisions.length>0 && <section className="mt-4">
          <h2 className="aug-label mb-2">{heading}</h2>
          {draw(decisions)}
        </section>}
        {actions()}
        {followThrough}
      </>}}/>
  </ReportSnapshot.Provider>;
}
