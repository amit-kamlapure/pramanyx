import { describe, expect, it } from "vitest";

import { glyphOf } from "@/components/ui/icon";

import { NAV_DESTINATIONS, NAV_SECTION_IDS, destinationOf, entryFor } from "./navDestinations";

describe("the rail's groups", () => {
  it("draw each row with a glyph of its own, and one that exists — no two rows alike, Settings included", () => {
    // The user, 2026-11-11: Health and Monitors drew the same pulse line, Briefing and Data Canvas the same sheet, and
    // Agent Ops a vendor's logo. A row is told from its neighbour by its glyph before its word is read.
    const rows = [...NAV_DESTINATIONS.flatMap(d => d.sections.map(s => ({ label: s.label, icon: s.icon }))), { label: "Settings", icon: "settings" }];
    expect(rows.filter(r => !glyphOf(r.icon)).map(r => r.label)).toEqual([]);
    const by = new Map<unknown, string[]>();
    for (const r of rows) by.set(glyphOf(r.icon), [...(by.get(glyphOf(r.icon)) ?? []), r.label]);
    expect([...by.values()].filter(labels => labels.length > 1)).toEqual([]);
  });

  it("are an unlabelled head and a group per kind of work, as a peer product's rail (2026-12-04)", () => {
    expect(NAV_DESTINATIONS.map(d => d.label)).toEqual(["Home", "Data & SQL", "Analytics", "Business", "AI", "Admin"]);
    // the head holds the places everyone opens, whatever their work
    expect(NAV_DESTINATIONS[0].sections.map(s => s.label)).toEqual(["Home", "Briefing", "Now", "Inbox", "Discover", "Pages"]);
  });

  it("places Query History directly after SQL Editor", () => {
    const rows = NAV_DESTINATIONS.flatMap(d => d.sections.map(s => s.label));
    expect(rows[rows.indexOf("SQL Editor") + 1]).toBe("Query History");
  });

  it("name each screen once", () => {
    const ids = NAV_DESTINATIONS.flatMap(d => d.sections.map(s => s.id));
    expect(new Set(ids).size).toBe(ids.length);
    expect(NAV_SECTION_IDS.size).toBe(ids.length);
  });

  it("place every row the rail had before them, but Integrations, which moved into Settings", () => {
    // The 21 rows above Settings on 2026-11-09, by the screen id each opened.
    const before = ["home", "inbox", "now", "canvases", "intelligence", "ontology", "recents", "health", "documents", "record",
      "catalog", "builder", "semantic", "spreadsheets", "agentic-ops", "monitors", "actions", "integrations", "spend", "security", "evals"];
    expect(before.filter(id => id !== "integrations" && !NAV_SECTION_IDS.has(id))).toEqual([]);
    expect(NAV_SECTION_IDS.has("workers")).toBe(false);
    expect(NAV_SECTION_IDS.has("integrations")).toBe(false);
  });

  it("give each tab the Briefing used to hold a row of its own — but Org, the Brain map and the Graph, the Ontology's now", () => {
    for (const id of ["dashboards", "intel-hub", "evidence", "memory", "declared-actions"]) {
      expect(NAV_SECTION_IDS.has(id), id).toBe(true);
    }
    // 2026-11-25 (the Atlas plan §7, decision 1): Org and the Brain map are on the Atlas's Overview; 2026-11-26 (A6): the
    // Graph is a connection's Relationships. Their links open the Ontology.
    for (const id of ["org-intel", "brain", "graph"]) expect(NAV_SECTION_IDS.has(id), id).toBe(false);
  });

  it("lose nothing the rail and the Briefing's tabs had: every section has its glyph, every former tab its hover line", () => {
    expect(NAV_DESTINATIONS.flatMap(d => d.sections).filter(s => !s.icon).map(s => s.id)).toEqual([]);
    const blurbs = Object.fromEntries(NAV_DESTINATIONS.flatMap(d => d.sections).filter(s => s.blurb).map(s => [s.id, s.blurb]));
    // Word for word from the Intelligence workspace's LAYERS, which carried them as tab tooltips. The Graph's moved with
    // it, onto the Ontology's Relationships view (`OntologyPanel.test.tsx`).
    expect(blurbs).toEqual({
      intelligence: "Cross-domain synthesis",
      // Arc CA (2026-12-02): the area became Apps — the dashboards a person keeps watching, and custom apps written for them
      dashboards: "Your apps — the dashboards you keep watching, and custom apps written for you",
      ontology: "Object model & relationships",
      evidence: "Claim ledger & feedback",
    });
  });

  it("hold at most eight sections each", () => {
    expect(Math.max(...NAV_DESTINATIONS.map(d => d.sections.length))).toBeLessThanOrEqual(8);
  });

  it("find the destination of a section, and none for a screen no row names", () => {
    expect(destinationOf("dashboards")?.label).toBe("Analytics");
    expect(destinationOf("monitors")?.label).toBe("Analytics");
    expect(destinationOf("evals")?.label).toBe("AI");
    expect(destinationOf("security")?.label).toBe("Admin");
    expect(destinationOf("chat")).toBeNull();
  });

  it("reopen the section last used in a destination, else its first", () => {
    const semantics = NAV_DESTINATIONS.find(d => d.id === "semantics")!;
    expect(entryFor(semantics, undefined)).toBe("semantic");
    expect(entryFor(semantics, "memory")).toBe("memory");
    expect(entryFor(semantics, "catalog")).toBe("semantic");   // a section of another destination is not an entry here
  });
});

describe("the rail's ? (audit R9)", () => {
  it("says what each page is in one plain line — word for word GLOSSARY's 'What each rail row is'", async () => {
    const { readFileSync } = await import("node:fs");
    const { resolve } = await import("node:path");
    const { SETTINGS_HELP } = await import("./navDestinations");
    const glossary = readFileSync(resolve(__dirname, "../../docs/GLOSSARY.md"), "utf8");
    const table = glossary.split("### What each rail row is")[1].split("\n## ")[0];
    const said = Object.fromEntries([...table.matchAll(/^\| \*\*(.+?)\*\* \| (.+?) \|/gm)].map(m => [m[1], m[2]]));
    const rows = [...NAV_DESTINATIONS.flatMap(d => d.sections.map(s => [s.label, s.help])), ["Settings", SETTINGS_HELP]];
    for (const [label, help] of rows) {
      expect(help, label).toBeTruthy();
      expect(help.length, `${label}: one line`).toBeLessThanOrEqual(130);
      expect(said[label], `GLOSSARY has no line for ${label}`).toBe(help);
    }
    expect(Object.keys(said).sort()).toEqual(rows.map(([l]) => l).sort());
  });
});
