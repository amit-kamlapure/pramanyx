// @vitest-environment jsdom
import { act, fireEvent, render, screen, within } from "@/lib/testing";
import { AUTH_EXPIRED_EVENT } from "@/lib/auth";
import { setActiveWorkspace } from "@/lib/workspace";
import type { UserAgent } from "@/lib/api";
import { afterEach, expect, it, vi } from "vitest";
import { AgentInstances } from "./AgentInstances";

vi.mock("@/lib/config", () => ({ getApiBase: () => "/test" }));
const agent = { id: "retail", connection_id: "c1", config_rev: "r1" } as UserAgent;
const reference = { id: "pub01", metric: "gross", label: "Gross Revenue",
  published_at: "2026-05-11T09:30:00Z", publication_owner: "user:finance@example.invalid" };
const list = { instances: [], sessions: [], publications: [reference], metrics: [], traces: false };
afterEach(() => vi.unstubAllGlobals());

it("calculates on demand with just the reference and discards a reading on loss of access", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json(list))
    .mockResolvedValueOnce(Response.json({ value: 70, unit: "USD", calculated_at: "2026-06-10T12:30:00Z" }))
    .mockResolvedValueOnce(Response.json({ detail: "Publication unavailable." }, { status: 404 }));
  vi.stubGlobal("fetch", fetch);
  render(<AgentInstances agent={agent} />);
  const metric = within(await screen.findByRole("region", {name:"Gross Revenue"}));
  expect(metric.getByText(/Published by finance@example.invalid/)).toBeVisible();
  expect(fetch).toHaveBeenCalledTimes(1);
  fireEvent.click(metric.getByRole("button", {name:"Calculate for me"}));
  expect(await metric.findByText(/70 USD · Calculated for you/)).toBeVisible();
  expect(fetch.mock.calls[1][0]).toBe("/test/agents/custom/retail/publications/pub01/calculate?connection_id=c1");
  expect(fetch.mock.calls[1][1]).toMatchObject({method:"POST",body:undefined});
  fireEvent.click(metric.getByRole("button", {name:"Recalculate"}));
  expect(await metric.findByRole("alert")).toHaveTextContent("Publication unavailable.");
  expect(metric.queryByText(/70 USD/)).toBeNull();
});

it("clears readings and private drafts when the workspace or account changes", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json(list))
    .mockResolvedValueOnce(Response.json({ value: 70, unit: "USD", calculated_at: "2026-06-10T12:30:00Z" }))
    .mockResolvedValueOnce(Response.json(list));
  vi.stubGlobal("fetch", fetch);
  render(<AgentInstances agent={agent} />);
  fireEvent.change(await screen.findByLabelText("Instance name"), {target:{value:"private"}});
  fireEvent.click(screen.getByRole("button", {name:"Calculate for me"}));
  expect(await screen.findByText(/70 USD/)).toBeVisible();
  try {
    act(() => setActiveWorkspace("new-workspace"));
    expect(await screen.findByRole("button", {name:"Calculate for me"})).toBeVisible();
    expect(screen.queryByText(/70 USD/)).toBeNull();
    expect(screen.getByLabelText("Instance name")).toHaveValue("");
    fireEvent(window, new Event(AUTH_EXPIRED_EVENT));
    expect(screen.queryByText(/Published by/)).toBeNull();
  } finally { act(() => setActiveWorkspace("")); }
});

it("distinguishes a private archived reading from live access", async () => {
  const original = { metric:"gross", value:160, unit:"USD", measured:"2026-05-10T10:30:00Z" };
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(Response.json({
    ...list, publications: [{ ...reference, original }],
  })));
  render(<AgentInstances agent={agent} />);
  expect(await screen.findByText(/Your archived result/)).toHaveTextContent("160");
  expect(screen.queryByText("Calculate for me")).toBeNull();
});
