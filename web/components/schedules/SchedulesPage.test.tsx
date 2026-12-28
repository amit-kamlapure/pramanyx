// @vitest-environment jsdom
/**
 * Schedules & alerts (audit R9): every kind that runs by itself in one list, each with its state in words, when it runs,
 * its next run in the person's own clock, where it goes and an Edit that opens the page it is changed on.
 */
import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/useMe", () => ({ useMe: () => ({ permissions: ["resource.write", "admin.manage_org"] }) }));

const opened = vi.hoisted(() => ({ openInApp: vi.fn() }));
vi.mock("@/lib/addressOnce", async importOriginal => ({ ...(await importOriginal<typeof import("@/lib/addressOnce")>()), ...opened }));

import { SchedulesPage } from "@/components/schedules/SchedulesPage";
import { change, fireEvent, optionsOf, render, screen, within } from "@/lib/testing";

const row = (over: Record<string, unknown>) => ({
  kind: "monitor", kind_words: "Monitor", id: "m1", name: "Daily orders floor", connection_id: "c1", connection_name: "theLook",
  state: "on", state_words: "On", said: "Every day at 09:00 UTC", timezone: "UTC", next_run: "2099-01-05T09:00:00Z",
  last_run_at: "", last_status: "", last_error: "", goes_to: "In the app (the Inbox's Alerts)", origin: "",
  edit: "?tab=monitors&conn=c1&monitor=m1", edit_words: "Edit in Monitors", ...over,
});
const VIEW = {
  items: [
    row({}),
    row({ kind: "automation", kind_words: "Automation", id: "a1", name: "Revenue every Monday", state: "failed",
      state_words: "On — its last run failed", origin: "Made in a conversation with the coworker",
      edit: "?tab=agentic-ops&layer=automations&conn=c1&automation=a1", edit_words: "Edit in Agent Ops ▸ Automations" }),
    row({ kind: "briefing", kind_words: "Briefing schedule", id: "s1", name: "Day Briefing", state: "paused", state_words: "Paused",
      next_run: "", goes_to: "Slack bot to #ask — not a Delivery trigger", edit: "?tab=intelligence&conn=c1&schedule=1",
      edit_words: "Edit in the Briefing ▸ Schedule" }),
    row({ kind: "app_subscription", kind_words: "App subscription", id: "s2", name: "Sales · every monday" }),
  ],
  counts: { monitor: 1, automation: 1, briefing: 1, app_subscription: 1, delivery_trigger: 0 },
  kind_words: { monitor: "Monitor", automation: "Automation", briefing: "Briefing schedule", app_subscription: "App subscription",
    delivery_trigger: "Delivery trigger" },
  on: 3, failed: 1, not_read: [],
};

describe("Schedules & alerts", () => {
  it("opens pipelines in the current workspace with the chosen connection", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(VIEW))));
    render(<SchedulesPage workspaceId="w1" />);
    await screen.findByTestId("schedules-head");
    change(screen.getByRole("combobox", { name: "Schedule connection" }), {target: {value: "c1"}});
    fireEvent.click(screen.getByRole("button", { name: "Pipelines" }));
    expect(opened.openInApp).toHaveBeenLastCalledWith("/pipelines?workspace_id=w1&conn=c1");
    opened.openInApp.mockClear();
  });
  it("lists every kind, says each one's state and where it goes, and opens the page it is edited on", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(VIEW))));
    render(<SchedulesPage workspaceId="w1" />);
    expect(await screen.findByTestId("schedules-head")).toHaveTextContent("3 on · 1 failed last run");
    const rows = screen.getAllByTestId("schedule-row");
    expect(rows.map(r => r.getAttribute("data-kind"))).toEqual(["monitor", "automation", "briefing", "app_subscription"]);
    expect(rows[0]).toHaveTextContent(/Every day at 09:00 UTC · next .* \(/);
    expect(rows[1]).toHaveTextContent("On — its last run failed");
    expect(rows[1]).toHaveTextContent("Made in a conversation with the coworker");
    expect(rows[2]).toHaveTextContent("Goes to: Slack bot to #ask — not a Delivery trigger");
    fireEvent.click(within(rows[2]).getByRole("button", { name: "Edit in the Briefing ▸ Schedule" }));
    expect(opened.openInApp).toHaveBeenCalledWith("/?tab=intelligence&conn=c1&schedule=1");
    // Empty kinds don't lead to dead ends. Delivery stays directly accessible.
    expect(optionsOf(screen.getByRole("combobox",{name:"Schedule type"})).map(o=>o.value)).not.toContain("delivery_trigger");
    fireEvent.click(screen.getByRole("button", { name: "Open Delivery" }));
    expect(opened.openInApp).toHaveBeenCalledWith("/?tab=operations&layer=actions");
  });

  it("removes old rows immediately on a workspace switch and offers a first action", async () => {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify(VIEW)))
      .mockResolvedValueOnce(new Response(JSON.stringify({ ...VIEW, items: [], on: 0, failed: 0 }))));
    const page = render(<SchedulesPage workspaceId="w1" />);
    await screen.findByText("Daily orders floor");
    page.rerender(<SchedulesPage workspaceId="w2" />);
    expect(screen.queryByText("Daily orders floor")).toBeNull();
    fireEvent.click(await screen.findByText("Set up an automation"));
    expect(opened.openInApp).toHaveBeenCalledWith("/?tab=agentic-ops&layer=automations");
  });

  it("combines filters and loads run and alert history only on demand", async () => {
    const fetcher = vi.fn(async (url: string) => new Response(JSON.stringify(
      url.includes("/automations/monitor:m1/runs") ? { runs: [{
        id: "run-1", started_at: "2026-12-08T09:00:00Z", outcome: "fired", reason: "Threshold checked", effects: [],
      }] } : url.includes("/monitors/m1/alerts") ? [{
        id: "alert-1", triggered_at: "2026-12-08T09:01:00Z", severity: "warning", message: "Below minimum",
      }] : VIEW)));
    vi.stubGlobal("fetch", fetcher);
    render(<SchedulesPage workspaceId="w1" />);
    fireEvent.change(await screen.findByRole("searchbox"), { target: { value: "orders" } });
    change(screen.getByRole("combobox", {name:"Schedule type"}), {target:{value:"automation"}});
    expect(screen.getByText("No schedules match these filters.")).toBeVisible();
    change(screen.getByRole("combobox", {name:"Schedule type"}), {target:{value:"monitor"}});
    expect(fetcher).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Logs" }));
    expect(await screen.findByText("Threshold checked")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Alert events" }));
    expect(await screen.findByText("Below minimum")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(screen.getAllByTestId("schedule-row")).toHaveLength(4);
  });
});


it("previews past failures without triggering a run or opening the editor", async () => {
  const past = row({kind:"automation", kind_words:"Automation", name:"Units Sold",
    state_words:"On · Past error", last_status:"error", historical_error:true,
    diagnosis:"The sign-in service timed out.", last_check_at:"2026-12-27T05:00:00Z",
    attempted_at:"2026-12-09T09:00:00Z"});
  const fetcher = vi.fn(async () => new Response(JSON.stringify({...VIEW,items:[past],on:1,failed:0})));
  vi.stubGlobal("fetch",fetcher);
  render(<SchedulesPage workspaceId="w1"/>);
  const diagnosis = await screen.findByRole("button",{name:"Diagnosis"});
  const reads = fetcher.mock.calls.length;
  fireEvent.click(diagnosis);
  const panel = screen.getByRole("region",{name:"Units Sold details"});
  expect(panel).toHaveTextContent("The sign-in service timed out.");
  expect(panel).toHaveTextContent("Last attempt");
  expect(panel).toHaveTextContent("Next eligible run");
  expect(fetcher).toHaveBeenCalledTimes(reads);
});

it("keeps unapproved briefings out of On and offers a route to review", async () => {
  const pending = { ...VIEW.items[2], state: "approval", state_words: "Owner needed" };
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ ...VIEW, items: [pending, VIEW.items[0]], on: 1 })));
  render(<SchedulesPage workspaceId="w1" />);
  expect(await screen.findByText("Owner needed")).toBeVisible();
  change(screen.getByRole("combobox", { name: "Schedule status" }), { target: { value: "approval" } });
  expect(screen.getAllByTestId("schedule-row")).toHaveLength(1);
  expect(screen.queryByRole("button", { name: "Manage Day Briefing" })).toBeNull();
  expect(screen.getByRole("button", { name: "Edit in the Briefing ▸ Schedule" })).toBeVisible();
});
