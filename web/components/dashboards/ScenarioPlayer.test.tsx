/**
 * A slider that plays (2026-12-03, Fulfilment Ops Command's hourly replay on a canvas): a step a second at 1×, sixty at
 * 60×, stopping at its end; Pause holds it; Restart takes it back to the start; Play from the end starts again.
 */
import { act, fireEvent, render, screen } from "@/lib/testing";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { ComposedDashboard } from "@/components/dashboards/ComposedDashboard";
import { cardsDashboardSpec } from "@/lib/dashboards/start";
import type { DashboardHostState } from "@/lib/dashboards/hostState";

beforeAll(() => {
  globalThis.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} } as unknown as typeof ResizeObserver;
});
beforeEach(() => { vi.useFakeTimers(); localStorage.clear(); });
afterEach(() => { vi.useRealTimers(); });

const HOST: DashboardHostState = { range: { status: "standing" }, cards: {} };

function spec() {
  const s = cardsDashboardSpec("Replay", []) as unknown as { elements: Record<string, { type: string; props: Record<string, unknown>; children: string[] }> };
  const section = Object.entries(s.elements).find(([, e]) => e.type === "Section")![0];
  s.elements[section].children.push("sliders");
  s.elements.sliders = { type: "ScenarioInputs", props: { values: ["hour"] }, children: [] };
  return { ...s, values: { hour: { label: "Hour", kind: "number", value: 0,
    from: { by: "reader", slider: { min: 0, max: 23, step: 1, unit: "number", play: true } } } } };
}
const shown = () => screen.getByTestId("scenario-input-value").textContent;

describe("a slider that plays", () => {
  it("steps a second at a time, pauses, and starts again from the start", () => {
    render(<ComposedDashboard spec={spec()} cards={[]} host={HOST} connectionId="thelook" dashboardId="thelook:replay" doors={{ onRefresh: vi.fn() }} />);
    expect(shown()).toBe("0");
    fireEvent.click(screen.getByRole("button", { name: "Play Hour" }));
    act(() => { vi.advanceTimersByTime(3000); });
    expect(shown()).toBe("3");
    fireEvent.click(screen.getByRole("button", { name: "Pause Hour" }));
    act(() => { vi.advanceTimersByTime(5000); });
    expect(shown()).toBe("3");
    fireEvent.click(screen.getByRole("button", { name: "Restart Hour" }));
    expect(shown()).toBe("0");
  });

  it("at 60× reaches its end in under half a second, and stops there", () => {
    render(<ComposedDashboard spec={spec()} cards={[]} host={HOST} connectionId="thelook" dashboardId="thelook:replay-fast" doors={{ onRefresh: vi.fn() }} />);
    fireEvent.click(screen.getByRole("radio", { name: "60×" }));
    fireEvent.click(screen.getByRole("button", { name: "Play Hour" }));
    act(() => { vi.advanceTimersByTime(450); });
    expect(shown()).toBe("23");
    expect(screen.getByRole("button", { name: "Play Hour" })).toBeInTheDocument();     // stopped at its end
  });
});
