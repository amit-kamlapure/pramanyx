// @vitest-environment jsdom
/**
 * Health, laid out to CLARITY: four figures (on target · warning · off target · not computed), the metrics off target
 * or at a warning, under their own head, with a way to ask why on the row, then the rest — each metric said once, its value
 * against its target with the variance as a chip. With no metric targeted, one line and the way to set a target. The
 * scorecard runs each targeted metric's query on the warehouse, so it is read once — never polled.
 *
 * Every read goes through `fetch`, answered here — nothing reaches the live API from jsdom.
 */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { Theme } from "@radix-ui/themes";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ProcessHealthPanel, aimText, valueText } from "./ProcessHealthPanel";

const access = vi.hoisted(() => ({ signed_in: true, permissions: ["resource.write"] }));
vi.mock("@/lib/useMe", () => ({ useMe: () => access }));

let scorecard: unknown;
const reads: string[] = [];
globalThis.fetch = (async (input: RequestInfo | URL) => {
  const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
  reads.push(new URL(url, "http://x").pathname);
  const json = (v: unknown, status = 200) => new Response(JSON.stringify(v), { status, headers: { "Content-Type": "application/json" } });
  return scorecard instanceof Error ? json({ detail: "warehouse unreachable" }, 500) : json(scorecard);
}) as typeof fetch;

const item = (name: string, over: Record<string, unknown> = {}) => ({
  name, label: name, current: 100, target: 100, variance: 0, status: "green", unit: null, target_period: null,
  benchmark_source: null, ...over,
});

const asked: string[] = [];
let openedMetrics = 0;
const mount = () => render(<Theme><ProcessHealthPanel connectionId="8233e4fd" onAsk={q => asked.push(q)}
  onOpenMetrics={() => { openedMetrics += 1; }} /></Theme>);

beforeEach(() => {
  access.permissions = ["resource.write"];
  reads.length = 0; asked.length = 0; openedMetrics = 0;
  scorecard = [
    item("Revenue", { current: 231_521.3, target: 250_000, variance: -0.0739, status: "yellow", unit: "$", target_period: "monthly",
      target_direction: "higher" }),
    item("Return rate", { current: 0.151, target: 0.1, variance: 0.51, status: "red", unit: "%", benchmark_source: "internal: FY2025 plan",
      target_direction: "lower" }),
    item("Units Sold", { current: 4_476_728, target: 4_400_000, variance: 0.0174, status: "green" }),
    item("Gross margin", { current: null, target: 0.6, variance: null, status: "unknown", unit: "%" }),
  ];
});

describe("Health", () => {
  it("opens on four figures counted from the scorecard", async () => {
    mount();
    const figures = await screen.findByTestId("health-figures");
    expect(within(figures).getByTestId("health-fig-green-value")).toHaveTextContent("1");
    expect(within(figures).getByTestId("health-fig-green")).toHaveTextContent("of 4 metrics with a target");
    expect(within(figures).getByTestId("health-fig-yellow-value")).toHaveTextContent("1");
    expect(within(figures).getByTestId("health-fig-red-value")).toHaveTextContent("1");
    expect(within(figures).getByTestId("health-fig-unknown-value")).toHaveTextContent("1");
  });

  it("puts what is off target or at a warning under its own head, worst first, with Ask why on the row", async () => {
    mount();
    const needs = await screen.findByTestId("health-attention");
    // the page's own words — the one "Needs you" list is the only place that says a person is needed (audit R9)
    expect(within(needs).getByText("Off target or at a warning")).toBeInTheDocument();
    expect(screen.queryByText(/Needs you/)).toBeNull();
    const rows = within(needs).getAllByTestId("health-row");
    expect(rows.map(r => r.textContent)).toEqual([
      expect.stringContaining("Return rate"),
      expect.stringContaining("Revenue"),
    ]);
    expect(rows[0]).toHaveTextContent("15.1%");
    expect(rows[0]).toHaveTextContent("aim ≤ 10.0%");
    expect(rows[0]).toHaveTextContent("lower is better · internal: FY2025 plan");
    expect(rows[0]).toHaveTextContent("+51.0%");
    expect(rows[0]).toHaveTextContent("off target");
    expect(rows[0]).toHaveTextContent("internal: FY2025 plan");
    expect(rows[1]).toHaveTextContent("$231.5K");
    expect(rows[1]).toHaveTextContent("aim ≥ $250.0K");
    expect(rows[1]).toHaveTextContent("higher is better · monthly");
    expect(rows[1]).toHaveTextContent("-7.4%");
    expect(rows[1]).toHaveTextContent("monthly");
    fireEvent.click(within(rows[1]).getByRole("button", { name: "Ask why" }));
    expect(asked).toEqual(["Why is Revenue off target? Find the root cause and the contributing factors."]);
  });

  it("lists the rest once — a metric that could not be computed says so", async () => {
    mount();
    const list = await screen.findByTestId("health-list");
    const rows = within(list).getAllByTestId("health-row");
    expect(rows.map(r => r.textContent)).toEqual([
      expect.stringContaining("Gross margin"),
      expect.stringContaining("Units Sold"),
    ]);
    expect(rows[0]).toHaveTextContent("no value");
    expect(rows[0]).toHaveTextContent("not computed");
    expect(rows[1]).toHaveTextContent("4.48M");
    expect(rows[1]).toHaveTextContent("on target");
    expect(within(list).queryByText(/Revenue|Return rate/)).toBeNull();
  });

  it("reads the scorecard once — it runs each metric's query on the warehouse", async () => {
    mount();
    await screen.findByTestId("health-figures");
    expect(reads).toEqual(["/connections/8233e4fd/health-scorecard"]);
  });

  it("opens the target editor from a populated scorecard", async () => {
    mount();
    await screen.findByTestId("health-figures");
    fireEvent.click(screen.getByRole("button", { name: "Edit targets" }));
    expect(openedMetrics).toBe(1);
  });

  it("keeps the scorecard readable without offering edits to a viewer", async () => {
    access.permissions = [];
    mount();
    await screen.findByTestId("health-figures");
    expect(screen.queryByRole("button", { name: "Edit targets" })).toBeNull();
  });

  it("with no metric targeted, one line and the way to set a target", async () => {
    scorecard = [];
    mount();
    const empty = await screen.findByTestId("health-empty");
    expect(empty).toHaveTextContent("Choose a metric and edit its target to start scoring.");
    expect(empty).not.toHaveTextContent("Semantic Layer › Metrics › Edit");
    expect(screen.queryByTestId("health-figures")).toBeNull();
    fireEvent.click(within(empty).getByRole("button", { name: "Set a target" }));
    expect(openedMetrics).toBe(1);
  });

  it("says a failed read and offers Retry — never 'no metrics'", async () => {
    scorecard = new Error("down");
    mount();
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not read the scorecard");
    expect(screen.queryByText(/Choose a metric and edit its target/)).toBeNull();
  });
});

describe("a metric's value as a reader reads it", () => {
  it("by its unit", () => {
    expect(valueText(231_521.3, "$")).toBe("$231.5K");
    expect(valueText(76.5, "USD")).toBe("$76.50");
    expect(valueText(0.6, "%")).toBe("60.0%");
    expect(valueText(2.04, "days")).toBe("2.0 days");
    expect(valueText(4_476_728, null)).toBe("4.48M");
    expect(valueText(1904, null)).toBe("1,904");
  });

  it("in its own currency, and by its unit's first word — never the note a unit carries", () => {
    expect(valueText(388.12, "EUR, typically 300-2000 for luxury multi-brand orders")).toBe("€388.12");
    expect(valueText(15_096.7, "EUR per interaction (attributed influence)")).toBe("€15.1K");
    expect(valueText(11.59, "weeks (luxury fashion target commonly 6-16 weeks)")).toBe("11.59 weeks");
    expect(valueText(40.78, "percent 0-100 (luxury fashion typically 40-70)")).toBe("40.8%");
    expect(valueText(0.313, "ratio 0-1 (luxury fashion apparel typically 0.25-0.50)")).toBe("31.3%");
  });

  it("says a target with the side it faces", () => {
    expect(aimText({ target: 400, target_direction: "higher", unit: "EUR" })).toBe("aim ≥ €400");
    expect(aimText({ target: 0.28, target_direction: "lower", unit: "ratio" })).toBe("aim ≤ 28.0%");
    expect(aimText({ target: 12, target_direction: null, unit: "weeks" })).toBe("aim ≈ 12 weeks");
  });
});
