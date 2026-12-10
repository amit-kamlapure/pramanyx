import { describe, expect, it } from "vitest";

import { connectionsElsewhereSaid, workspaceOf } from "./otherWorkspaces";

const WS = [
  { id: "default", name: "Default", connection_ids: ["workspace", "8233e4fd"] },
  { id: "lux", name: "Luxeperience GmbH", connection_ids: ["dcc63d83", "5554c48a"] },
  { id: "thelook", name: "TheLook", connection_ids: ["8233e4fd"] },
];

describe("what workspace scoping hides", () => {
  it("names the workspace that holds a connection this one does not", () => {
    expect(workspaceOf("dcc63d83", "default", WS)).toBe("Luxeperience GmbH");
    expect(workspaceOf("gone", "default", WS)).toBeNull();
  });
  it("counts the connections only other workspaces hold, once each", () => {
    expect(connectionsElsewhereSaid("default", WS))
      .toBe("2 more connections are in other workspaces (Luxeperience GmbH) — switch workspace to use them.");
    expect(connectionsElsewhereSaid("lux", WS))
      .toBe("2 more connections are in other workspaces (Default) — switch workspace to use them.");
  });
  it("says nothing when this workspace holds them all", () => {
    expect(connectionsElsewhereSaid("x", WS)).toBe("");
  });
});
