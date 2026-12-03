/**
 * A Scenario comparison's setup (2026-12-04): each row may say any number a reader sets — a slider's, kept with each
 * saved scenario, and another (Months ahead, chosen from options) read as it is now — never a word a reader picks.
 */
import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { Theme } from "@radix-ui/themes";
import { ScenarioCompareSetup } from "@/components/dashboards/ScenarioSetup";
import type { DashboardSpec } from "@/lib/dashboards/edit";

const spec = {
  root: "c", elements: { c: { type: "Cockpit", props: { title: "What-if" }, children: [] } },
  values: {
    price: { label: "List price change (%)", kind: "number", value: 0, from: { by: "reader", slider: { min: -20, max: 20, step: 1, unit: "number" } } },
    horizon: { label: "Months ahead", kind: "number", value: 6, from: { by: "reader", options: [1, 3, 6, 12] } },
    measure: { label: "Chart shows", kind: "text", value: "Net sales", from: { by: "reader", options: ["Net sales", "Units sold"] } },
    slope: { label: "Price response", kind: "number", from: { by: "query", card: "fit", column: "slope" } },
  },
} as unknown as DashboardSpec;

describe("a Scenario comparison's setup", () => {
  it("offers every number a reader sets, and nothing a query or a word sets", () => {
    const set = vi.fn();
    render(<Theme><ScenarioCompareSetup p={{ inputs: ["price"], compare: [] }} spec={spec} set={set} /></Theme>);
    expect(screen.getByLabelText("Say List price change (%)")).toBeChecked();
    fireEvent.click(screen.getByLabelText("Say Months ahead"));
    expect(set).toHaveBeenCalledWith({ inputs: ["price", "horizon"] });
    expect(screen.queryByLabelText("Say Chart shows")).toBeNull();
    expect(screen.queryByLabelText("Say Price response")).toBeNull();
  });
});
