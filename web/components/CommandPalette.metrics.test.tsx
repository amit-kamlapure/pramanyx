// @vitest-environment jsdom
/**
 * Audit 2026-12-08, B11 — ⌘K finds a metric by its name and the words people call it. "Revenue" found no metric, only
 * "Search everything". The connection's metrics are read as the Semantic Layer keeps them (`GET /metrics`), and one
 * chosen opens its own page, as Discover opens it. The API is mocked: jsdom would reach the live server otherwise.
 */
import { screen, waitFor } from "@testing-library/react";
import { render } from "@/lib/testingProfile";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";

vi.mock("@/lib/usePramanyxChat", () => ({
  usePramanyxChat: () => ({ messages: [], sendMessage: vi.fn(), status: "ready", error: null }),
}));
vi.mock("@/lib/schema-context", () => ({ useRichSchema: () => ({ schema: null }) }));
const opened = vi.hoisted(() => vi.fn());
vi.mock("@/lib/addressOnce", async (original) => ({ ...(await original<typeof import("@/lib/addressOnce")>()), openInApp: opened }));

const { CommandPalette } = await import("@/components/CommandPalette");

const METRICS = [
  { name: "revenue", connection: "c1", label: "Revenue", sql: "SELECT 1", unit: "$", synonyms: ["sales", "turnover"] },
  { name: "return_rate", label: "Return rate", sql: "SELECT 1", unit: "ratio" },
];

afterEach(() => { vi.unstubAllGlobals(); opened.mockReset(); });

function serve() {
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    calls.push(String(url));
    if (/\/metrics\?connection_id=/.test(String(url))) return new Response(JSON.stringify(METRICS), { status: 200 });
    return new Response("[]", { status: 200 });
  }));
  return calls;
}

it("finds a metric by its name and opens its page on the connection", async () => {
  Element.prototype.scrollIntoView = vi.fn();
  const calls = serve();
  const user = userEvent.setup();
  render(<CommandPalette open onClose={vi.fn()} selectedConn="c1" onNavigate={vi.fn()} onGoToChat={vi.fn()} onOpenRun={vi.fn()} />);
  await waitFor(() => expect(calls.some(u => u.includes("/metrics?connection_id=c1"))).toBe(true));

  await user.type(screen.getByPlaceholderText(/search/i), "Revenue");
  await waitFor(() => expect(screen.getByText("Metrics")).toBeTruthy());
  await user.click(screen.getAllByText("Revenue")[0]);            // the metric's row, before the Spotlight rows echoing the words
  expect(opened).toHaveBeenCalledWith("/metrics/revenue?conn=c1");
});

it("finds it by a word people call it", async () => {
  Element.prototype.scrollIntoView = vi.fn();
  serve();
  const user = userEvent.setup();
  render(<CommandPalette open onClose={vi.fn()} selectedConn="c1" onNavigate={vi.fn()} onGoToChat={vi.fn()} onOpenRun={vi.fn()} />);
  await user.type(screen.getByPlaceholderText(/search/i), "turnover");
  await waitFor(() => expect(screen.getByText("Metrics")).toBeTruthy());
  expect(screen.getByText("Revenue")).toBeTruthy();
});

it("keeps hidden tools out of search, including aliases and Enter", async () => {
  const { templates } = await import("@/lib/profiles");
  const business = templates.find(template => template.id === "business")!;
  const user = userEvent.setup();
  const navigate = vi.fn(), ask = vi.fn();
  const calls = serve();
  render(<CommandPalette open onClose={vi.fn()} selectedConn="c1" onNavigate={navigate} onGoToChat={ask} onOpenRun={vi.fn()} />,
    { ...business, hidden: ["agentic-ops"] });
  const input = screen.getByPlaceholderText(/search/i);
  for (const query of ["Open control room", "Agent Ops", "SQL Editor", "query builder", "metrics catalog"]) {
    await user.clear(input);
    await user.type(input, query);
    expect(await screen.findByText("No results in this profile.")).toBeVisible();
    await user.keyboard("{Enter}");
  }
  expect(calls.some(u => u.includes("/metrics?"))).toBe(false);
  expect(navigate).not.toHaveBeenCalled();
  expect(ask).not.toHaveBeenCalled();
  expect(opened).not.toHaveBeenCalled();
});
