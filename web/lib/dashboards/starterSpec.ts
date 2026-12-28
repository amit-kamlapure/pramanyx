import type { DashboardSpec, Element } from "@/lib/dashboards/edit";

/** All starters keep the same stored root key and element type. Filters precede the first section. */
export function starterSpec(title: string, sectionId: "sec" | "desk", section: Element, filters?: Element | null): DashboardSpec {
  const root = "cockpit";
  return {
    root,
    elements: {
      [root]: { type: "Cockpit", props: { title }, children: filters ? ["filters", sectionId] : [sectionId] },
      ...(filters ? { filters } : {}),
      [sectionId]: section,
    },
  };
}
