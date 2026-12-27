// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { act, choose, fireEvent, optionsOf, render, screen, within } from "@/lib/testing";
import { getMetricDimensions, type Metric, type MetricQueryResult } from "@/lib/api";
import { WORKSPACE_EVENT } from "@/lib/workspace";
import { MetricComparison } from "./MetricComparison";

vi.mock("@/lib/api", async original => ({
  ...(await original<typeof import("@/lib/api")>()),
  getMetricDimensions: vi.fn(),
}));
afterEach(() => { vi.unstubAllGlobals(); vi.resetAllMocks(); });

const metric = (name: string, status = "approved", schema = "main") => ({
  name, label: name, status, groupable: true, connection: "retail", schema_name: schema, definition_digest: name,
} as Metric);
const gross = metric("Gross");
const peers = [gross, metric("Average"), metric("Proposed", "proposed"), metric("Other", "approved", "private")];

async function setup() {
  vi.mocked(getMetricDimensions).mockResolvedValue({ metric: "any", entity: "Order", groupable: true, why: "",
    dimensions: [{ path: "region", label: "Region", type: "text", via: "" }] });
  render(<MetricComparison metric={gross} metrics={peers} />);
  const sel = screen.getByLabelText("Compare with");
  expect(optionsOf(sel).map(o => o.value)).toEqual(["", "Average"]);
  await choose(sel, "Average");
}

function mockRead(mismatch = "", consistency = "duckdb_transaction") {
  function read(name: string, by: string[]) {
    const gross = name === "Gross";
    const rows = by.length ? gross ? [["West", 160], ["East", 70]] : [["East", 70/3], ["West", 90]]
      : [[gross ? 230 : 40]];
    return {
      label: name, metric: name, unit: "USD", by, grain: null, columns: [...by, name], rows, caveats: [], sql: "", links: [],
      semantic_plan: { id: name, metric: name, schema: "main", version: 1, connection_id: "retail",
        policy: !gross && mismatch === "policy" ? "other" : "same", dependencies: [],
        definition_digest: !gross && mismatch === "revision" ? "old" : name, filters: [] },
    } satisfies MetricQueryResult;
  }
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init: RequestInit) => {
    const { dimension } = JSON.parse(String(init.body));
    const reads = ["Gross", "Average"].map(name => ({
      total: read(name, []),
      groups: dimension ? read(name, [dimension]) : undefined,
    }));
    return Response.json({ reads, consistency });
  }));
}

it("aligns by dimension and reads the ratio from all source rows", async () => {
  mockRead();
  await setup();
  await choose(screen.getByLabelText("Comparison breakdown"), "region");
  fireEvent.click(screen.getByText("Compare results"));
  const table = await screen.findByRole("table");
  const values = within(table).getAllByRole("row").slice(1).map(r => within(r).getAllByRole("cell").map(td => td.textContent));
  expect(values).toEqual([["230 USD","40 USD"],["70 USD","23.33 USD"],["160 USD","90 USD"]]);
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(fetch).toHaveBeenCalledWith(expect.stringMatching(/metrics\/compare$/), expect.objectContaining({
    method: "POST", body: JSON.stringify({ conn_id: "retail", schema_name: "main", dimension: "region",
      metrics: ["Gross", "Average"].map(name => ({ name, definition_digest: name })) }),
  }));
  expect(screen.getByText(/one DuckDB snapshot/)).toBeVisible();
  await choose(screen.getByLabelText("Comparison breakdown"), "");
  expect(screen.queryByRole("table")).toBeNull();
});

it.each(["policy", "revision"])("withholds a comparison on a changed %s", async mismatch => {
  mockRead(mismatch);
  await setup();
  fireEvent.click(screen.getByText("Compare results"));
  expect(await screen.findByRole("alert")).toBeVisible();
  expect(screen.queryByRole("table")).toBeNull();
});

it("warns next to live figures without a verified source snapshot", async () => {
  mockRead("", "unverified");
  await setup();
  fireEvent.click(screen.getByText("Compare results"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Source consistency unknown");
  expect(screen.getByRole("table")).toBeVisible();
  expect(screen.queryByText(/one .* snapshot/)).toBeNull();
});

it("withholds figures when the response lacks a known consistency mode", async () => {
  mockRead("", "unsupported");
  await setup();
  fireEvent.click(screen.getByText("Compare results"));
  expect(await screen.findByRole("alert")).toHaveTextContent("consistency could not be checked");
  expect(screen.queryByRole("table")).toBeNull();
});

it("clears a prior snapshot if the next transaction fails", async () => {
  mockRead("", "postgres_repeatable_read");
  await setup();
  fireEvent.click(screen.getByText("Compare results"));
  expect(await screen.findByText(/one PostgreSQL snapshot/)).toBeVisible();
  vi.mocked(fetch).mockResolvedValueOnce(Response.json({ detail: "Source changed." }, { status: 409 }));
  fireEvent.click(screen.getByText("Compare results"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Source changed.");
  expect(screen.queryByRole("table")).toBeNull();
});

it("discards a response that arrives after switching workspace", async () => {
  mockRead();
  await setup();
  let release!: () => void;
  const wait = new Promise<void>(resolve => { release = resolve; });
  const original = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementationOnce(async (...args) => { await wait; return original(...args); });
  fireEvent.click(screen.getByText("Compare results"));
  fireEvent(window, new Event(WORKSPACE_EVENT));
  await act(async () => { release(); });
  expect(screen.getByText("Compare results")).toBeVisible();
  expect(screen.queryByRole("table")).toBeNull();
});
