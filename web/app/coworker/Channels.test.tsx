// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, change, fireEvent, optionsOf, render, screen, waitFor, within } from "@/lib/testing";
import type { MissionChannel, MissionDiscussion } from "@/lib/record";
import { setActiveWorkspace } from "@/lib/workspace";
import { Channels } from "./Channels";
import { unread } from "@/components/missions/channelState";

const access = vi.hoisted(() => ({ ready: true, workspace: "shop", scope: "org/ana/shop", canWrite: true, canAnalyze: true, allows: (tool: string) => !!tool }));
vi.mock("@/lib/profiles", () => ({ useExperience: () => access }));
const first = { id: "root", by: "user:sam", sender: "user:sam", at: "2026-01-01T12:00:00Z", ref: "m",
  revision: 1, text: "Why did service slip?", channel: "Ops" };
const incoming = first.at + "/" + first.id;
const privatePath = "/record/private-channels/orders";
const people = [{ id: "user:sam", name: "Sam Lee" }, { id: "user:leo", name: "Leo West" }];
const direct: MissionChannel = { private: true, id: "dm", mission: "dm", reader: "dm-reader", name: "General",
  connections: ["orders"], title: "Sam Lee", members: ["user:ana", "user:sam"],
  sender: first.sender, at: first.at, preview: "Revised estimate", incoming };
let inbox: { people: typeof people; channels: MissionChannel[] };
let data: MissionDiscussion;
let writes: Record<string, unknown>[];
const button = (name: string | RegExp) => screen.getByRole("button", { name });
const fill = (label: string, value: string) => change(screen.getByLabelText(label), { target: { value } });

beforeEach(() => {
  setActiveWorkspace("shop");
  access.canWrite = true;
  inbox = { people: [], channels: [] };
  writes = [];
  data = { audience: "token", reader: "reader", mission: "m", by: "user:ana", limited: false,
    members: ["user:ana", "user:sam"], comparisons: [], posts: [first],
    channels: [{ id: "g", name: "General" }, { id: "ops", name: "Ops" }] };
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    const path = new URL(url).pathname;
    if (!init?.method && (path.endsWith("/mission-channels") || path.endsWith("/discussion") || path.startsWith(privatePath))) {
      expect(new Headers(init?.headers).get("X-Pramanyx-Workspace")).toBe("shop");
    }
    if (init?.method === "POST") {
      const body = JSON.parse(String(init.body));
      writes.push({ path, ...body });
      if (path === privatePath) {
        const id = body.members.length > 1 ? "group" : "dm";
        inbox.channels = [{ ...direct, id, mission: id, members: [data.by, ...body.members], title: body.title || direct.title }];
        return Response.json({ id });
      }
      if (body.kind === "channel") data.channels.push({ id: "new", name: body.channel });
      else data.posts.push({ ...first, ...body, id: "reply", sender: data.by, by: data.by });
      return Response.json({ saved: true });
    }
    if (path === privatePath) return Response.json(inbox);
    const chat = inbox.channels.find(c => path === privatePath + "/" + c.id);
    if (chat) return Response.json({ ...data, mission: chat.id, reader: chat.reader, members: chat.members,
      channels: [{ id: chat.id, name: chat.name }], posts: data.posts.filter(p=>p.channel === chat.name) });
    if (path.endsWith("/mission-channels")) {
      expect(new URL(url).searchParams.get("connection_id")).toBe("orders");
      return Response.json({ channels: data.channels.map(c => ({ ...c, title: "Order delays",
        connections: ["orders"], mission: "m", reader: "reader", members: data.members,
        preview: c.id === "ops" ? first.text : "", sender: first.sender, incoming: c.id === "ops" ? incoming : "" })) });
    }
    if (path.endsWith("/discussion")) return Response.json(data);
    if (path.endsWith("/history")) return Response.json({ events: [
      { kind: "run", review: "verified", label: "Order totals" }, { kind: "run", status: "Withheld" },
    ] });
    if (path.endsWith("/reviews/verified")) return Response.json({ id: "verified", name: "Order totals",
      status: "Review required", revision: 3, evidence: 2, timeline: [{ source: { conn_id: "orders" } }],
      rule: { count: "1" }, fields: { count: { value: "1" } }, facts: [] });
    throw Error("Unexpected request " + url);
  });
});

afterEach(() => {
  act(() => setActiveWorkspace(null));
  vi.unstubAllGlobals();
  localStorage.clear();
  window.history.replaceState({}, "", "/");
});

async function open() {
  render(<Channels conn="orders" />);
  fireEvent.click(await screen.findByRole("button", { name: /# Ops/ }));
  await screen.findByTestId("mission-thread");
}

it("searches previews and keeps read positions private per audience and reader", async () => {
  render(<Channels conn="orders" />);
  await screen.findByText("Unread · 1");
  fill("Search channels", "service slip");
  expect(screen.queryByText("# General")).toBeNull();
  fireEvent.click(button(/# Ops/));
  fireEvent.click(await screen.findByRole("button", { name: "Mark channel read" }));
  expect(unread("reader", "ops", incoming)).toBe(false);
  expect(unread("other", "ops", incoming)).toBe(true);
  expect(unread("reader", "g", incoming)).toBe(true);
  expect(JSON.stringify(localStorage)).not.toContain(first.text);
  fireEvent.click(button("All channels"));
  await screen.findByText("Unread · 0");
  expect(writes).toEqual([]);
});

it("refreshes during a draft and threads the reply on the selected root only", async () => {
  await open();
  fireEvent.click(button("Reply"));
  fill("Mission message", "Follow up");
  expect(screen.getByLabelText("Mission channel")).toBeDisabled();
  data.posts.push({ ...first, id: "another", text: "New question" });
  fireEvent(document, new Event("visibilitychange"));
  await screen.findByText("New question");
  expect(screen.getByLabelText("Mission message")).toHaveValue("Follow up");
  fireEvent.click(button("Post reply"));
  const root = screen.getAllByTestId("channel-thread")[0];
  expect(await within(root).findByText("Follow up")).toBeVisible();
  expect(writes).toEqual([{ path: "/record/missions/m/discussion", audience: "token", channel: "Ops",
    text: "Follow up", kind: "message", reply_to: "root" }]);
});

it("creates channels through the selected mission and updates the deep link", async () => {
  const firstView = render(<Channels conn="orders" />);
  fireEvent.click(await screen.findByRole("button", { name: "New channel" }));
  fill("Channel mission", "g");
  await screen.findByLabelText("Channel name");
  fill("Channel name", "Shipping");
  fireEvent.click(button("Create channel"));
  await waitFor(() => expect(location.search).toContain("missionChannel=new"));
  expect(location.search).toContain("view=channels");
  firstView.unmount();
  render(<Channels conn="orders" />);
  expect(await screen.findByLabelText("Mission channel")).toHaveTextContent("Shipping");
  expect(screen.queryByText(first.text)).toBeNull();
  expect(writes).toEqual([{ path: "/record/missions/m/discussion", kind: "channel", audience: "token", channel: "Shipping" }]);
});

it("does not show another channel or compose on an unavailable deep link", async () => {
  window.history.replaceState({}, "", "/coworker?missionChannel=withheld");
  render(<Channels conn="orders" />);
  expect(await screen.findByRole("alert")).toHaveTextContent("unavailable");
  expect(screen.queryByText(first.text)).toBeNull();
  expect(writes).toEqual([]);
});

it("checks the linked private review and submits its exact revision outside chat", async () => {
  await open();
  fireEvent.click(button("Approvals"));
  fireEvent.click(await screen.findByRole("button", { name: "Review Order totals" }));
  fireEvent.click(await screen.findByRole("button", { name: "Approve #3" }));
  await screen.findByText("Review approved");
  expect(writes).toEqual([{ path: "/catalog/fabric/reviews/verified", op: "approve", revision: 3, reason: "" }]);
});

it("withholds creation, messaging and approvals for readers", async () => {
  access.canWrite = false;
  await open();
  expect(screen.queryByText("Approvals")).toBeNull();
  expect(screen.queryByText("Reply")).toBeNull();
  expect(screen.queryByLabelText("Mission message")).toBeNull();
  fireEvent.click(button("All channels"));
  await screen.findByText("Unread · 1");
  expect(screen.queryByText("New channel")).toBeNull();
  expect(screen.queryByText("New message")).toBeNull();
});

const deepLink = "/coworker?conn=orders&view=channels&missionChannel=ops";
const denied = (detail: string) => Response.json({ detail }, { status: 403 });
const noWorkspace = () => denied("Select an available workspace to use benchmarks.");

it("waits for the profile workspace before restoring the linked channel", async () => {
  window.history.replaceState({}, "", deepLink);
  setActiveWorkspace(null);
  const fetch = vi.fn(globalThis.fetch);
  vi.stubGlobal("fetch", fetch);
  render(<Channels conn="orders" />);
  expect(screen.getByRole("status")).toHaveTextContent("Opening your workspace");
  act(() => setActiveWorkspace("other"));
  expect(fetch).not.toHaveBeenCalled();
  act(() => setActiveWorkspace("shop"));
  expect(await screen.findByLabelText("Mission channel")).toHaveTextContent("Ops");
  expect(location.search).toContain("missionChannel=ops");
  expect(fetch).toHaveBeenCalledTimes(3);
  act(() => setActiveWorkspace("other"));
  expect(screen.queryByText(first.text)).toBeNull();
});

it("restores a deep link on a transient workspace 403 for both list and thread", async () => {
  window.history.replaceState({}, "", deepLink);
  const original = globalThis.fetch;
  const paths = new Set<string>();
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    if (!paths.has(url)) {
      paths.add(url);
      return noWorkspace();
    }
    return original(url, init);
  });
  vi.stubGlobal("fetch", fetch);
  render(<Channels conn="orders" />);
  expect(await screen.findByLabelText("Mission channel")).toHaveTextContent("Ops");
  expect(fetch).toHaveBeenCalledTimes(6);
  expect(screen.queryByRole("alert")).toBeNull();
  expect(location.search).toContain("missionChannel=ops");
});

it("discards a late 403 from a prior workspace mount after the new request succeeds", async () => {
  window.history.replaceState({}, "", deepLink);
  let finish!: (value: Response) => void;
  const delayed = new Promise<Response>(resolve => { finish = resolve; });
  const fetch = vi.fn(globalThis.fetch).mockReturnValueOnce(delayed);
  vi.stubGlobal("fetch", fetch);
  render(<Channels conn="orders" />);
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
  act(() => setActiveWorkspace(null));
  expect(fetch.mock.calls[0][1]?.signal?.aborted).toBe(true);
  act(() => setActiveWorkspace("shop"));
  expect(await screen.findByText(first.text)).toBeVisible();
  await act(async () => { finish(noWorkspace()); await delayed; });
  expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.getByLabelText("Mission channel")).toHaveTextContent("Ops");
});

it("does not automatically retry a permission denial or reveal stale text on manual retry", async () => {
  const fetch = vi.fn(globalThis.fetch);
  vi.stubGlobal("fetch", fetch);
  await open();
  fetch.mockResolvedValueOnce(denied("Only current mission participants can open this discussion."));
  fireEvent.click(button("Refresh thread"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Only current mission participants");
  expect(fetch).toHaveBeenCalledTimes(4);
  expect(screen.queryByText(first.text)).toBeNull();
  fetch.mockReturnValueOnce(new Promise(() => {}));
  fireEvent.click(button("Retry"));
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(5));
  expect(screen.queryByText(first.text)).toBeNull();
  expect(screen.queryByLabelText("Mission message")).toBeNull();
});

it("shows an actionable workspace error after one bounded retry", async () => {
  window.history.replaceState({}, "", deepLink);
  const fetch = vi.fn(async () => noWorkspace());
  vi.stubGlobal("fetch", fetch);
  render(<Channels conn="orders" />);
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Select an available workspace and try again.");
  expect(alert).not.toHaveTextContent(/benchmarks|\.\./);
  expect(fetch).toHaveBeenCalledTimes(4);
});

it("uses the connection channel without creating a mission or exposing approval actions", async () => {
  data = { ...data, mission: "orders", members: [], posts: [] };
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    const path = new URL(url).pathname;
    if (path === privatePath) return Response.json(inbox);
    if (path.endsWith("/mission-channels")) return Response.json({ channels: [
      { id: "g", name: "General", team: true, mission: "orders", title: "Team", reader: "reader",
        members: [], connections: ["orders"], incoming: "", preview: "", sender: "" },
    ] });
    expect(path).toBe("/record/team-channels/orders");
    if (init?.method === "POST") {
      const body = JSON.parse(String(init.body));
      writes.push(body);
      data.posts.push({ ...first, ...body, id: "message", sender: data.by, by: data.by, revision: 0 });
      return Response.json({ saved: true });
    }
    return Response.json(data);
  });
  render(<Channels conn="orders" />);
  fireEvent.click(await screen.findByRole("button", { name: /# General/ }));
  const input = await screen.findByLabelText("Team message");
  expect(screen.queryByText("Approvals")).toBeNull();
  expect(screen.queryByText("Open mission")).toBeNull();
  expect(screen.queryByText("Ask agent for status")).toBeNull();
  fill("Team message", "Reconcile invoices");
  fireEvent.keyDown(input, { key: "Enter" });
  await screen.findByText("Reconcile invoices");
  expect(writes).toEqual([{ audience: "token", channel: "General", kind: "message", text: "Reconcile invoices" }]);
  expect(screen.queryByText("Mission v0")).toBeNull();
});

it("finds private chats by participant and preview, filters unread and excludes them from mission creation", async () => {
  inbox = { people, channels: [direct, { ...direct, id: "group", mission: "group", title: "Dispatch",
    members: [...direct.members, "user:leo"], preview: "Shipment manifest", incoming: "" }] };
  render(<Channels conn="orders" />);
  await screen.findByText("Unread · 2");
  fill("Search channels", "west");
  expect(button(/Private group Dispatch/)).toHaveTextContent("Shipment manifest");
  expect(screen.queryByText("# General")).toBeNull();
  fill("Search channels", "revised estimate");
  expect(button(/Direct Sam Lee/)).toHaveTextContent("Unread");
  expect(screen.queryByText("Dispatch")).toBeNull();
  fill("Search channels", "general");
  expect(screen.queryByText("Revised estimate", { exact: false })).toBeNull();
  fill("Search channels", "");
  fireEvent.click(button("Private"));
  fireEvent.click(button("Unread · 1"));
  expect(screen.queryByText("# Ops")).toBeNull();
  expect(screen.queryByText("Dispatch")).toBeNull();
  fireEvent.click(button("New channel"));
  expect(optionsOf(screen.getByLabelText("Channel mission")).map(o => o.text)).toEqual(["Select mission", "Order delays"]);
  fireEvent.click(button(/Direct Sam Lee/));
  await screen.findByTestId("mission-thread");
  expect(screen.getByRole("heading", { name: "Sam Lee" })).toBeVisible();
  expect(screen.queryByText("Approvals")).toBeNull();
  expect(screen.queryByText("Open mission")).toBeNull();
  expect(screen.queryByLabelText("Channel name")).toBeNull();
  expect(screen.queryByText("Ask agent for status")).toBeNull();
  fireEvent.click(button("All channels"));
  await screen.findByText("Unread · 1");
  expect(button("Private")).toHaveAttribute("aria-pressed", "true");
  expect(screen.queryByText("# Ops")).toBeNull();
});

async function newMessage() {
  render(<Channels conn="orders" />);
  await screen.findByText("Unread · 1");
  fireEvent.click(button("New message"));
  return screen.findByRole("dialog", { name: "New message" });
}

it("opens a direct message by server id, never sends a discarded group title and restores its deep link", async () => {
  inbox.people = people;
  const dialog = await newMessage();
  expect(button("Open direct message")).toBeDisabled();
  fireEvent.click(within(dialog).getByRole("checkbox", { name: "Sam Lee" }));
  fireEvent.click(within(dialog).getByRole("checkbox", { name: "Leo West" }));
  fill("Group name (optional)", "Discarded");
  fireEvent.click(button("Remove Leo West"));
  expect(screen.queryByLabelText("Group name (optional)")).toBeNull();
  fireEvent.click(button("Open direct message"));
  await screen.findByTestId("mission-thread");
  expect(writes).toEqual([{ path: privatePath, members: ["user:sam"] }]);
  expect(location.search).toContain("missionChannel=dm");
  expect(location.search).toContain("conn=orders");
  expect(location.search).toContain("view=channels");
  act(() => setActiveWorkspace(null));
  act(() => setActiveWorkspace("shop"));
  expect(await screen.findByRole("heading", { name: "Sam Lee" })).toBeVisible();
  expect(writes).toHaveLength(1);
});

it("keeps recipients across searches and opens the named group through the existing reader", async () => {
  inbox.people = people;
  await newMessage();
  fill("Search people", "sam");
  fireEvent.click(screen.getByRole("checkbox", { name: "Sam Lee" }));
  fill("Search people", "leo");
  expect(button("Remove Sam Lee")).toBeVisible();
  fireEvent.click(screen.getByRole("checkbox", { name: "Leo West" }));
  fill("Group name (optional)", "  Dispatch  ");
  fireEvent.click(button("Open group chat"));
  expect(await screen.findByRole("heading", { name: "Dispatch" })).toBeVisible();
  expect(writes).toEqual([{ path: privatePath, members: ["user:sam", "user:leo"], title: "Dispatch" }]);
  expect(location.search).toContain("missionChannel=group");
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("explains an empty local directory and returns keyboard focus to New message", async () => {
  const dialog = await newMessage();
  expect(dialog).toHaveTextContent("No other people are available");
  expect(screen.queryByRole("checkbox")).toBeNull();
  fireEvent.keyDown(dialog, { key: "Escape" });
  await waitFor(() => expect(button("New message")).toHaveFocus());
  expect(writes).toEqual([]);
});

it("keeps the shared list available when private conversations require sign-in", async () => {
  const read = globalThis.fetch;
  vi.stubGlobal("fetch", (url: string, init?: RequestInit) => new URL(url).pathname === privatePath
    ? denied("Sign in as an active coworker to use private conversations.") : read(url, init));
  render(<Channels conn="orders" />);
  await screen.findByText(/Sign in as an active coworker/);
  expect(button(/# Ops/)).toBeEnabled();
  expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.queryByText("New message")).toBeNull();
});

it("hides private data during refresh, denial and retry, without losing shared channels", async () => {
  inbox = { people, channels: [direct] };
  render(<Channels conn="orders" />);
  await screen.findByText("Unread · 2");
  let finish!: (response: Response) => void;
  const read = globalThis.fetch;
  vi.stubGlobal("fetch", (url: string, init?: RequestInit) => new URL(url).pathname === privatePath
    ? new Promise<Response>(resolve => { finish = resolve; }) : read(url, init));
  fireEvent.click(button("Refresh channels"));
  await screen.findByText("# Ops");
  expect(screen.queryByText(/Revised estimate/)).toBeNull();
  expect(button("New message")).toBeDisabled();
  await act(async () => finish(denied("Private access changed.")));
  expect(await screen.findByRole("alert")).toHaveTextContent("Private access changed");
  expect(screen.queryByText(/Revised estimate/)).toBeNull();
  fireEvent.click(button("Retry"));
  await screen.findByText("# Ops");
  expect(screen.queryByText(/Revised estimate/)).toBeNull();
  await act(async () => finish(Response.json({ people: [], channels: [] })));
  await screen.findByText("Unread · 1");
  expect(screen.queryByText(/Revised estimate/)).toBeNull();
});

it("pins a favourite for this reader without storing the title, participants or preview", async () => {
  inbox = { people, channels: [{ ...direct, at: "" }] };
  render(<Channels conn="orders" />);
  await screen.findByText("Unread · 2");
  fireEvent.click(button("Add to favourites · Sam Lee"));
  expect(button("Remove from favourites · Sam Lee")).toBeVisible();
  const rows = screen.getAllByRole("button", { name: /Direct Sam Lee|# Ops/ });
  expect(rows[0]).toHaveTextContent("Sam Lee");
  expect(JSON.stringify(localStorage)).not.toMatch(/Sam Lee|user:sam|Revised estimate/);
  fireEvent.click(button("Refresh channels"));
  await screen.findByRole("button", { name: "Remove from favourites · Sam Lee" });
  inbox.channels = [{ ...direct, reader: "other-reader" }];
  fireEvent.click(button("Refresh channels"));
  await screen.findByRole("button", { name: "Add to favourites · Sam Lee" });
});

it("distinguishes people with the same name and preserves the selection after a failed write", async () => {
  inbox.people = [...people, { id: "user:lee", name: "Sam Lee" }];
  await newMessage();
  expect(screen.getByRole("checkbox", { name: "Sam Lee · sam" })).toBeEnabled();
  fill("Search people", "user:lee");
  fireEvent.keyDown(screen.getByLabelText("Search people"), { key: "Enter" });
  expect(screen.getByRole("checkbox", { name: "Sam Lee · lee" })).toBeChecked();
  const fetch = vi.fn(globalThis.fetch).mockResolvedValueOnce(denied("Check membership and try again."));
  vi.stubGlobal("fetch", fetch);
  fireEvent.click(button("Open direct message"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Check membership");
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(screen.getByRole("checkbox", { name: "Sam Lee · lee" })).toBeChecked();
  fireEvent.click(button("Open direct message"));
  await screen.findByTestId("mission-thread");
  expect(writes).toEqual([{ path: privatePath, members: ["user:lee"] }]);
});

it("ignores a late private creation when the workspace has changed", async () => {
  inbox.people = people;
  await newMessage();
  fireEvent.click(screen.getByRole("checkbox", { name: "Sam Lee" }));
  let finish!: (response: Response) => void;
  const pending = new Promise<Response>(resolve => { finish = resolve; });
  const fetch = vi.fn(globalThis.fetch).mockReturnValueOnce(pending);
  vi.stubGlobal("fetch", fetch);
  fireEvent.click(button("Open direct message"));
  expect(button("Open direct message")).toBeDisabled();
  expect(button("Cancel")).toBeDisabled();
  act(() => setActiveWorkspace("other"));
  expect(screen.queryByRole("dialog")).toBeNull();
  await act(async () => { finish(Response.json({ id: "dm" })); await pending; });
  expect(location.search).not.toContain("missionChannel");
  expect(fetch).toHaveBeenCalledTimes(1);
});

it("keeps an unsent reply only in its own room while browsing Collab", async () => {
  await open();
  fireEvent.click(button("Reply"));
  fill("Mission message", "Review shipment");
  fireEvent.click(button("All channels"));
  fireEvent.click(await screen.findByRole("button", { name: /# General/ }));
  expect(await screen.findByLabelText("Mission message")).toHaveValue("");
  fill("Mission channel", "#Ops");
  expect(screen.getByLabelText("Mission message")).toHaveValue("Review shipment");
  expect(button("Post reply")).toBeVisible();
  expect(JSON.stringify(localStorage)).not.toContain("Review shipment");
  fireEvent.click(button("Post reply"));
  await screen.findByText("Review shipment");
  fireEvent.click(button("All channels"));
  fireEvent.click(await screen.findByRole("button", { name: /# Ops/ }));
  expect(await screen.findByLabelText("Mission message")).toHaveValue("");
  expect(writes).toHaveLength(1);
});

const auto = { id: "coworker", name: "Coworker", handle: "Coworker", purpose: "Route questions" };
const returnsAgent = { id: "ret", name: "Returns", handle: "Returns", purpose: "Refunds" };
const agentDM = { ...direct, agent: auto, title: "Coworker", id: "auto", mission: "auto", members: ["user:ana"] };

it("opens the imported root privately, protects the draft and restores the whole DM", async () => {
  inbox.channels = [agentDM];
  window.history.replaceState({}, "", "/coworker?view=channels&missionChannel=auto&missionMessage=auto.root");
  data.posts = [
    {...first, channel:"General", slack_root:true, text:"Executive briefing"},
    {...first, channel:"General", id:"a", reply_to:"root", text:"Saved reading"},
    {...first, channel:"General", id:"other", text:"Another question"},
  ];
  render(<Channels conn="orders" />);
  expect(await screen.findByText("Saved reading")).toBeVisible();
  expect(screen.queryByText("Another question")).toBeNull();
  fill("Private message","Which day?");
  expect(button("All messages")).toBeDisabled();
  fireEvent.click(button("Post reply"));
  await waitFor(()=>expect(writes[0]).toMatchObject({destination:"private", subject:"auto", reply_to:"root"}));
  await waitFor(()=>expect(button("All messages")).toBeEnabled());
  fireEvent.click(button("All messages"));
  expect(await screen.findByText("Another question")).toBeVisible();
  expect(location.search).not.toContain("missionMessage");
});

it("selects an agent with the keyboard and asks in the current room only", async () => {
  inbox.channels = [agentDM, { ...agentDM, id: "returns", mission: "returns", agent: returnsAgent, title: "Returns" }];
  await open();
  const composer = screen.getByLabelText("Mission message");
  fill("Mission message", "@ret");
  expect(await screen.findByRole("button", { name: "@Returns" })).toBeVisible();
  fireEvent.keyDown(composer, { key: "Tab" });
  expect(composer).toHaveValue("@Returns ");
  fill("Mission message", "@Returns How many?");
  fireEvent.click(button("Post message"));
  await waitFor(() => expect(writes).toHaveLength(1));
  expect(writes[0]).toMatchObject({path: "/record/collab/orders/ask", target: "ret", subject: "m",
    destination: "mission", channel: "Ops", audience: "token", text: "@Returns How many?"});
});

it("leaves code, email and ordinary mentions as human messages", async () => {
  inbox.channels = [agentDM];
  await open();
  fill("Mission message", "Use \`@Coworker\` or ask @sam via ana@Coworker");
  fireEvent.click(button("Post message"));
  await waitFor(() => expect(writes[0]).toMatchObject({path: "/record/missions/m/discussion", kind: "message"}));
});

it("opens a scoped agent DM from New message and asks without an @", async () => {
  inbox.channels = [agentDM];
  render(<Channels conn="orders" />);
  fireEvent.click(await screen.findByRole("button", { name: "New message" }));
  fireEvent.click(await screen.findByRole("button", { name: "Coworker Agent" }));
  await screen.findByLabelText("Private message");
  fill("Private message", "What changed?");
  fireEvent.click(button("Post message"));
  await waitFor(() => expect(writes[0]).toMatchObject({path: "/record/collab/orders/ask", target: "coworker",
    destination: "private", subject: "auto", text: "What changed?"}));
});

it("shows the public Coworker name and plain text in channel previews", async () => {
  inbox.channels = [{ ...direct, sender: "agent:Coworker", preview: "We counted **60 items**." }];
  render(<Channels conn="orders" />);
  expect(await screen.findByText("Coworker · We counted 60 items.")).toBeVisible();
});

it("keeps Coworker as the speaker and follow-up target when it routes to an agent", async () => {
  inbox.channels = [agentDM, { ...agentDM, id: "returns", mission: "returns", agent: returnsAgent, title: "Returns" }];
  data.posts[0] = { ...first, ask_connection: "orders" };
  data.posts.push({ ...first, id: "answer", reply_to: "root", answer_to: "root", sender: "agent:Coworker",
    agent: "ret", routed: true, text: "Customers returned 60 items." });
  await open();
  const article = screen.getByRole("article");
  expect(within(article).getByText("Coworker")).toBeVisible();
  expect(article).not.toHaveTextContent(/via Coworker|Returns|Agent/);
  fireEvent.click(button("Reply in thread (1)"));
  expect(screen.getByText("Ask Coworker")).toBeVisible();
  fill("Mission message", "What about March?");
  fireEvent.click(button("Post reply"));
  await waitFor(() => expect(writes[0]).toMatchObject({ target: "coworker", reply_to: "root" }));
});

it("lets people reply without invoking the thread's agent", async () => {
  inbox.channels = [agentDM];
  data.posts[0] = { ...first, ask_connection: "orders" };
  data.posts.push({ ...first, id: "answer", reply_to: "root", answer_to: "root", sender: "agent:Coworker",
    agent: "coworker", text: "The carrier changed." });
  await open();
  expect(screen.getByRole("article")).not.toHaveTextContent("Agent");
  fireEvent.click(button("Reply in thread (1)"));
  fireEvent.click(button("Reply without agent"));
  fill("Mission message", "Thanks Sam");
  fireEvent.click(button("Post reply"));
  await waitFor(() => expect(writes[0]).toMatchObject({ path: "/record/missions/m/discussion", reply_to: "root" }));
});

it("keeps the answer inline and groups supporting notes without repeating a single number", async () => {
  data.posts.push({ ...first, id: "answer", reply_to: "root", sender: "agent:Returns", agent: "returns",
    text: "Customers returned 60 items.", details: "- **Metric:** Returned items\n- **Scope:** Shop",
    receipt: "abc", sources: ["order_items"], grid: { columns: ["returned_items"], rows: [[60]] } });
  await open();
  expect(screen.getByText("Customers returned 60 items.")).toBeVisible();
  const summary = screen.getByText("How I checked");
  expect(summary.closest("details")).not.toHaveAttribute("open");
  fireEvent.click(summary);
  expect(screen.getByText("Metric")).toBeVisible();
  expect(screen.getByText("Order items")).toBeVisible();
  const receipt = screen.getByRole("link", {name:"View evidence · abc"});
  expect(receipt).toBeVisible();
  expect(receipt).toHaveAttribute("href", "/receipt/abc");
  expect(screen.queryByRole("table")).toBeNull();
});

it("keeps comparison rows available and omits unverified results", async () => {
  const p = { ...first, id: "answer", reply_to: "root", sender: "agent:Returns", agent: "returns",
    text: "Two countries tied.", grid: { columns: ["country", "order_count"], rows: [["Germany", 122], ["USA", 122]] } };
  data.posts.push(p, { ...p, id: "failed", unverified: true, receipt: "def",
    text: "I couldn’t verify the count.", details: "Provisional total" });
  await open();
  fireEvent.click(screen.getByText("How I checked"));
  fireEvent.click(screen.getByText("Request details"));
  expect(screen.getAllByRole("table")).toHaveLength(1);
  expect(screen.getByRole("columnheader", { name: "Order count" })).toBeVisible();
  expect(screen.queryByText("Provisional total")).toBeNull();
});

it("reuses the request id on a lost response and resets it after success", async () => {
  inbox.channels = [agentDM];
  await open();
  const original = globalThis.fetch;
  let lost = true;
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    if (init?.method === "POST" && url.endsWith("/ask")) {
      writes.push(JSON.parse(String(init.body)));
      if (lost) {
        lost = false;
        throw new Error("Connection interrupted");
      }
      return Response.json({ saved: true });
    }
    return original(url, init);
  });
  const question = "@Coworker How many?";
  fill("Mission message", question);
  fireEvent.click(button("Post message"));
  await waitFor(() => {
    expect(writes).toHaveLength(1);
    expect(screen.getByLabelText("Mission message")).toHaveValue(question);
    expect(button("Post message")).toBeEnabled();
  });
  fireEvent.click(button("Post message"));
  await waitFor(() => expect(writes).toHaveLength(2));
  expect(writes[1].request_id).toBe(writes[0].request_id);
  await waitFor(() => expect(screen.getByLabelText("Mission message")).toBeEnabled());
  fill("Mission message", question);
  await waitFor(() => expect(button("Post message")).toBeEnabled());
  fireEvent.click(button("Post message"));
  await waitFor(() => expect(writes).toHaveLength(3));
  expect(writes[2].request_id).not.toBe(writes[0].request_id);
});

it("offers the sender a retry after reopening an interrupted thread", async () => {
  inbox.channels = [agentDM];
  const retry_id = "a".repeat(32);
  data.posts.push({ ...first, by: data.by, sender: data.by, id: "pending", ask_connection: "orders",
    reply_to: first.id, addressed: "coworker", text: "And in June?", retry_id });
  await open();
  fireEvent.click(await screen.findByRole("button", { name: "Retry answer" }));
  await waitFor(() => expect(writes[0]).toMatchObject({ target: "coworker", reply_to: first.id,
    request_id: retry_id, text: "And in June?", subject: "m" }));
});
