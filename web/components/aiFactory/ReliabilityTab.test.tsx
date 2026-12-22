// @vitest-environment jsdom
import { Theme } from "@radix-ui/themes";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { ReliabilityTab } from "./ReliabilityTab";

afterEach(() => vi.unstubAllGlobals());

it("requires review and owner approval, submits limits, and clears the verdict on edits", async () => {
  const request = vi.fn()
    .mockResolvedValueOnce(Response.json({ errors: [], excluded: [], windows: [] }))
    .mockResolvedValueOnce(Response.json({ run_id: "rel-1", score: 0.5, at: "now",
      receipt: { owner: "A", plan: { metric: "precision", capacity: 3 } } }))
    .mockResolvedValueOnce(Response.json({ verified: false, keep_current: true, reasons: ["Altered result"] }));
  vi.stubGlobal("fetch", request);
  render(<Theme><ReliabilityTab allowed /></Theme>);
  const fill = (label: RegExp, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
  fill(/Cohort CSV/, "csv");
  fireEvent.click(screen.getByRole("button", { name: "Check cohort" }));
  const run = await screen.findByRole("button", { name: "Record choice and run" });
  expect(run).toBeDisabled();
  fill(/Weekly reviews/, "3");
  fill(/Approved purpose/, "Assess shipment delays");
  fireEvent.click(screen.getByLabelText("Precision"));
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.click(run);
  await screen.findByText(/Registered by/);
  expect(JSON.parse(request.mock.calls[1][1].body)).toMatchObject({ authorized: true, capacity: 3, metric: "precision" });
  fill(/Reported score/, "0.4");
  fireEvent.click(screen.getByRole("button", { name: "Verify evidence" }));
  expect(await screen.findByText("Altered result")).toBeVisible();
  expect(JSON.parse(request.mock.calls[2][1].body)).toEqual({ run_id: "rel-1", score: 0.4 });
  fill(/Cohort CSV/, "revised");
  expect(screen.queryByText("Altered result")).toBeNull();
  expect(screen.queryByText(/Registered by/)).toBeNull();
});
