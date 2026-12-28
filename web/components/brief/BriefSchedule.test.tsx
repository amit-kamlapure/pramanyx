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

describe("generated briefing approval", () => {
  const owner = "finance@example.invalid";
  const approval = { owner_id: owner, state: "pending" as const, scope: "reviewed",
    approved_at: "", approved_by: "", assigned_by: "admin@example.invalid", assigned_at: "" };
  const review = { owner, can_approve: true, can_assign: false, approved: false,
    revision: "reviewed", scope: ["Retail · orders"], audience: "Slack · #retail",
    period: "week", schedule: "0 8 * * 1", message: "Waiting for approval." };

  it("schedules immediately while holding a new in-app publication for approval", async () => {
    const row: BriefSubscription = { ...trigger, enabled: true, trigger_id: "", workspace_id: "retail",
      workspace_wide: true, approval: { ...approval, state: "unassigned", owner_id: "", assigned_by: "" } };
    api.getBriefSubscriptions.mockResolvedValueOnce([]).mockResolvedValue([row]);
    api.createBriefSubscription.mockResolvedValue(row);
    api.testBriefSubscription.mockClear();
    render(<BriefSchedule workspaceId="retail" connId={row.conn_id} cadence="week" />);
    change(await screen.findByPlaceholderText("Name this schedule"), { target: { value: row.name } });
    fireEvent.click(screen.getByRole("button", { name: "Schedule it" }));
    expect(await screen.findByText(/Scheduled\. An administrator must appoint/)).toBeVisible();
    expect(api.createBriefSubscription).toHaveBeenLastCalledWith(expect.objectContaining({
      enabled: true, name: row.name, content: "briefing", workspace_wide: true,
    }));
    expect(screen.getByText("Owner needed for publication")).toBeVisible();
    expect(screen.getByRole("button", { name: "Pause" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Run now" })).toBeDisabled();
    expect(api.testBriefSubscription).not.toHaveBeenCalled();
  });

  it("shows an unknown owner until appointment, then waits for the owner to approve", async () => {
    const request = vi.fn().mockResolvedValueOnce(Response.json({ ...review, owner: "", owner_unknown: true,
      can_approve: false, can_assign: true, message: "Owner unknown. This schedule can continue unchanged." }))
      .mockResolvedValueOnce(Response.json({ ...review, can_approve: false, can_assign: true }));
    vi.stubGlobal("fetch", request);
    try {
      api.getBriefSubscriptions.mockResolvedValueOnce([{ ...bot, enabled: true, approval: {
        ...approval, owner_id: "", assigned_by: "", state: "legacy",
      } }]).mockResolvedValue([{ ...bot, enabled: true, approval }]);
      render(<BriefSchedule connId={bot.conn_id} />);
      expect(await screen.findByText("Owner unknown")).toBeVisible();
      expect(screen.getByText("Send a test")).toBeEnabled();
      fireEvent.click(screen.getByText("Review approval"));
      expect(await screen.findByText("Unknown")).toBeVisible();
      expect(screen.queryByText("Approve schedule")).toBeNull();
      change(screen.getByLabelText("Publication owner"), { target: { value: owner } });
      fireEvent.click(screen.getByText("Assign owner"));
      expect(await screen.findByText(`Awaiting approval · ${owner}`)).toBeVisible();
      expect(screen.getByText("Send a test")).toBeDisabled();
      expect(screen.queryByText("Owner unknown")).toBeNull();
      expect(JSON.parse(request.mock.calls[1][1].body)).toEqual({ action: "assign", owner, revision: "reviewed" });
    } finally { vi.unstubAllGlobals(); }
  });

  it("sends only the reviewed revision and holds manual sends until approval", async () => {
    const fetchReview = vi.fn().mockResolvedValueOnce(Response.json(review))
      .mockResolvedValueOnce(Response.json({ ...review, approved: true, message: "Approved." }));
    vi.stubGlobal("fetch", fetchReview);
    try {
      api.getBriefSubscriptions.mockResolvedValueOnce([{ ...bot, approval }])
        .mockResolvedValue([{ ...bot, approval: { ...approval, state: "approved" } }]);
      render(<BriefSchedule connId={bot.conn_id} />);
      expect(await screen.findByText("Send a test")).toBeDisabled();
      fireEvent.click(screen.getByText("Review approval"));
      expect(await screen.findByText("Retail · orders")).toBeVisible();
      expect(screen.queryByLabelText("Publication owner")).toBeNull();
      fireEvent.click(screen.getByText("Approve schedule"));
      await waitFor(() => expect(screen.getByText("Send a test")).toBeEnabled());
      expect(JSON.parse(fetchReview.mock.calls[1][1].body)).toEqual({ action: "approve", revision: "reviewed" });
    } finally { vi.unstubAllGlobals(); }
  });

  it("closes stale reviews without approving the replacement audience", async () => {
    const request = vi.fn().mockResolvedValueOnce(Response.json(review))
      .mockResolvedValueOnce(Response.json({ detail: "Audience changed." }, { status: 409 }));
    vi.stubGlobal("fetch", request);
    try {
      api.getBriefSubscriptions.mockResolvedValue([{ ...bot, approval }]);
      render(<BriefSchedule connId={bot.conn_id} />);
      fireEvent.click(await screen.findByText("Review approval"));
      fireEvent.click(await screen.findByText("Approve schedule"));
      expect(await screen.findByRole("alert")).toHaveTextContent("Audience changed.");
      expect(screen.queryByText("Approve schedule")).toBeNull();
      expect(request).toHaveBeenCalledTimes(2);
    } finally { vi.unstubAllGlobals(); }
  });
});
