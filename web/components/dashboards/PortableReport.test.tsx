// @vitest-environment jsdom
import { beforeEach, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@/lib/testing";
import { send } from "@/components/intake/portableApi";
import { reportDashboard } from "@/lib/dashboards/start";
import { setProps } from "@/lib/dashboards/edit";
import { checkDashboardSpec } from "@/lib/dashboards/rules";
import { ComposedDashboard } from "./ComposedDashboard";
import { openPublication, PublicationContext } from "./PublishedVisuals";
import { ReportSetup } from "./ReportSetup";

vi.mock("@/components/intake/portableApi", () => ({ send: vi.fn() }));
vi.mock("@/lib/profiles", async original => ({
  ...await original<typeof import("@/lib/profiles")>(),
  useExperience: () => ({ ready: true, workspace: "sales", signedIn: true, canAnalyze: true,
    scope: "sales/reader", allows: () => true }),
}));

const connection = "orders west";
const defaults = { start: "2026-01-01", end: "2026-01-31", as_of: "2026-02-01" };
const item = { id: "retail", revision: 3, readable: true, labels: { orders: "Orders" },
  units: { orders: "count" }, ...defaults, dashboard: { title: "Sales", metric: "orders", ...defaults },
  binding: { private: true } };
const report = { kind: "portable", workspace: "sales", connection, id: item.id, revision: 3, metric: "orders", defaults };
const inventory = "/intake/portable/orders%20west";
const api = vi.mocked(send);
beforeEach(() => { api.mockReset(); });

function tile(config: unknown, asGroup = "") {
  const spec = reportDashboard("Sales");
  return <ComposedDashboard spec={setProps(spec, spec.elements.sec.children[0], { report: config })}
    cards={[]} host={{ range: { status: "final" }, cards: {} }} doors={{ onRemove: vi.fn(), onRefresh: vi.fn() }}
    connectionId={connection} asGroup={asGroup} />;
}

it("places and edits a migrated metric and runs only on click with the saved dates", async () => {
  api.mockResolvedValue({ items: [item, { ...item, id: "hidden", readable: false }, { ...item, id: "plain", dashboard: undefined }] });
  const set = vi.fn();
  const setup = render(<ReportSetup label="Report" connectionId={connection} set={set} />);
  expect(api).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Choose portable metric"));
  fireEvent.click(await screen.findByText(/Sales · Orders · retail/));
  expect(screen.queryByText(/hidden|plain/)).toBeNull();
  fireEvent.click(screen.getByText("Apply to app"));
  expect(set.mock.calls[0][0]).toEqual({ label: "Sales", report });
  setup.rerender(<ReportSetup label="Sales" connectionId={connection} report={report} set={set} />);
  fireEvent.click(screen.getByText("Edit portable metric"));
  const from = await screen.findByLabelText("From");
  fireEvent.change(from, { target: { value: "2026-02-01" } });
  expect(screen.getByText("Apply to app")).toBeDisabled();
  const start = "2026-01-10";
  fireEvent.change(from, { target: { value: start } });
  fireEvent.click(screen.getByText("Apply to app"));
  setup.unmount();
  const spec = reportDashboard("Sales");
  const key = spec.elements.sec.children[0];
  const saved = setProps(spec, key, set.mock.calls[1][0]);
  expect(checkDashboardSpec(saved).issues).toEqual([]);
  expect(checkDashboardSpec(setProps(spec, key, { report: { ...report, sql: "select 1" } })).valid).toBe(false);
  render(tile(JSON.parse(JSON.stringify(saved.elements[key].props.report))));
  const run = await screen.findByRole("button", { name: "Run metric" });
  expect(api.mock.calls).toEqual([[inventory], [inventory], [inventory]]);
  api.mockResolvedValueOnce({ columns: ["grain_ok", "orders"], rows: [[true, 37]], receipt_id: "proof" });
  fireEvent.click(run);
  expect(await screen.findByTestId("metric-value")).toHaveTextContent("37");
  expect(api).toHaveBeenLastCalledWith("/query/portable/orders%20west", { ...defaults, start, id: item.id, revision: 3 });
});

it("withholds shared, preview and mismatched scope reports before requesting metadata", () => {
  const publication = openPublication({ owner: "owner", dashboard: "app", version: 1, connection },
    { reader: "reader", scope: "scope" }, async () => true, vi.fn());
  const view = render(<PublicationContext.Provider value={publication}>{tile(report)}</PublicationContext.Provider>);
  view.rerender(tile(report, "north"));
  view.rerender(tile({ ...report, workspace: "other" }));
  view.rerender(tile({ ...report, connection: "other" }));
  expect(api).not.toHaveBeenCalled();
});

it.each([{ revision: 4 }, { readable: false }, { dashboard: undefined },
  { dashboard: { ...item.dashboard, metric: "other" }, labels: { ...item.labels, other: "Other" } }])(
  "withholds an unavailable migration %j", async change => {
    api.mockResolvedValue({ items: [{ ...item, ...change }] });
    render(tile(report));
    await screen.findByText(/unavailable|No readable/);
    expect(screen.queryByTestId("portable-metric")).toBeNull();
    expect(api.mock.calls).toEqual([[inventory]]);
  });
