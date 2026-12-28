// @vitest-environment jsdom
/**
 * The Semantic Layer's frame, redone to CLARITY (2026-10-12): one row of tabs with the scope at its end — the table
 * picker only where a tab reads one — and a read that failed said as a failure, never as an empty list.
 */
import { Theme } from "@radix-ui/themes";
import { fireEvent, render, screen } from "@testing-library/react";
import type { ReactElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// The stub prints the connection it was handed, so a test can see which one the panel reads for.
vi.mock("@/components/MetricsPanel", () => ({ MetricsPanel: ({ connId }: { connId: string }) => <div data-testid="metrics-stub">{connId}</div> }));
vi.mock("@/components/intake/IntakePanel", () => ({ IntakePanel: () => <div data-testid="intake-stub" /> }));
// The Definitions tab's second card reads its own doors; its test is `semantic/MissedQuestions.test.tsx`.
vi.mock("@/components/semantic/MissedQuestions", () => ({ MissedQuestions: () => <div data-testid="missed-stub" /> }));
// One object, as the shared cache hands out: a new one per render would loop the panel's mirroring effect.
const SCHEMA = { schema: { tables: [{ name: "orders" }, { name: "customers" }] }, loading: false };
vi.mock("@/lib/schema-context", () => ({ useRichSchema: () => SCHEMA }));

import { SemanticLayerPanel } from "@/components/SemanticLayerPanel";

const view = (ui: ReactElement) => render(<Theme>{ui}</Theme>);
const CONNS = [{ id: "c1", name: "theLook" }];

function serve(answer: (url: string) => Response) {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => answer(String(url))));
}

beforeEach(() => window.history.replaceState(null, "", "/"));
afterEach(() => vi.unstubAllGlobals());

describe("the frame", () => {
  it("lands on Metrics, with the connection in scope and no table picker", () => {
    view(<SemanticLayerPanel connectionId="c1" connections={CONNS} />);
    expect(screen.getByTestId("metrics-stub")).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Connection" })).toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: "Table" })).not.toBeInTheDocument();
  });

  it("opens the tab its link names, and offers the table picker on Annotations", async () => {
    serve(() => new Response("{}"));
    window.history.replaceState(null, "", "/?semtab=annotations");
    view(<SemanticLayerPanel connectionId="c1" connections={CONNS} />);
    expect(await screen.findByText("No annotations yet.")).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Table" })).toBeInTheDocument();
  });
});

describe("the connection in scope", () => {
  it("follows the shell's connection when it changes, as on a workspace switch", () => {
    /** 2026-10-15: visited on the Default workspace, the panel kept `workspace` after the switch to Luxeperience —
     *  the dashboard on the Lux connection, the Metrics tab still on Workspace's sixteen rows, the picker blank. */
    const both = [{ id: "c1", name: "theLook" }, { id: "c2", name: "PostgreSQL" }];
    const { rerender } = view(<SemanticLayerPanel connectionId="c1" connections={both} />);
    expect(screen.getByTestId("metrics-stub")).toHaveTextContent("c1");
    rerender(<Theme><SemanticLayerPanel connectionId="c2" connections={[both[1]]} /></Theme>);
    expect(screen.getByTestId("metrics-stub")).toHaveTextContent("c2");
    expect(screen.getByRole("combobox", { name: "Connection" })).toHaveTextContent("PostgreSQL");   // a Radix select: its text
    // A transient empty connection (the shell fails closed while a workspace resolves) does not blank the panel.
    rerender(<Theme><SemanticLayerPanel connectionId="" connections={[both[1]]} /></Theme>);
    expect(screen.getByTestId("metrics-stub")).toHaveTextContent("c2");
    rerender(<Theme><SemanticLayerPanel connectionId="" connections={[]} /></Theme>);
    expect(screen.queryByTestId("metrics-stub")).toBeNull();
    expect(screen.getByText(/No connections yet/)).toBeVisible();
  });
});

describe("Semantic Layer registers", () => {
  it("filters definitions by synonym and renders a formatted preview", async () => {
    serve(() => Response.json([{ id: "1", title: "Buyer", kind: "note", tags: ["customer"], body: "**Two** orders" }]));
    window.history.replaceState(null, "", "/?semtab=definitions");
    view(<SemanticLayerPanel connectionId="c1" connections={CONNS} />);
    const field = await screen.findByLabelText("Search definitions");
    fireEvent.change(field, { target: { value: "supplier" } });
    expect(screen.queryByText("Buyer")).toBeNull();
    fireEvent.change(field, { target: { value: "CUSTOMER" } });
    fireEvent.click(screen.getByText("Preview definition"));
    expect(screen.getByText("Two").tagName).toBe("STRONG");
    expect(screen.getByLabelText("Edit Buyer")).toBeVisible();
    expect(screen.getByLabelText("Delete Buyer")).toBeVisible();
  });

  it("keeps failed checks and generated SQL available while filtering benchmark results", async () => {
    const cases = ["Sales", "Orders"].map(question =>
      ({ question, id: question, expected_cols: ["total"], must_contain: [], must_not_contain: [] }));
    serve(url => Response.json(url.endsWith("/run") ? {
      total: 2, passed: 1, failed: 1, score: 50,
      results: cases.map((c, index) => ({ case_id: c.id, passed: !index, generated_sql: "SELECT 1",
        failures: index ? ["Missing total"] : [] })),
    } : cases));
    window.history.replaceState(null, "", "/?semtab=benchmarks");
    view(<SemanticLayerPanel connectionId="c1" connections={CONNS} />);
    await screen.findByText("Orders");
    fireEvent.click(screen.getByText("Run all"));
    fireEvent.click(await screen.findByText("Show failed (1)"));
    expect(screen.queryByText("Sales")).toBeNull();
    expect(screen.getByText(/Missing total/)).toBeVisible();
    fireEvent.click(screen.getByText("Generated SQL"));
    expect(screen.getByText("SELECT 1")).toBeVisible();
    fireEvent.click(screen.getByText("Show all questions"));
    expect(screen.getAllByTestId("benchmark-case")).toHaveLength(2);
  });
});

describe("a read that failed says so", () => {
  it.each([
    ["annotations", "Could not read the annotations", "No annotations yet."],
    ["definitions", "Could not read the definitions", "No definitions yet."],
    ["knowledge", "Could not read the definitions", "No definitions yet."],        // the tab's earlier name, still a link
    ["benchmarks", "Could not read the benchmark questions", "No questions yet."],
  ])("%s: the failure with Retry, never the empty line", async (tab, said, never) => {
    serve(() => new Response("down", { status: 503 }));
    window.history.replaceState(null, "", `/?semtab=${tab}`);
    view(<SemanticLayerPanel connectionId="c1" connections={CONNS} />);
    expect(await screen.findByText(new RegExp(said))).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
    expect(screen.queryByText(never)).not.toBeInTheDocument();
  });
});
