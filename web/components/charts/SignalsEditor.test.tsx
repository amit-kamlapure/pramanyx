// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";

import { choose, fireEvent, render, screen } from "@/lib/testing";
import { SignalsEditor } from "@/components/charts/SignalsEditor";

const COLUMNS = [{ v: "category", t: "Category" }, { v: "gap", t: "Gap" }];

describe("the one chart editor's Signals (2026-12-02)", () => {
  it("adds a signal by rules, or one that colours a column's values", () => {
    const onChange = vi.fn();
    render(<SignalsEditor signals={[]} columns={COLUMNS} valuesOf={() => []} onChange={onChange} />);
    fireEvent.click(screen.getByTestId("signal-add-rules"));
    expect(onChange.mock.calls[0][0][0]).toMatchObject({ name: "Signal", rules: [{ when: [{ column: "category" }] }] });
    fireEvent.click(screen.getByTestId("signal-add-from"));
    expect(onChange.mock.calls[1][0][0]).toMatchObject({ name: "category", from: "category", tones: {} });
  });

  it("gives each value of a coloured column a tone", async () => {
    const onChange = vi.fn();
    render(<SignalsEditor signals={[{ name: "category", from: "category", tones: {} }]} columns={COLUMNS}
      valuesOf={() => ["Promote", "Investigate"]} onChange={onChange} />);
    await choose(screen.getByLabelText("The colour of Investigate"), "bad");
    expect(onChange.mock.calls[0][0][0].tones).toEqual({ Investigate: "bad" });
  });
});
