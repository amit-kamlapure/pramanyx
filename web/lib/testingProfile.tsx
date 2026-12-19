/** Mount UI that normally receives a resolved profile from the application shell. */
import type { ReactElement, ReactNode } from "react";
import { Theme } from "@radix-ui/themes";
import { render as mount } from "@testing-library/react";
import { ExperienceContext, primarySection, templates, useExperience, type Profile } from "./profiles";

const full = templates.find(t => t.id === "all")!;
const profile: Profile = { ...full, widgets: [...full.widgets, "briefing"] };
export function render(ui: ReactElement, reader = profile) {
  const allowed = new Set(reader.sections.flatMap(s => s.items).filter(id => !reader.hidden.includes(id)));
  function Reader({ children }: { children: ReactNode }) {
    const state = useExperience();
    return <Theme><ExperienceContext.Provider value={{ ...state, profile: reader, base: reader, ready: true,
      canAnalyze: true, canWrite: true, canConnect: true, workspace: "w1",
      allows: id => id === "settings" || allowed.has(primarySection(id)) }}>
      {children}
    </ExperienceContext.Provider></Theme>;
  }
  return mount(ui, { wrapper: Reader });
}
