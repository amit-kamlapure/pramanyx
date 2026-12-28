// @vitest-environment jsdom
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { StandaloneGuard } from "@/components/profiles/StandaloneGuard";
import { Button } from "@/components/ui/button";
import Coworker from "./page";

const { spaces, connections, mounted, resumeSlack, access } = vi.hoisted(() => ({
  spaces: vi.fn(), connections: vi.fn(), mounted: vi.fn(), resumeSlack: vi.fn(), access: { key: "me/w" },
}));

// Next supplies the same snapshot to the guard and its children until it
// publishes the navigation. Local state updates don't publish a new URL.
let published = "";
vi.mock("next/navigation", () => ({
  usePathname: () => "/coworker", useSearchParams: () => new URLSearchParams(published),
}));
vi.mock("@/lib/api", () => ({
  getWorkspaces: spaces, getConnections: connections,
}));
vi.mock("@/lib/record", () => ({ resumeSlack }));
vi.mock("@/lib/workspace", async importOriginal => ({
  ...await importOriginal<typeof import("@/lib/workspace")>(), installWorkspaceHeader: vi.fn(),
}));
vi.mock("@/lib/auth", () => ({ installAuthFetch: vi.fn() }));
vi.mock("@/lib/profiles", async importOriginal => ({
  ...await importOriginal<typeof import("@/lib/profiles")>(),
  useResolvedExperience: () => ({ready: true, workspace: "w", scope: "me/w", allows: () => true}),
}));
vi.mock("@/lib/searchVisibility", () => ({ useSearchVisibility: () => access }));
vi.mock("@/components/AuthControl", () => ({ AuthControl: () => null }));
vi.mock("@/components/shell/AppSwitcher", () => ({ AppSwitcher: () => null }));
vi.mock("@/components/ThreadsRail", () => ({ ThreadsRail: () => null }));
vi.mock("./Start", () => ({ Start: () => null }));
vi.mock("./WorkspaceViews", () => ({ WorkspaceViews: () => null }));
vi.mock("./AccountMenu", () => ({
  AccountMenu: ({choices, onConnection}: {choices: {id:string}[]; onConnection: (id:string) => void}) =>
    choices.some(c => c.id === "b") && <Button onClick={() => onConnection("b")}>Switch</Button>,
}));
vi.mock("@/components/ChatPanel", async () => {
  const {useEffect} = await import("react");
  return { ChatPanel: ({connectionId}: {connectionId:string}) => {
    useEffect(() => { mounted(connectionId); }, [connectionId]);
    return <span>Chat on {connectionId}</span>;
  }};
});

const page = () => {
  published = location.search;
  return <StandaloneGuard><Coworker /></StandaloneGuard>;
};
const rows = [{id:"a", name:"Sheets"}, {id:"b", name:"BigQuery"}];
beforeEach(() => {
  vi.stubGlobal("matchMedia", () => ({matches:true, addEventListener:vi.fn(), removeEventListener:vi.fn()}));
  history.replaceState(null, "", "/coworker?conn=a");
  spaces.mockReset().mockResolvedValue([{id:"w", connection_ids:["a", "b"]}]);
  resumeSlack.mockReset();
  connections.mockReset().mockResolvedValue(rows);
  access.key = "me/w";
  mounted.mockClear();
});
afterEach(() => {
  history.replaceState(null, "", "/");
  vi.unstubAllGlobals();
});

it("starts the new connection once, after the URL and workspace have been checked", async () => {
  const {rerender} = render(page());
  await screen.findByText("Chat on a");
  await waitFor(() => expect(mounted.mock.calls).toEqual([["a"]]));
  fireEvent.click(screen.getByText("Switch"));
  expect(location.search).toBe("?workspace_id=w&conn=b");
  expect(screen.queryByText("Chat on a")).toBeNull();
  expect(connections.mock.calls[0][0].aborted).toBe(true);
  expect(mounted.mock.calls).toEqual([["a"]]);
  rerender(page()); // Next publishes the changed search params
  await screen.findByText("Chat on b");
  await waitFor(() => expect(mounted.mock.calls).toEqual([["a"], ["b"]]));
});

it("cannot open a newly requested source under the previous URL's checks", async () => {
  let finish!: (value: typeof rows) => void;
  connections.mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
  const {rerender} = render(page());
  await waitFor(() => expect(connections).toHaveBeenCalledOnce());
  history.replaceState(null, "", "/coworker?conn=b");
  await act(async () => finish(rows)); // Next has not published b yet
  expect(mounted).not.toHaveBeenCalled();
  rerender(page());
  await screen.findByText("Chat on b");
  expect(mounted.mock.calls).toEqual([["b"]]);
});

it("aborts the remaining metadata read when the other one fails", async () => {
  spaces.mockResolvedValueOnce([{id:"w", connection_ids:["a", "b"]}]) // guard
    .mockRejectedValueOnce(new Error("workspace unavailable"));
  connections.mockReturnValueOnce(new Promise(() => {}));
  render(page());
  expect(await screen.findByText(/Sign in or check your connection/)).toBeVisible();
  expect(connections.mock.calls[0][0].aborted).toBe(true);
  expect(mounted).not.toHaveBeenCalled();
});

it("retires the chat and choices before a changed profile rechecks access", async () => {
  const {rerender} = render(page());
  await screen.findByText("Chat on a");
  fireEvent.click(screen.getByRole("button", {name: "Discover"}));
  let finish!: (value: typeof rows) => void;
  connections.mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
  access.key = "me/w/revised";
  rerender(page());
  expect(screen.queryByText("Chat on a")).toBeNull();
  expect(screen.queryByText("Switch")).toBeNull();
  expect(screen.getByRole("button", {name: "Discover"})).toHaveAttribute("aria-current", "page");
  expect(connections.mock.calls[0][0].aborted).toBe(true);
  await act(async () => finish([rows[1]]));
  expect(screen.getByText(/Choose an accessible connection/)).toBeVisible();
  expect(screen.queryByText("Chat on a")).toBeNull();
});

it("keeps the selected view and drops the old connection's Collab deep link", async () => {
  history.replaceState(null, "", "/coworker?conn=a&view=channels&missionChannel=old&missionMessage=old.post");
  const {rerender} = render(page());
  await screen.findByText("Chat on a");
  fireEvent.click(screen.getByText("Switch"));
  expect(location.search).toBe("?workspace_id=w&conn=b&view=channels");
  rerender(page());
  await screen.findByText("Chat on b");
  expect(screen.getByRole("button", {name: "Collab"})).toHaveAttribute("aria-current", "page");
});

it("cancels a pending Slack resume when the account picker takes precedence", async () => {
  history.replaceState(null, "", "/coworker?slack=pending");
  let fail!: (error: Error) => void;
  resumeSlack.mockReturnValueOnce(new Promise((_, reject) => { fail = reject; }));
  const {rerender} = render(page());
  fireEvent.click(await screen.findByText("Switch"));
  expect(resumeSlack.mock.calls[0][2].aborted).toBe(true);
  await act(async () => fail(new Error("obsolete")));
  expect(screen.queryByText(/Couldn’t open this answer/)).toBeNull();
  expect(location.search).toBe("?workspace_id=w&conn=b&view=channels");
  rerender(page());
  await screen.findByText("Chat on b");
  expect(mounted.mock.calls).toEqual([["b"]]);
});

it("waits for the linked connection's guard before starting a Slack destination", async () => {
  history.replaceState(null, "", "/coworker?slack=linked");
  resumeSlack.mockResolvedValueOnce({connection:"b", channel:"room", root:"post"});
  const {rerender} = render(page());
  await waitFor(() => expect(location.search).toContain("missionMessage=room.post"));
  expect(connections).toHaveBeenCalledOnce();
  expect(mounted).not.toHaveBeenCalled();
  rerender(page());
  await screen.findByText("Chat on b");
  expect(connections).toHaveBeenCalledTimes(2);
  expect(mounted.mock.calls).toEqual([["b"]]);
});

it("does not start a connection if access changed while the picker was open", async () => {
  const {rerender} = render(page());
  await screen.findByText("Chat on a");
  await waitFor(() => expect(mounted.mock.calls).toEqual([["a"]]));
  spaces.mockResolvedValue([{id:"w", connection_ids:["a", "b"], accessible_connection_ids:["a"]}]);
  fireEvent.click(screen.getByText("Switch"));
  await act(async () => rerender(page()));
  expect(await screen.findByText(/connection is unavailable/)).toBeVisible();
  expect(mounted.mock.calls).toEqual([["a"]]);
});

it("waits for a workspace grant and mounts only after access is confirmed", async () => {
  spaces.mockResolvedValueOnce([]);
  render(page());
  expect(await screen.findByText(/Ask an organization administrator/)).toBeVisible();
  expect(mounted).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", {name: "Retry"}));
  await screen.findByText("Chat on a");
  await waitFor(() => expect(mounted.mock.calls).toEqual([["a"]]));
});
