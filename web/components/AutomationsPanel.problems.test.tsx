// @vitest-environment jsdom
/**
 * A chain whose Post to Slack step names a bot that does not exist says so on its row, with the way to fix it
 * (2026-12-08). Three such chains sat in the list looking live — one failing every morning — and only the step's own
 * picker, once opened, said anything.
 */
import { Theme } from "@radix-ui/themes";
import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import { AutomationCard } from "@/components/AutomationsPanel";
import type { Automation } from "@/lib/api";

const chain = (over: Partial<Automation> = {}): Automation => ({
  id: "a1", conn_id: "c1", name: "Top sellers yesterday", description: "", enabled: true,
  conditions: [{ kind: "schedule", config: { cron: "0 8 * * *" } }], condition_logic: "all",
  effects: [{ kind: "slack_post", alias: "send", config: { bot_id: "sb_gone", channel: "#sales" } }],
  fallback_effect: null, paused_until: null, expires_at: null, last_run_at: null, last_status: "failed",
  ...over,
} as unknown as Automation);

const noop = () => {};

it("marks the chain broken, says which step and why, and Choose a bot opens it for editing", () => {
  const onEdit = vi.fn();
  render(<Theme><AutomationCard a={chain({ problems: [{ step: 1, alias: "send", bot_id: "sb_gone",
    why: "Step 1 posts as a Slack bot that does not exist (sb_gone), so its post fails. Open the step and choose a bot." }] })}
    onToggle={noop} onPause={noop} onRun={noop} onEdit={onEdit} onDelete={noop} onRuns={noop} onCanvas={noop} /></Theme>);
  expect(screen.getByText("broken")).toBeTruthy();
  expect(screen.getByTestId("automation-problem").textContent).toContain("Step 1 posts as a Slack bot that does not exist (sb_gone)");
  fireEvent.click(screen.getByRole("button", { name: "Choose a bot" }));
  expect(onEdit).toHaveBeenCalledTimes(1);
});

it("a chain with nothing wrong carries neither the mark nor the line", () => {
  render(<Theme><AutomationCard a={chain({ problems: [] })}
    onToggle={noop} onPause={noop} onRun={noop} onEdit={noop} onDelete={noop} onRuns={noop} onCanvas={noop} /></Theme>);
  expect(screen.queryByText("broken")).toBeNull();
  expect(screen.queryByTestId("automation-problem")).toBeNull();
});
