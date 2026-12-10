/**
 * A connection as a person names it (the deep-analysis audit, 2026-12-10): the coworker's conversations-per-connection
 * read "PostgreSQL" where the person knew the data as LuxExperience.
 */
import { test } from "node:test";
import assert from "node:assert/strict";

import { connectionTitle } from "../lib/index.js";

const WORKSPACES = [
  { id: "default", name: "Default", connection_ids: ["8233e4fd", "04465387"] },
  { id: "2e75efdc", name: "Luxeperience GmbH", connection_ids: ["dcc63d83", "5554c48a"] },
  { id: "761c30bf", name: "TheLook", connection_ids: ["8233e4fd"] },
];

test("a connection named for its engine is named by the workspace that keeps it", () => {
  assert.equal(connectionTitle({ id: "dcc63d83", name: "PostgreSQL", schema_name: "luxexperience" }, WORKSPACES),
    "Luxeperience GmbH · PostgreSQL");
});

test("a workspace that says the connection's own name is not said twice", () => {
  assert.equal(connectionTitle({ id: "8233e4fd", name: "theLook", schema_name: "thelook" }, WORKSPACES), "theLook");
});

test("with no workspace of its own, the dataset it reads is said beside the engine", () => {
  assert.equal(connectionTitle({ id: "x1", name: "PostgreSQL", schema_name: "luxexperience" }, []),
    "PostgreSQL · luxexperience");
  assert.equal(connectionTitle({ id: "04465387", name: "BigQuery" }, WORKSPACES), "BigQuery",
    "the install's default workspace names nothing");
});
