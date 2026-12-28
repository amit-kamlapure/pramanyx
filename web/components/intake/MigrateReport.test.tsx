// @vitest-environment jsdom
import { beforeEach, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@/lib/testing";
import { MigrateReport } from "./MigrateReport";
import { send } from "./portableApi";

vi.mock("./portableApi", () => ({ send: vi.fn() }));
const invoke = vi.mocked(send);
const path = "/intake/portable/fixture";
const plan = {
  status: "inventory",
  items: [],
  issues: [],
  template: { schema_name: "main" },
  requirements: ["west"],
  dependencies: { sales: ["orders"] },
  layout: { dashboard: { title: "Retail", start: "2024-01-01", end: "2024-01-31", metric: "sales" } },
  review: "",
};
beforeEach(() => invoke.mockReset());

function begin() {
  const refresh = vi.fn(async () => {});
  render(<MigrateReport path={path} refresh={refresh} />);
  fireEvent.click(screen.getByText("Load example inventory"));
  fireEvent.click(screen.getByText("Inspect inventory"));
  return refresh;
}

it("does not render a confirmation for a blocked dashboard", async () => {
  invoke.mockResolvedValueOnce({
    ...plan,
    items: [{ asset: "dashboard", status: "blocked", reason: "Orphan query" }],
  });
  begin();
  await screen.findByText(/Orphan query/);
  expect(screen.queryByText("Confirm report import")).toBeNull();
  expect(screen.queryByText("Review destination")).toBeNull();
  expect(invoke).toHaveBeenCalledTimes(1);
});

it("invalidates approvals when the mapping or the file changes", async () => {
  invoke.mockResolvedValueOnce(plan).mockResolvedValue({ ...plan, review: "bound-token", status: "new" });
  begin();
  fireEvent.click(await screen.findByText("Review destination"));
  await screen.findByText("Confirm report import");
  fireEvent.change(screen.getByLabelText("Report destination mapping"), {
    target: { value: '{"schema_name":"lab"}' },
  });
  expect(screen.queryByText("Confirm report import")).toBeNull();
  fireEvent.click(screen.getByText("Review destination"));
  await screen.findByText("Confirm report import");
  fireEvent.change(screen.getByLabelText("Report inventory or package"), { target: { value: "{}" } });
  expect(screen.queryByTestId("migration-plan")).toBeNull();
  expect(invoke).toHaveBeenCalledTimes(3);
});

it("sends the reviewed approval once and refreshes the installed reports", async () => {
  invoke
    .mockResolvedValueOnce(plan)
    .mockResolvedValueOnce({ ...plan, review: "bound-token", status: "identical" })
    .mockResolvedValueOnce({ ...plan, status: "identical", applied: true });
  const refresh = begin();
  fireEvent.click(await screen.findByText("Review destination"));
  fireEvent.click(await screen.findByText("Confirm report import"));
  await screen.findByText("Already installed. No changes.");
  expect(invoke).toHaveBeenCalledTimes(3);
  expect(invoke).toHaveBeenLastCalledWith(
    path + "/migration",
    expect.objectContaining({ approval: "bound-token", mapping: plan.template }),
  );
  expect(refresh).toHaveBeenCalledTimes(1);
});
