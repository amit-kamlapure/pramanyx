"use client";

import { createContext, useContext, type ComponentProps, type ReactNode } from "react";
import { ResultChartCard } from "@/components/charts/ResultChartCard";
import { ChartSkeleton } from "@/components/charts/ChartSkeleton";
import { useVizConfigs } from "@/lib/useVizConfigs";

const Preferences = createContext<ReturnType<typeof useVizConfigs> | null>(null);

/** The platform keeps display edits per reader. Fetch once per saved reply,
 * not per exhibit, and never key a pending answer by its position or text. */
export function AnswerChartScope({ scope, children }: { scope?: string; children: ReactNode }) {
  if (!scope) return <>{children}</>;
  return <SavedCharts key={scope} scope={scope}>{children}</SavedCharts>;
}

function SavedCharts({ scope, children }: { scope: string; children: ReactNode }) {
  const preferences = useVizConfigs(scope);
  return <Preferences.Provider value={preferences}>{children}</Preferences.Provider>;
}

type Props = ComponentProps<typeof ResultChartCard> & { target: string };

export function AnswerChartCard({ target, ...props }: Props) {
  const prefs = useContext(Preferences);
  // Embedded answers with an external editor already have a persistence owner.
  if (!prefs || props.onEdit || props.onConfigChange || props.pencil === false)
    return <ResultChartCard {...props} />;
  if (!prefs.loaded) return <ChartSkeleton />;
  // A new projection must never seed its editor from a different set of fields.
  const id = JSON.stringify([target, props.columns]);
  return <ResultChartCard key={id} {...props} config={prefs.configFor(id) ?? props.config}
    onConfigChange={next => prefs.save(id, next)} />;
}
