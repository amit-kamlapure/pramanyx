// @vitest-environment jsdom
/**
 * Audit R6 (2026-12-09) — a chain waiting on a monitor that is off reads paused and says which monitor ("Units Sold
 * anomaly watch": its monitor off, the chain "enabled", 0 runs in 7 days); a run that fired and posted nothing says
 * "nothing to post", not "fired"; and when the heartbeat last asked it is said apart from its last run.
 */
import { Theme } from "@radix-ui/themes";
import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";

import { AutomationCard } from "@/components/AutomationsPanel";
import type { Automation } from "@/lib/api";

const chain = (over: Record<string, unknown> = {}): Automation => ({
  id: "a1", conn_id: "c1", name: "Units Sold anomaly watch", description: "", enabled: true,
  conditions: [{ kind: "metric", config: { monitor_id: "m1" } }, { kind: "schedule", config: { cron: "0 9 * * *" } }],
  condition_logic: "all", effects: [{ kind: "slack_post", alias: "send", config: { bot_id: "sb_1", channel: "#x" } }],
  fallback_effect: null, paused_until: null, expires_at: null, last_run_at: null, last_status: "not_fired", problems: [],
  ...over,
} as unknown as Automation);

const noop = () => {};
const card = (a: Automation) => render(<Theme><AutomationCard a={a} onToggle={noop} onPause={noop} onRun={noop}
  onEdit={noop} onDelete={noop} onRuns={noop} onCanvas={noop} /></Theme>);

it("reads paused, and says which monitor, when a monitor it waits on is off", () => {
  card(chain({ paused_by: "paused: its monitor “Units Sold anomaly watch” is off (turned off) — turn the monitor on to resume",
    last_check: { checked_at: new Date().toISOString(), outcome: "gated", reason: "paused: …" } }));
  expect(screen.getByText("paused")).toBeTruthy();
  expect(screen.getByTestId("automation-paused-by").textContent)
    .toBe("Paused: its monitor “Units Sold anomaly watch” is off (turned off) — turn the monitor on to resume");
  expect(screen.getByText("checked just now")).toBeTruthy();
  expect(screen.getByText("● not fired")).toBeTruthy();
});

it("says nothing to post for a run that fired and sent nothing — and nothing about a pause it does not have", () => {
  card(chain({ last_status: "fired", last_said: "nothing to post", paused_by: "" }));
  expect(screen.getByText("● nothing to post")).toBeTruthy();
  expect(screen.queryByText("● fired")).toBeNull();
  expect(screen.queryByTestId("automation-paused-by")).toBeNull();
  expect(screen.queryByText("paused")).toBeNull();
});
