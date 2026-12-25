import { Theme } from "@radix-ui/themes";
import { render as renderComponent } from "@testing-library/react";
import { ExperienceContext, templates } from "@/lib/profiles";

// A signed-in reader with the full product profile. The default context is
// intentionally locked until the workspace and profile have both loaded.
const profile = templates.find(p => p.id === "all")!;
function Reader({ children }: React.PropsWithChildren) {
  return <ExperienceContext.Provider value={{
    actor: "reader", org: "team", workspace: "workspace", selected: true, signedIn: true,
    canAnalyze: true, canWrite: true, canConnect: true, profile, base: profile, choices: [],
    canManage: true, ready: true, managed: false, scope: "team/reader/workspace",
    error: "", refresh: () => {}, allows: () => true,
  }}><Theme>{children}</Theme></ExperienceContext.Provider>;
}

export const render = (ui: React.ReactElement) => renderComponent(ui, { wrapper: Reader });
