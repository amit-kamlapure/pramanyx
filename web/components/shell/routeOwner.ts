import type { NavTab } from "./PlatformNavigation";

// Every full-page product route belongs to a platform destination. The owner
// controls profile access even when a host already supplies the navigation.
export const routeOwners = new Map<string, NavTab | "coworker">([
  ["agents", "agentic-ops"], ["automations", "agentic-ops"], ["team", "agentic-ops"],
  ["ontology", "ontology"], ["objects", "ontology"], ["skills", "ontology"],
  ["definitions", "semantic"], ["metrics", "semantic"],
  ["sheets", "spreadsheets"], ["questions", "dashboards"], ["app-archive", "dashboards"],
  ["documents", "documents"], ["discover", "discover"], ["intelligence", "intelligence"],
  ["chat", "conversations"], ["coworker", "coworker"], ["coworker-chat", "conversations"],
  ["chart", "conversations"], ["report", "conversations"], ["receipt", "conversations"],
  ["weekly", "conversations"],
  ["pipelines", "schedules"], ["cloud", "settings"],
]);

export function needsPlatformNavigation(route: string, framed: boolean) {
  return !framed && route !== "coworker" && route !== "chat";
}
