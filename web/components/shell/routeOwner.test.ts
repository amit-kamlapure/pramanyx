import { readdirSync } from "node:fs";
import { expect, it } from "vitest";
import { needsPlatformNavigation, routeOwners } from "./routeOwner";

it("assigns every product page a platform destination", () => {
  const pages = readdirSync("app", { recursive: true, encoding: "utf8" })
    .filter(file => file.endsWith("/page.tsx"));
  // The root draws its own layout. Workers redirects and the public widget is embedded.
  const routes = new Set(pages.map(file => file.split("/")[0]).filter(name => !["workers", "embed"].includes(name)));
  expect(routes).toEqual(new Set(routeOwners.keys()));
  expect(routeOwners.get("pipelines")).toBe("schedules");
});

it("keeps navigation on direct links and avoids stacking shells inside Coworker", () => {
  for (const route of routeOwners.keys()) {
    expect(needsPlatformNavigation(route, true)).toBe(false);
    expect(needsPlatformNavigation(route, false)).toBe(!["chat", "coworker"].includes(route));
  }
});
