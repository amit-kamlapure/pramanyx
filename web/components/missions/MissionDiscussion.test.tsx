// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { change, fireEvent, render, screen, waitFor } from "@/lib/testing";
import type { MissionDetail } from "@/lib/record";
import { MissionDiscussion } from "./MissionDiscussion";
import { MissionHistory } from "./MissionHistory";

const access = vi.hoisted(() => ({ canWrite: true, canAnalyze: true, allows: (id: string) => id !== "blocked" }));
vi.mock("@/lib/profiles", () => ({ useExperience: () => access }));

const mission = { id: "m1", key: "mission:orders", scope: { connections: ["orders"] } } as MissionDetail;
const initial = () => ({
  mission: "m1", audience: "token", by: "user:ana", members: ["user:ana"], comparisons: [],
  channels: [{ id: "general", name: "General" }, { id: "ops", name: "Operations" }],
  posts: [{ id: "post", ref: "m1", revision: 1, channel: "General", sender: "user:ana", by: "user:ana",
    at: "2026-01-01T00:00:00Z", text: "General note" }],
});
let thread = initial();
let writes: { path: string; body: Record<string, unknown> }[];
let stale = false;
let conn = "orders";
beforeEach(() => {
  thread = initial();
  writes = [];
  stale = false;
  conn = "orders";
  access.canWrite = true;
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    const path = new URL(url).pathname;
    if (init?.method === "POST") {
      const body = init.body ? JSON.parse(String(init.body)) : {};
      writes.push({ path, body });
      if (body.kind === "channel") thread.channels.push({ id: "new", name: body.channel });
      if (body.kind === "handoff") thread.posts.push({ ...thread.posts[0], ...body, id: "second" });
      if (stale) return Response.json({ detail: "Review changed" }, { status: 409 });
      return Response.json({ saved: true, run: "review-1" });
    }
    if (path.endsWith("/discussion")) return Response.json(thread);
    if (path.endsWith("/history")) return Response.json({ events: [] });
    if (path.endsWith("/fabric")) return Response.json({ items: [{ id: "a", name: "Orders" }] });
    if (path.endsWith("/reviews/a")) return Response.json({ id: "a", name: "Orders", status: "Review required",
      evidence: 3, revision: 5, timeline: [{ source: { conn_id: conn } }], facts: [],
      rule: { total: "4" }, fields: { total: { value: "4", reason: "Verified" } } });
    if (path.endsWith("/inquiries")) return Response.json([]);
    throw new Error("Unexpected request " + path);
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
  window.history.replaceState({}, "", "/");
});
const button = (name: string) => screen.getByRole("button", { name });
const fill = (label: string, value: string) => change(screen.getByLabelText(label), { target: { value } });
const discussion = () => render(<MissionDiscussion m={mission} refresh={0} />);

it("creates an empty channel and stores a handoff only through the mission discussion", async () => {
  discussion();
  await screen.findByText("General note");
  fill("Mission channel", "");
  fill("Channel name", "Returns");
  fireEvent.click(button("Create channel"));
  await waitFor(() => expect(screen.getByLabelText("Mission channel")).toHaveTextContent("Returns"));
  expect(screen.queryByText("General note")).toBeNull();
  fireEvent.click(button("Link conversation"));
  const conversation = "https://github.com/org/repo/issues/4";
  fill("Conversation permalink", conversation);
  expect(screen.getByLabelText("Mission channel")).toBeDisabled();
  fill("Handoff summary", "Please review");
  fireEvent.click(button("Save handoff"));
  const link = await screen.findByRole("link", { name: /Open conversation on github.com/ });
  expect(link).toHaveAttribute("href", conversation);
  expect(link).toHaveAttribute("rel", "noopener noreferrer");
  const path = "/record/missions/m1/discussion";
  expect(writes).toEqual([
    { path, body: { kind: "channel", channel: "Returns", audience: "token" } },
    { path, body: { kind: "handoff", channel: "Returns", audience: "token", text: "Please review", conversation } },
  ]);
});

it("opens only the requested channel and protects a draft when the audience changes", async () => {
  window.history.replaceState({}, "", "/?tab=missions&id=m1&missionChannel=ops");
  discussion();
  expect(await screen.findByLabelText("Mission channel")).toHaveTextContent("Operations");
  fill("Mission message", "Unsent");
  thread.audience = "changed";
  fireEvent.click(button("Refresh thread"));
  expect(await screen.findByRole("alert")).toHaveTextContent("audience changed");
  expect(screen.queryByLabelText("Mission message")).toBeNull();
  expect(writes).toEqual([]);
});

it("does not silently fall back from a withheld channel to General", async () => {
  window.history.replaceState({}, "", "/?missionChannel=old");
  discussion();
  expect(await screen.findByRole("alert")).toHaveTextContent("unavailable");
  expect(screen.queryByText("General note")).toBeNull();
});

it("copies a return link without message text, participant names or the audience token", async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", Object.assign(Object.create(window.navigator), { clipboard: { writeText } }));
  discussion();
  fireEvent.click(await screen.findByRole("button", { name: "Copy channel link" }));
  await screen.findByRole("link", { name: "Channel link" });
  expect(writeText).toHaveBeenCalledWith(window.location.origin + "/?tab=missions&id=m1&missionChannel=general");
});

async function selectReview() {
  render(<MissionHistory m={mission} inquiry={vi.fn()} decision={vi.fn()} changed={vi.fn()} />);
  fireEvent.click(await screen.findByRole("button", { name: "Link work" }));
  await screen.findByText("General note");
  await waitFor(() => fill("Catalog review", "a"));
}

it("links an inquiry and uses the private approval card with the exact revision and a rejection reason", async () => {
  await selectReview();
  fireEvent.click(button("Run review and link inquiry"));
  const reject = await screen.findByRole("button", { name: "Reject #5" });
  expect(reject).toBeDisabled();
  fill("Reason for rejection", "Missing invoice");
  fireEvent.click(reject);
  await screen.findByText("Review rejected");
  expect(writes.map(w => w.path)).toEqual(["/record/missions/m1/reviews/a", "/catalog/fabric/reviews/a"]);
  expect(writes[1].body).toEqual({ op: "reject", reason: "Missing invoice", revision: 5 });
});

it("surfaces stale approval refusal without retrying", async () => {
  await selectReview();
  fireEvent.click(button("Inspect current review"));
  stale = true;
  fireEvent.click(await screen.findByRole("button", { name: "Approve #5" }));
  await screen.findByText("Review changed");
  expect(writes).toEqual([{ path: "/catalog/fabric/reviews/a", body: { op: "approve", reason: "", revision: 5 } }]);
});

it("approves only through the existing review endpoint", async () => {
  await selectReview();
  fireEvent.click(button("Inspect current review"));
  fireEvent.click(await screen.findByRole("button", { name: "Approve #5" }));
  await screen.findByText("Review approved");
  expect(writes).toEqual([{ path: "/catalog/fabric/reviews/a", body: { op: "approve", reason: "", revision: 5 } }]);
  expect(screen.queryByText("Approve #5")).toBeNull();
});

it("withholds review actions for a read-only user", async () => {
  access.canWrite = false;
  await selectReview();
  expect(screen.queryByText("Inspect current review")).toBeNull();
});

it("keeps unrelated connection evidence out of the mission", async () => {
  conn = "elsewhere";
  await selectReview();
  fireEvent.click(button("Inspect current review"));
  await screen.findByText("Review outside this mission.");
  expect(screen.queryByText("Approve #5")).toBeNull();
});
