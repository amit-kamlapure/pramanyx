// @vitest-environment jsdom

/**
 * The Ontology tab's bar, laid out as its approved mockup lays it out (design-mockups/ontology-tab.html, 2026-10-10):
 * the scope, the figures the map holds — "8 entities · 12 links · 1 process · 1 rule" — the release everyone reads, what
 * waits on a person in amber, and every tool in one menu. No title: the rail and the tab already name the screen.
 *
 * The map is stubbed: what is pinned here is that the bar says what the map TELLS it, not a count of its own.
 */
import React from "react";
import { describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor, within } from "@/lib/testing";

vi.mock("@/components/ontology/EntityTypeMap", () => ({
  EntityTypeMap: ({ onSummary, reviewDraft, view, connectionId }: {
    onSummary?: (s: { entities: number; links: number; processes: number; rules: number; proposed: number }) => void;
    reviewDraft?: number;
    view?: string;
    connectionId?: string;
  }) => {
    React.useEffect(() => { onSummary?.({ entities: 8, links: 12, processes: 1, rules: 1, proposed: 6 }); }, [onSummary]);
    return <div data-testid="map-stub" data-scope={connectionId}>review:{reviewDraft ?? 0} view:{view ?? "map"}</div>;
  },
}));
vi.mock("@/components/ontology/AreaMap", () => ({ AreaMap: () => <div data-testid="areas-stub" /> }));
// What was the Graph page (A6, 2026-11-26) — its own suite, `ConnectionGraphPanel.test.tsx`, holds what it shows.
vi.mock("@/components/ConnectionGraphPanel", () => ({
  ConnectionGraphPanel: ({ connectionId, initialTableId }: { connectionId: string; initialTableId?: string }) =>
    <div data-testid="graph-stub" data-scope={connectionId} data-table={initialTableId ?? ""} />,
}));

vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  rebuildOntology: vi.fn(),
  getOntology: vi.fn(async () => ({ entities: { order: {} }, relationships: {}, enriched: true, generated_at: "" })),
  getVisibility: vi.fn(async () => ({
    line: "Reads 5 of your 5 tables · all 9 links checked",
    tables: { band: "green", basis: "profiler", mapped: 5, in_scope: 5, unmapped: [], note: "" },
    definitions: [],
  })),
  getOntologyProposals: vi.fn(async () => []),
  getConnectionSettings: vi.fn(async () => ({ ontology_refresh_hours: null })),
  getSystemFlags: vi.fn(async () => ({})),
}));
vi.mock("@/lib/objectTypes", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/objectTypes")>()),
  getRelease: vi.fn(async () => ({
    enabled: true, connection_id: "c1", schema_name: "thelook", releases: [], draft: [],
    published: { number: 6, id: "c1/thelook@6", at: "2026-10-10T02:15:26+00:00", by: "ana", note: "", elements: 21 },
  })),
  getEntitiesByReads: vi.fn(async () => ({
    path: "by_reads", connection_id: "c1", schema_name: "thelook", days: 30, source: "the platform's log of statements run",
    entities: [
      { entity: "Review", object_type: "review", display_name: "Review", tables: ["reviews"], part_of: "", days: 30,
        reads: 0, last_read: null, readers: 0, unattributed: 0 },
      { entity: "Order", object_type: "order", display_name: "Order", tables: ["orders"], part_of: "", days: 30,
        reads: 41, last_read: "2026-10-23T09:00:00Z", readers: 3, unattributed: 12,
        shared_said: "a statement naming orders counts for Order line too." },
      { entity: "Note", object_type: "note", display_name: "Note", tables: [], part_of: "", reads: null,
        said: "No table is bound to it, so nothing is counted." },
    ],
  })),
}));

import { getOntology, rebuildOntology } from "@/lib/api";
import { OntologyPanel } from "@/components/OntologyPanel";

describe("OntologyPanel — the bar", () => {
  it("keeps a late rebuild from replacing the next connection’s empty state", async () => {
    let finish!: () => void;
    vi.mocked(rebuildOntology).mockImplementationOnce(() => new Promise(resolve => {
      finish = () => resolve({ ok: true, entities: 1, generated_at: "now" });
    }));
    vi.mocked(getOntology).mockRejectedValueOnce(new Error("No shop map"))
      .mockRejectedValueOnce(new Error("No shipping map"));
    const { rerender } = render(<OntologyPanel connectionId="shop" schema="thelook" />);
    fireEvent.click(await screen.findByTestId("ontology-build-door"));
    fireEvent.click(await screen.findByText("Rebuild ontology now"));
    expect(await screen.findByText(/Building the thelook ontology/)).toBeVisible();
    rerender(<OntologyPanel connectionId="ship" schema="main" />);
    await screen.findByText("No shipping map");
    await act(async () => { finish(); });
    await waitFor(() => expect(getOntology).toHaveBeenLastCalledWith("shop", "thelook"));
    expect(screen.getByText("No shipping map")).toBeVisible();
    expect(screen.queryByTestId("map-stub")).toBeNull();
  });

  it("opens on the register, and \"to approve\" opens the one review queue (2026-11-10)", async () => {
    render(<OntologyPanel connectionId="c1" schema="thelook" />);
    await waitFor(() => expect(screen.getByTestId("map-stub")).toHaveTextContent("view:register"));
    fireEvent.click(await screen.findByTestId("ontology-to-approve"));
    expect(screen.getByTestId("map-stub")).toHaveTextContent("view:review");
  });

  it("says the figures the map holds, the release, and what waits on a person — and no title", async () => {
    render(<OntologyPanel connectionId="c1" schema="thelook" />);
    fireEvent.click(await screen.findByRole("radio", { name: "Map" }));   // the map's counts ride the Map view
    const facts = await screen.findByTestId("ontology-facts");
    expect(facts.textContent).toBe("8 entities12 links1 process1 rule");
    expect(await screen.findByTestId("release-chip")).toHaveTextContent("Release 6 · 10 Oct");
    expect(screen.getByTestId("ontology-schema-scope")).toHaveTextContent("thelook");
    expect(await screen.findByTestId("visibility-line")).toHaveTextContent("Reads 5 of your 5 tables");
    expect(screen.queryByText("Business Ontology")).toBeNull();
    const approve = screen.getByTestId("ontology-to-approve");
    expect(approve).toHaveTextContent("6 to approve");
    fireEvent.click(approve);                                         // opens the one review queue
    expect(screen.getByTestId("map-stub")).toHaveTextContent("review:1 view:review");
  });

  it("opens every tool from one menu, one beside the map at a time", async () => {
    render(<OntologyPanel connectionId="c1" schema="thelook" />);
    const tools = await screen.findByTestId("ontology-tools");
    fireEvent.keyDown(tools, { key: "Enter" });
    const items = await screen.findAllByRole("menuitem");
    expect(items.map((i) => i.textContent)).toEqual(["Find duplicates", "Human edits", "Proposals", "Learned skills",
                                                     "Reads by entity", "Settings"]);
    fireEvent.click(screen.getByRole("menuitem", { name: "Proposals" }));
    expect(await screen.findByTestId("ontology-proposals-drawer")).toBeInTheDocument();
    fireEvent.keyDown(screen.getByTestId("ontology-tools"), { key: "Enter" });
    fireEvent.click(await screen.findByRole("menuitem", { name: "Settings" }));
    expect(await screen.findByText("Ontology Settings")).toBeInTheDocument();
    expect(screen.queryByTestId("ontology-proposals-drawer")).toBeNull();
  });

  it("offers the organisation's ontology and a connection's — no Every connection, no Domain, and no Atlas", async () => {
    // the user, 2026-11-25: "Remove Atlas entirely", "remove 'Every Connection' from Ontology section", "Yes, fold Domain"
    render(<OntologyPanel connectionId="c1" schema="thelook" />);
    await screen.findByRole("radio", { name: "Map" });
    const which = screen.getByRole("radiogroup", { name: "Which ontology" });
    expect(within(which).getAllByRole("radio")).toHaveLength(2);
    for (const name of ["Organisation", "Connection"]) expect(within(which).getByRole("radio", { name })).toBeInTheDocument();
    for (const name of ["Every connection", "Domain"]) expect(within(which).queryByRole("radio", { name })).toBeNull();
    const views = screen.getByRole("radiogroup", { name: "Ontology view" });
    expect(within(views).getByRole("radio", { name: "Register" })).toBeInTheDocument();
    expect(within(views).queryByRole("radio", { name: "Atlas" })).toBeNull();
    expect(document.body.textContent).not.toMatch(/Atlas|Every connection/);
  });

  it("holds the organisation's Areas and, beside them, its Relationships — what the Domain switch was (2026-11-25)", async () => {
    render(<OntologyPanel connectionId="c1" schema="thelook" />);
    fireEvent.click(await screen.findByRole("radio", { name: "Organisation" }));
    expect(await screen.findByTestId("areas-stub")).toBeInTheDocument();
    const shows = screen.getByRole("radiogroup", { name: "The organisation's view" });
    expect(screen.queryByRole("radiogroup", { name: "Ontology view" })).toBeNull();      // the Areas draw no register
    fireEvent.click(within(shows).getByRole("radio", { name: "Relationships" }));
    // the organisation's ontology: its register, map and review, and New — an entity, a link or a rule, never a
    // connection's process or action; no release strip and no tools, which are a connection's
    expect(await screen.findByTestId("map-stub")).toHaveAttribute("data-scope", "domain:default");
    expect(screen.queryByTestId("areas-stub")).toBeNull();
    expect(within(screen.getByRole("radiogroup", { name: "Ontology view" })).getByRole("radio", { name: "Register" })).toBeInTheDocument();
    fireEvent.keyDown(screen.getByTestId("ontology-new"), { key: "Enter" });
    expect((await screen.findAllByRole("menuitem")).map((i) => i.textContent)).toEqual(["Entity", "Link", "Rule"]);
    expect(screen.queryByTestId("ontology-tools")).toBeNull();
    fireEvent.keyDown(screen.getAllByRole("menuitem")[0], { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("menuitem")).toBeNull());
    fireEvent.click(within(screen.getByRole("radiogroup", { name: "The organisation's view" })).getByRole("radio", { name: "Areas" }));
    expect(await screen.findByTestId("areas-stub")).toBeInTheDocument();
  });

  it("holds a connection's Relationships — what the Graph page was — and opens it on the table a link names (A6)", async () => {
    // the user, 2026-11-26: "Yes, fold it" — the Graph page's Explore, Tour and Review, in Relationships
    const { rerender } = render(<OntologyPanel connectionId="c1" schema="thelook" />);
    const views = await screen.findByRole("radiogroup", { name: "Ontology view" });
    const radios = within(views).getAllByRole("radio");
    expect(["Register", "Map", "Relationships", "Impact", /^Review/].map((name) => radios.indexOf(within(views).getByRole("radio", { name }))))
      .toEqual([0, 1, 2, 3, 4]);
    expect(within(views).getByRole("radio", { name: "Relationships" }).closest("[title]")?.getAttribute("title") ?? "")
      .toMatch(/^Connection knowledge graph/);                                       // the Graph row's hover line, kept
    fireEvent.click(within(views).getByRole("radio", { name: "Relationships" }));
    expect(await screen.findByTestId("graph-stub")).toHaveAttribute("data-scope", "c1");
    expect(screen.getByTestId("graph-stub")).toHaveAttribute("data-table", "");
    expect(screen.queryByTestId("map-stub")).toBeNull();
    // the entity map's New and Tools are the map's: they wait for it
    for (const id of ["ontology-new", "ontology-tools"]) expect(screen.queryByTestId(id)).toBeNull();
    // the organisation's ontology has no Relationships of this kind, and opens on its register
    fireEvent.click(screen.getByRole("radio", { name: "Organisation" }));
    fireEvent.click(within(await screen.findByRole("radiogroup", { name: "The organisation's view" })).getByRole("radio", { name: "Relationships" }));
    const orgViews = await screen.findByRole("radiogroup", { name: "Ontology view" });
    expect(within(orgViews).queryByRole("radio", { name: "Relationships" })).toBeNull();
    expect(await screen.findByTestId("map-stub")).toHaveTextContent("view:register");
    // a link to the Graph page (`?tab=graph&table=`): the connection's Relationships, on that table — each link once
    rerender(<OntologyPanel connectionId="c1" schema="thelook" relationships={{ n: 1, table: "table:orders" }} />);
    expect(await screen.findByTestId("graph-stub")).toHaveAttribute("data-table", "table:orders");
    fireEvent.click(within(screen.getByRole("radiogroup", { name: "Ontology view" })).getByRole("radio", { name: "Register" }));
    expect(await screen.findByTestId("map-stub")).toBeInTheDocument();
    rerender(<OntologyPanel connectionId="c1" schema="thelook" relationships={{ n: 1, table: "table:orders" }} />);
    expect(screen.queryByTestId("graph-stub")).toBeNull();                        // the same ask, not asked again
    rerender(<OntologyPanel connectionId="c1" schema="thelook" relationships={{ n: 2, table: "table:users" }} />);
    expect(await screen.findByTestId("graph-stub")).toHaveAttribute("data-table", "table:users");
  });

  it("lists the entities by their reads, the least read first", async () => {
    render(<OntologyPanel connectionId="c1" schema="thelook" />);
    const tools = await screen.findByTestId("ontology-tools");
    fireEvent.keyDown(tools, { key: "Enter" });
    fireEvent.click(await screen.findByRole("menuitem", { name: "Reads by entity" }));
    const rows = await screen.findAllByTestId("ontology-reads-row");
    expect(rows.map((r) => r.querySelector("[data-testid=ontology-reads-count]")?.textContent))
      .toEqual(["0 reads", "41 reads", "not counted"]);
    expect(rows[0]).toHaveTextContent("not read in 30 days");
    expect(rows[1]).toHaveTextContent("last read Fri 23 Oct · 3 readers · 12 with no reader recorded");
    expect(rows[1]).toHaveTextContent("Shared table: a statement naming orders counts for Order line too.");
    expect(rows[2]).toHaveTextContent("No table is bound to it, so nothing is counted.");
  });
});
