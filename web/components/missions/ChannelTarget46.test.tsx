// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor, within } from "@/lib/testing";
import type { MissionChannel } from "@/lib/record";
import { setActiveWorkspace } from "@/lib/workspace";
import { ChannelReader } from "./MissionDiscussion";

vi.mock("@/lib/profiles", () => ({
  useExperience: () => ({ workspace: "lab46", canWrite: true, canAnalyze: false, allows: () => false }),
}));

const channel: MissionChannel = {
  id: "ops", name: "General", mission: "lab", title: "Team", members: [], connections: ["lab"],
  reader: "reader", incoming: "", at: "", sender: "", preview: "",
};
const root = { id: "root", at: "2026-01-01T00:00:00Z", text: "Start shift", by: "user:lead", sender: "user:lead" };
const reply = { ...root, id: "reply", at: "2026-01-01T00:01:00Z", reply_to: "root", text: "Shift reviewed" };
const reads: URL[] = [];
const writes: object[] = [];
let denied = false;

beforeEach(() => {
  setActiveWorkspace("lab46");
  history.replaceState(null, "", "/coworker?view=channels&missionChannel=ops&missionMessage=ops.reply");
  reads.length = writes.length = 0;
  denied = false;
  vi.stubGlobal("fetch", async (input: string, init: RequestInit) => {
    const url = new URL(input);
    expect(new Headers(init.headers).get("X-Pramanyx-Workspace")).toBe("lab46");
    if (init.method === "POST") {
      expect(url.pathname).toBe("/record/collab/lab/manage");
      writes.push(JSON.parse(String(init.body)));
      return Response.json({ changed: true });
    }
    reads.push(url);
    if (denied) return Response.json({ detail: "Message unavailable." }, { status: 404 });
    const linked = url.searchParams.get("target") === "ops.reply";
    return Response.json({
      audience: "fixture", mission: "lab", by: "user:reader", reader: "reader", members: [],
      channels: [{ id: "ops", name: "General", saved: [], following: [] }],
      limited: true, posts: linked ? [root, reply] : [root],
    });
  });
});

afterEach(() => {
  act(() => setActiveWorkspace(null));
  history.replaceState(null, "", "/");
  localStorage.clear();
  vi.unstubAllGlobals();
});

it.each([
  ["team", "/record/team-channels/lab"],
  ["private", "/record/private-channels/lab/lab"],
  ["mission", "/record/missions/lab/discussion"],
])("opens a %s result and drops stale content on a denied refresh", async (kind, path) => {
  render(<ChannelReader conn="lab" channel={{ ...channel, team: kind === "team", private: kind === "private" }}
    creating={false}>{null}</ChannelReader>);
  const text = await screen.findByText("Shift reviewed");
  expect(reads[0].pathname).toBe(path);
  if (kind === "mission") expect(reads[0].searchParams.get("compact")).toBe("true");
  expect(reads[0].searchParams.get("target")).toBe("ops.reply");
  const target = text.closest<HTMLElement>('[tabindex="-1"]')!;
  expect(target).toHaveFocus();
  fireEvent.click(within(target).getByRole("button", { name: "Mark read through here" }));
  await waitFor(() => expect(writes[0]).toMatchObject({ action: "read", post: "reply", destination: kind }));
  fireEvent.click(within(target).getByRole("button", { name: "Save message" }));
  await waitFor(() => expect(writes[1]).toMatchObject({ action: "save", post: "reply", active: true }));
  await waitFor(() => expect(reads.length).toBeGreaterThan(1));
  denied = true;
  fireEvent.click(screen.getByRole("button", { name: "Refresh thread" }));
  await screen.findByText(/Couldn’t refresh this channel/);
  expect(screen.queryByText("Shift reviewed")).toBeNull();
  expect(reads.every(url => url.searchParams.get("target") === "ops.reply")).toBe(true);
  expect(writes).toHaveLength(2);
});

it("retains the linked reply when opening and refreshing its thread", async () => {
  render(<ChannelReader conn="lab" channel={{ ...channel, team: true }} creating={false}>{null}</ChannelReader>);
  await screen.findByText("Shift reviewed");
  fireEvent.click(screen.getByRole("button", { name: /Reply in thread/ }));
  expect(location.search).toContain("missionMessage=ops.reply");
  fireEvent.click(screen.getByRole("button", { name: "Refresh thread" }));
  await waitFor(() => expect(reads.length).toBeGreaterThan(1));
  expect(reads.at(-1)?.searchParams.get("target")).toBe("ops.reply");
  expect(screen.getByText("Shift reviewed")).toBeVisible();
  expect(writes).toHaveLength(0);
});

it("does not send an unrelated channel link", async () => {
  history.replaceState(null, "", "/coworker?view=channels&missionChannel=ops&missionMessage=other.reply");
  render(<ChannelReader conn="lab" channel={{ ...channel, team: true }} creating={false}>{null}</ChannelReader>);
  await screen.findByText("Start shift");
  expect(reads[0].searchParams.has("target")).toBe(false);
});
