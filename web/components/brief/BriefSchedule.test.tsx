import { describe, expect, it, vi } from "vitest";

import { change, fireEvent, render, screen, waitFor } from "@/lib/testing";
import type { BriefSubscription } from "@/lib/api";

const bot: BriefSubscription = {
  id: "s1", conn_id: "8233e4fd", name: "theLook — Day Briefing", period: "day", send_cron: "0 8 * * *",
  content: "briefing", trigger_id: "", bot_id: "sb_1", channel: "#ask_aughor", enabled: false,
} as BriefSubscription;
const trigger: BriefSubscription = { ...bot, id: "s2", name: "Weekly alerts", bot_id: undefined, channel: undefined, trigger_id: "t1" };

const api = vi.hoisted(() => ({
  getBriefSubscriptions: vi.fn(async () => [] as BriefSubscription[]),
  getActionTriggers: vi.fn(async () => []),
  updateBriefSubscription: vi.fn(async () => ({})),
  createBriefSubscription: vi.fn(), deleteBriefSubscription: vi.fn(), testBriefSubscription: vi.fn(),
}));
vi.mock("@/lib/api", async (importOriginal) => ({ ...(await importOriginal<typeof import("@/lib/api")>()), ...api }));

import { BriefSchedule } from "./BriefSchedule";

describe("a scheduled Briefing's channel", () => {
  it("is changed in place on a row that posts through a Slack bot, and nothing else about the row changes", async () => {
    // 2026-12-15: #ask_aughor was renamed in Slack; the row offered only Resume, Send a test and Remove.
    api.getBriefSubscriptions.mockResolvedValueOnce([bot, trigger]).mockResolvedValue([{ ...bot, channel: "#ask_pramanyx" }]);
    render(<BriefSchedule connId="8233e4fd" />);
    // only the Slack-bot row offers it: a trigger row's destination is its trigger
    expect(await screen.findAllByRole("button", { name: "Change channel" })).toHaveLength(1);

    fireEvent.click(screen.getByRole("button", { name: "Change channel" }));
    const box = screen.getByLabelText("Slack channel") as HTMLInputElement;
    expect(box.value).toBe("#ask_aughor");
    expect(screen.getByRole("button", { name: "Save channel" })).toBeDisabled();   // unchanged is not a save
    change(box, { target: { value: "#ask_pramanyx " } });
    fireEvent.click(screen.getByRole("button", { name: "Save channel" }));

    await waitFor(() => expect(api.updateBriefSubscription).toHaveBeenCalledTimes(1));
    expect(api.updateBriefSubscription).toHaveBeenCalledWith("s1", expect.objectContaining({
      channel: "#ask_pramanyx", enabled: false, period: "day", send_cron: "0 8 * * *", content: "briefing", name: bot.name,
    }));
    expect(await screen.findByText("Now goes to #ask_pramanyx.")).toBeInTheDocument();
    expect(screen.queryByLabelText("Slack channel")).toBeNull();
  });

  it("closes without saving on Cancel", async () => {
    api.updateBriefSubscription.mockClear();
    api.getBriefSubscriptions.mockResolvedValue([bot]);
    render(<BriefSchedule connId="8233e4fd" />);
    fireEvent.click(await screen.findByRole("button", { name: "Change channel" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByLabelText("Slack channel")).toBeNull();
    expect(api.updateBriefSubscription).not.toHaveBeenCalled();
  });
});

describe("Workspace schedule", () => {
  it("can save one in-app issue without an external trigger and run it for the selected team", async () => {
    const row = { ...trigger, id: "w1", name: "Daily trade", trigger_id: "", content: "briefing" as const,
      period: "day" as const, workspace_wide: true, workspace_id: "retail", enabled: true };
    api.getBriefSubscriptions.mockResolvedValueOnce([]).mockResolvedValue([row]);
    api.createBriefSubscription.mockResolvedValue(row);
    api.testBriefSubscription.mockResolvedValue({ status: "ok", sent: false });
    const refresh = vi.fn();
    render(<BriefSchedule workspaceId="retail" connId="8233e4fd" daily cadence="day" group="sales"
      team="Sales" onGenerated={refresh} />);
    change(await screen.findByPlaceholderText("Name this schedule"), { target: { value: "Daily trade" } });
    expect(screen.getByLabelText("Destination")).toHaveValue("");
    fireEvent.click(screen.getByRole("button", { name: "Schedule it" }));
    const run = await screen.findByRole("button", { name: "Run now" });
    expect(api.createBriefSubscription).toHaveBeenCalledWith({ name: "Daily trade", trigger_id: "", period: "day",
      conn_id: "8233e4fd", content: "briefing", workspace_wide: true, workspace_id: "retail",
      send_cron: "0 8 * * *", enabled: true, briefing_group: "sales" });
    fireEvent.click(run);
    await screen.findByText("Workspace edition saved.");
    expect(api.testBriefSubscription).toHaveBeenCalledWith("w1");
    expect(refresh).toHaveBeenCalledOnce();
  });
});
