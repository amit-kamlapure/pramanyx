// @vitest-environment jsdom
import { Theme } from "@radix-ui/themes";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { BusinessSuitesTab } from "./BusinessSuitesTab";

afterEach(() => vi.unstubAllGlobals());

it("keeps explicit approval until any reviewed field changes", async () => {
  const request = vi.fn()
    .mockResolvedValueOnce(Response.json({ owner: "reviewer", org: "retail", suites: [] }))
    .mockResolvedValueOnce(Response.json({ detail: "Source unavailable" }, { status: 409 }));
  vi.stubGlobal("fetch", request);
  render(<Theme><BusinessSuitesTab /></Theme>);
  const create = await screen.findByRole("button", { name: "Create suite" });
  expect(create).toBeDisabled();
  const approve = screen.getByRole("checkbox");
  const csv = "id,kind,value,expected\nA,case,1,0\nB,exception,5,1";
  for (const [label, value] of [["Suite purpose", "Ship"], ["Source and revision", "Orders"],
    ["Baseline threshold", "7"], ["Case CSV", csv]]) {
    fireEvent.click(approve);
    expect(create).toBeEnabled();
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
    expect(create).toBeDisabled();
  }
  fireEvent.click(approve);
  fireEvent.click(create);
  expect(await screen.findByRole("alert")).toHaveTextContent("Source unavailable");
  expect(JSON.parse(request.mock.calls[1][1].body)).toEqual({
    source: "Orders", name: "Ship", csv_text: csv, baseline: 7, approved: true,
  });
});
