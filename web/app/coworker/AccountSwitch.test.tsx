// @vitest-environment jsdom
import { Profiler, type ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import { StandaloneGuard } from "@/components/profiles/StandaloneGuard";
import { act, change, fireEvent, render, screen } from "@/lib/testing";
import Coworker from "./page";

let published = "";
vi.mock("next/navigation", () => ({
  usePathname: () => "/coworker", useSearchParams: () => new URLSearchParams(published),
}));
vi.mock("@/lib/workspace", async importOriginal => ({
  ...await importOriginal<typeof import("@/lib/workspace")>(), installWorkspaceHeader: vi.fn(),
}));
vi.mock("@/lib/auth", async importOriginal => ({
  ...await importOriginal<typeof import("@/lib/auth")>(), installAuthFetch: vi.fn(),
}));
vi.mock("@/lib/profiles", async importOriginal => {
  const profiles = await importOriginal<typeof import("@/lib/profiles")>();
  const profile = profiles.makeProfile();
  return { ...profiles, useResolvedExperience: () => ({
    ready: true, workspace: "w", scope: "me/w", actor: "Jordan", profile, base: profile,
    allows: () => true, canAnalyze: true,
  }) };
});
vi.mock("@/components/AuthControl", () => ({
  AuthControl: ({renderAccount}: {renderAccount: (email: string, logout: ReactNode) => ReactNode}) =>
    renderAccount("Jordan", null),
}));
vi.mock("@/components/shell/AppSwitcher", () => ({ AppSwitcher: () => null }));
vi.mock("./WorkspaceViews", () => ({ WorkspaceViews: () => null }));
vi.mock("@/lib/usePramanyxChat", () => ({
  usePramanyxChat: () => ({ messages: [], status: "ready", setMessages: vi.fn(), stop: vi.fn() }),
}));

afterEach(() => {
  history.replaceState(null, "", "/");
  vi.unstubAllGlobals();
});

it("retires the outgoing readers on each of 30 account switches, including returns to the same source", async () => {
  const sources = ["Sheets", "BigQuery", "Postgres"];
  const workspaces = [{id: "w", name: "Sales", connection_ids: sources}];
  const connections = sources.map(id => ({id, name: id}));
  const starts: string[] = [];
  const pending: {path: string; signal: AbortSignal; finish: () => void}[] = [];
  vi.stubGlobal("matchMedia", () => ({matches:true, addEventListener:vi.fn(), removeEventListener:vi.fn()}));
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    const {pathname, searchParams} = new URL(url);
    if (pathname === "/workspaces") return Response.json(workspaces);
    if (pathname === "/connections") return Response.json(connections);
    if (pathname.endsWith("/prewarm")) starts.push(pathname.split("/")[2]);
    if (pathname === "/metrics") return Response.json([]);
    if (pathname === "/suggestions" || pathname === "/chat-sessions" ||
        pathname.startsWith("/record/private-channels/") || pathname.endsWith("/prewarm")) {
      const source = searchParams.get("connection_id") ?? searchParams.get("conn_id");
      const result = pathname === "/suggestions" ? { suggestions: [{text: "Late prompt " + source, mode: "ask"}] }
        : pathname === "/chat-sessions" ? [{session_id:"past", title:"Late chat " + source, last_at:"2026-01-01"}]
        : { channels: [] };
      // Deliver even aborted responses, after the next connection has mounted.
      return new Promise<Response>(resolve => {
        pending.push({path: pathname, signal: init!.signal!, finish: () => resolve(Response.json(result))});
      });
    }
    return Response.json({});
  });
  history.replaceState(null, "", "/coworker?workspace_id=w&conn=Sheets");
  const client = new QueryClient();
  const stale: string[] = [];
  let checkingLateResponses = true;
  function checkCommit() {
    const active = new URLSearchParams(location.search).get("conn");
    for (const node of screen.queryAllByText(/^Scope · /)) {
      if (node.textContent !== "Scope · " + active) stale.push(node.textContent!);
    }
    if (checkingLateResponses && screen.queryByText(/^Late (prompt|chat) /)) stale.push("late response");
  }
  const page = () => {
    published = location.search;
    return <QueryClientProvider client={client}>
      <Profiler id="account" onRender={checkCommit}><StandaloneGuard><Coworker /></StandaloneGuard></Profiler>
    </QueryClientProvider>;
  };
  const {rerender} = render(page());
  await screen.findByText("Scope · Sheets");
  const expected = ["Sheets"];
  for (let i = 1; i <= 30; i++) {
    const previous = sources[(i - 1) % sources.length];
    const next = sources[i % sources.length];
    const outgoing = pending.splice(0);
    expect(outgoing.map(read => read.path).sort()).toEqual([
      "/chat-sessions", "/chat-sessions", `/connections/${previous}/prewarm`, `/record/private-channels/${previous}`, "/suggestions",
    ]);
    expect(outgoing.every(read => !read.signal.aborted)).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: /Account and workspace/ }));
    change(screen.getByRole("combobox", {name:"Connection"}), {target: {value: next}});
    expect(new URLSearchParams(location.search).get("conn")).toBe(next);
    expect(screen.getByText(`Checking access to ${next}…`)).toBeVisible();
    expect(screen.queryByText(/^Scope · /)).toBeNull();
    expect(outgoing.every(read => read.signal.aborted)).toBe(true);
    expect(starts).toEqual(expected);
    rerender(page()); // publish the new search params through the guard
    await screen.findByText("Scope · " + next);
    expected.push(next);
    await act(async () => { outgoing.forEach(read => read.finish()); });
    expect(starts).toEqual(expected);
    expect(stale).toEqual([]);
  }
  // Positive control: the same payloads from the current readers must render.
  checkingLateResponses = false;
  await act(async () => { pending.forEach(read => read.finish()); });
  expect(screen.getByText("Late prompt Sheets")).toBeVisible();
  expect(screen.getAllByText("Late chat Sheets")).toHaveLength(2); // Recent and sidebar
});
