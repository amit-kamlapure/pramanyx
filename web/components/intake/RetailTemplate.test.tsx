// @vitest-environment jsdom
import { beforeEach, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@/lib/testing";
import example from "@/lib/portableExample.json";
import { MigrateReport } from "./MigrateReport";
import { send } from "./portableApi";

vi.mock("./portableApi", () => ({ send: vi.fn() }));
const invoke = vi.mocked(send);
const path = "/intake/portable/fixture";
const columns = Object.fromEntries(Object.keys(example.sources.orders.fields).map((k) => [k, k]));
const template = { schema_name: "main", tables: { orders: { table: "orders", columns } }, groups: {} };
const groups = { steward: "curators", unrestricted: "finance", western: "regional" };
const renamed = {
  schema_name: "lab",
  tables: {
    orders: {
      table: "purchases",
      columns: {
        order_id: "ticket",
        order_date: "sold_on",
        region: "area",
        status: "state",
        order_cents: "gross",
        refund_date: "payout_day",
        refund_cents: "returned",
      },
    },
  },
  groups: { steward: "reviewers", unrestricted: "all_sales", western: "west_sales" },
};
const dashboard = {
  title: "Monthly revenue",
  metric: "net_sales",
  start: "2024-02-01",
  end: "2024-02-29",
  as_of: "2024-03-15",
  filter: "period",
  dataset_query_id: "monthly_sales",
};
const inventory = {
  status: "inventory",
  review: "",
  issues: [],
  items: [],
  dependencies: {},
  requirements: Object.keys(groups),
  layout: { dashboard },
  template,
};
const reviewed = { ...inventory, review: "bound-token", status: "new", definition: example };
const rules = ["grain", "status", "refund timing", "currency", "timezone", "owner"];
const review = () => screen.getByText("Review destination");
const fill = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

beforeEach(() => {
  invoke.mockReset().mockResolvedValueOnce(inventory);
});

async function begin() {
  const refresh = vi.fn(async () => {});
  render(<MigrateReport path={path} refresh={refresh} />);
  fireEvent.click(screen.getByText("Load example inventory"));
  const raw = (screen.getByLabelText("Report inventory or package") as HTMLTextAreaElement).value;
  fill("Report inventory or package", "");
  fireEvent.click(screen.getByText("Retail template"));
  await screen.findByTestId("retail-setup");
  expect(screen.queryByLabelText("Report destination mapping")).toBeNull();
  expect(invoke).toHaveBeenCalledWith(path + "/migration", {
    contents: raw,
    mapping: null,
    approval: "",
  });
  expect(JSON.parse(raw)).toMatchObject({
    definition: example,
    principals: ["steward", "unrestricted", "western"],
    query: { query_text: "SELECT MEASURE(net_sales) AS net_sales FROM order_book" },
    dashboard,
  });
  return { raw, refresh };
}

function confirmRules() {
  for (const rule of rules) {
    expect(review()).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox", { name: "Confirm " + rule }));
  }
  expect(review()).toBeEnabled();
}

it.each([{ ...template, groups }, renamed])(
  "keeps the C5 inventory and sends only the reviewed binding for $schema_name",
  async (binding) => {
    invoke.mockResolvedValueOnce(reviewed).mockResolvedValueOnce({ ...reviewed, applied: true });
    const { raw, refresh } = await begin();
    const orders = binding.tables.orders;
    fill("Retail schema", binding.schema_name);
    fill("Retail table", orders.table);
    for (const [field, value] of Object.entries(orders.columns)) fill("Column " + field, value);
    for (const [role, id] of Object.entries(binding.groups)) fill("Group " + role, id);
    expect(screen.getByTestId("retail-setup")).toHaveTextContent(orders.columns.refund_date);
    expect(screen.getByTestId("retail-setup")).toHaveTextContent(binding.groups.steward);
    confirmRules();
    fireEvent.click(review());
    const apply = await screen.findByText("Confirm report import");
    const body = { contents: raw, mapping: binding, approval: "" };
    expect(invoke).toHaveBeenLastCalledWith(path + "/migration", body);
    fireEvent.click(apply);
    await screen.findByText(/Report installed/);
    expect(invoke).toHaveBeenLastCalledWith(path + "/migration", { ...body, approval: "bound-token" });
    expect(refresh).toHaveBeenCalledTimes(1);
  },
);

it("requires distinct groups, keeps failed mappings editable and invalidates old approvals", async () => {
  invoke
    .mockResolvedValueOnce({ ...inventory, issues: ["Missing field orders.refund_date"] })
    .mockResolvedValue(reviewed);
  const { raw } = await begin();
  fill("Group steward", "finance");
  fill("Group unrestricted", "finance");
  fill("Group western", "regional");
  expect(screen.getByText("Use a different group for each role.")).toBeInTheDocument();
  expect(review()).toBeDisabled();
  fill("Group steward", "curators");
  confirmRules();
  fireEvent.click(review());
  await screen.findByText("Missing field orders.refund_date");
  expect(screen.queryByText("Confirm report import")).toBeNull();
  fill("Column refund_date", "payout_day");
  confirmRules();
  fireEvent.click(review());
  await screen.findByText("Confirm report import");
  fireEvent.click(screen.getByLabelText("Confirm owner"));
  expect(screen.queryByText("Confirm report import")).toBeNull();
  expect(review()).toBeDisabled();
  fireEvent.click(screen.getByLabelText("Confirm owner"));
  fireEvent.click(review());
  await screen.findByText("Confirm report import");
  fill("Retail table", "purchases");
  expect(screen.queryByText("Confirm report import")).toBeNull();
  for (const box of screen.getAllByRole("checkbox")) expect(box).not.toBeChecked();
  fireEvent.click(screen.getByText("Load example inventory"));
  expect(screen.queryByTestId("retail-setup")).toBeNull();
  expect(screen.getByLabelText("Report inventory or package")).toHaveValue(raw);
});
