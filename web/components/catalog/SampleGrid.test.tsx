// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { sampleTable, type TableSample } from "@/lib/api";
import { SampleGrid } from "./CatalogTools";

vi.mock("@/lib/api", async original => ({
  ...(await original<typeof import("@/lib/api")>()),
  sampleTable: vi.fn(),
}));

afterEach(() => { cleanup(); vi.resetAllMocks(); });

it("does not call a restricted table empty and lets a reader check again", async () => {
  const access = "No rows are visible with your access.";
  vi.mocked(sampleTable)
    .mockResolvedValueOnce({ columns: ["region"], rows: [], caveats: [access] })
    .mockResolvedValueOnce({ columns: ["region"], rows: [] });
  render(<SampleGrid connId="north" tableName="orders" />);
  expect(await screen.findByText(access)).toBeVisible();
  expect(screen.queryByText(/table is empty/i)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: /read again/i }));
  expect(await screen.findByText(/table is empty/i)).toBeVisible();
  expect(screen.queryByText(access)).toBeNull();
});

it("ignores a late response from the previous connection", async () => {
  let complete!: (data: TableSample) => void;
  vi.mocked(sampleTable)
    .mockReturnValueOnce(new Promise(resolve => { complete = resolve; }))
    .mockResolvedValueOnce({ columns: [], rows: [], caveats: ["Current access"] });
  const { rerender } = render(<SampleGrid connId="old" tableName="orders" />);
  rerender(<SampleGrid connId="new" tableName="orders" />);
  expect(await screen.findByText("Current access")).toBeVisible();
  await act(async () => complete({ columns: [], rows: [], caveats: ["Old access"] }));
  expect(screen.queryByText("Old access")).toBeNull();
  expect(screen.getByText("Current access")).toBeVisible();
});
