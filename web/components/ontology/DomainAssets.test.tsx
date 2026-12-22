// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { change, fireEvent, optionsOf, render, screen, waitFor } from "@/lib/testing";
import { ExperienceContext, makeProfile, useExperience } from "@/lib/profiles";
import { forgetDiscoverReads } from "@/lib/discover";
import { setActiveWorkspace } from "@/lib/workspace";
import { DomainAssets } from "./DomainAssets";

const saved = vi.fn(), cancel = vi.fn();
let requests: { url: URL; method: string; body: Record<string, unknown> }[];
let curate: boolean, failPlacement: boolean;
const agent = { id: "ua_1", kind: "agent", name: "Returns analyst", area: "orders", connection_id: "store",
  owner: "user:Ana", href: "/?tab=agentic-ops&layer=agents&kind=custom&agent=ua_1" };
const writes = () => requests.filter(r => r.method !== "GET");
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

beforeEach(() => {
  setActiveWorkspace("w1");
  requests = [];
  curate = true;
  failPlacement = false;
  vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
    const url = new URL(input, "http://test.invalid");
    const body = JSON.parse(String(init?.body ?? "{}"));
    requests.push({ url, method: init?.method ?? "GET", body });
    if (url.pathname.endsWith("/discover/areas/returns")) return json({
      area: { id: "returns", name: "Returns", connections: ["store"] }, you: "ana", can_curate: curate,
    });
    if (url.pathname.endsWith("/catalog/tree")) return json({ sections: [{ entries: [
      { conn_id: "other", schemas: [{ name: "private", tables: [] }] },
      { conn_id: "store", schemas: [{ name: "sales", tables: [{ name: "returns" }] }] },
    ] }] });
    if (url.pathname.endsWith("/agents/custom")) return json({ ...body, id: "ua_new" }, 201);
    if (url.pathname.endsWith("/metrics")) return json(body, 201);
    if (url.pathname.endsWith("/discover/items")) return json({
      items: [agent, { ...agent, name: "Wrong connection", connection_id: "other" },
        { ...agent, name: "Already here", area: "returns" }, { ...agent, id: "ua_2", href: agent.href.replace("ua_1", "ua_2"), name: "Someone else's", owner: "sam" },
        { ...agent, name: "Wrong destination", href: "/?tab=settings" }],
      next_cursor: null, said: [], withheld: { agent: 2 },
    });
    if (url.pathname.endsWith("/discover/placement")) return failPlacement
      ? json({ detail: "Permission changed" }, 403) : json(body);
    throw Error("Unexpected request " + input);
  }));
});
afterEach(() => {
  vi.unstubAllGlobals(); vi.clearAllMocks(); forgetDiscoverReads(); setActiveWorkspace("");
});

function Panel({ mode, hidden = [], write = true, domain = "returns" }: {
  mode: "agent" | "metric" | "asset"; hidden?: string[]; write?: boolean; domain?: string;
}) {
  const state = useExperience();
  return <ExperienceContext.Provider value={{ ...state, ready: true, profile: makeProfile(), workspace: "w1",
    canWrite: write, allows: id => !hidden.includes(id) }}>
    <DomainAssets connectionId="store" domain={domain} mode={mode} onSaved={saved} onCancel={cancel} />
  </ExperienceContext.Provider>;
}
const fill = (label: string, value: string) => change(screen.getByLabelText(label), { target: { value } });
const click = (name: string) => fireEvent.click(screen.getByRole("button", { name }));

it("creates an agent within the chosen schema and retries only its failed assignment", async () => {
  failPlacement = true;
  render(<Panel mode="agent" />);
  const schema = await screen.findByLabelText("Schema");
  expect(optionsOf(schema).map(o => o.value)).toEqual(["", "sales"]);
  fill("Schema", "sales");
  fill("Name", "Returns analyst");
  fill("Purpose (optional)", "Explain returns");
  fill("Instructions", "Check return reasons");
  click("Create and add agent");
  expect(await screen.findByRole("alert")).toHaveTextContent("Permission changed");
  expect(screen.getByText(/Created agent.*Returns analyst.*unconfirmed/)).toBeInTheDocument();
  expect(saved).not.toHaveBeenCalled();
  expect(writes()[0].body).toEqual({ name: "Returns analyst", instructions: "Check return reasons",
    purpose: "Explain returns", connection_id: "store", schema_scope: "sales" });
  failPlacement = false;
  click("Retry assignment");
  await waitFor(() => expect(saved).toHaveBeenCalledTimes(1));
  expect(writes().map(w => w.method)).toEqual(["POST", "PUT", "PUT"]);
  for (const w of writes().slice(1)) {
    expect(w.body).toEqual({ kind: "agent", id: "ua_new", area: "returns" });
    expect(w.url.searchParams.get("workspace_id")).toBe("w1");
  }
});

it("creates a structured metric owned by the author and places its connection-qualified identity", async () => {
  curate = false;
  render(<Panel mode="metric" />);
  await screen.findByLabelText("Schema");
  fill("Name", "return_count");
  fill("Label", "Returns counted");
  fill("Schema", "sales");
  fill("Source table", "sales.returns");
  fill("Measure", "COUNT(*)");
  fill("Filters (optional)", "accepted = true\n\n price > 0 ");
  click("Create and add metric");
  await waitFor(() => expect(saved).toHaveBeenCalledTimes(1));
  expect(writes()[0].body).toMatchObject({ name: "return_count", label: "Returns counted", connection: "store",
    schema_name: "sales", source: "sales.returns", tables: ["sales.returns"], measure: "COUNT(*)",
    sql: "", owner: "ana", filters: ["accepted = true", "price > 0"] });
  expect(writes()[1].body).toEqual({ kind: "metric", id: "store/return_count", area: "returns" });
});

it("limits existing choices by kind, profile, owner, destination and connection, and confirms a move", async () => {
  curate = false;
  render(<Panel mode="asset" hidden={["semantic", "dashboards"]} />);
  const row = await screen.findByRole("button", { name: /Returns analyst/ });
  const kinds = optionsOf(screen.getByLabelText("Asset type")).map(o => o.value);
  expect(kinds).toContain("agent");
  for (const k of ["definition", "saved_query", "metric", "dashboard"]) expect(kinds).not.toContain(k);
  expect(screen.queryByText(/Wrong connection|Already here|Someone else's|Wrong destination/)).toBeNull();
  expect(screen.getByText(/2 assets withheld/)).toBeInTheDocument();
  expect(Object.fromEntries(requests[0].url.searchParams)).toMatchObject({ workspace_id: "w1", connection_id: "store" });
  expect(Object.fromEntries(requests[1].url.searchParams)).toMatchObject({ workspace_id: "w1", connection_id: "store", kind: "agent" });
  fireEvent.click(row);
  expect(screen.getByText(/moves .* from orders to Returns/)).toBeInTheDocument();
  expect(writes()).toHaveLength(0);
  click("Add selected asset");
  await waitFor(() => expect(saved).toHaveBeenCalledTimes(1));
  expect(writes().map(w => w.body)).toEqual([{ kind: "agent", id: "ua_1", area: "returns" }]);
});

it("blocks creation without placement rights for an organisation agent", async () => {
  curate = false;
  render(<Panel mode="agent" />);
  await screen.findByText(/domain contact or administrator/);
  expect(screen.queryByLabelText("Name")).toBeNull();
  click("Cancel");
  expect(cancel).toHaveBeenCalledOnce();
  expect(writes()).toHaveLength(0);
});

it("does not read or write through unavailable tools, read-only profiles or the unassigned bucket", () => {
  const view = render(<Panel mode="agent" hidden={["agentic-ops"]} />);
  view.rerender(<Panel mode="metric" hidden={["semantic"]} />);
  view.rerender(<Panel mode="asset" hidden={["discover"]} />);
  view.rerender(<Panel mode="asset" domain="other" />);
  view.rerender(<Panel mode="metric" write={false} />);
  expect(screen.getByText(/need write access/)).toBeInTheDocument();
  expect(requests).toHaveLength(0);
});

it("does not submit a stale form after the workspace changes", async () => {
  render(<Panel mode="agent" />);
  await screen.findByLabelText("Schema");
  fill("Name", "Assistant");
  fill("Instructions", "Review returns");
  setActiveWorkspace("w2");
  click("Create and add agent");
  expect(await screen.findByRole("alert")).toHaveTextContent("workspace changed");
  expect(writes()).toHaveLength(0);
});

it("submits a whole statement without catalog access and retries only metric placement", async () => {
  failPlacement = true;
  render(<Panel mode="metric" hidden={["catalog"]} />);
  await screen.findByLabelText("Name");
  fill("Name", "return_count");
  fill("Label", "Returns counted");
  fireEvent.click(screen.getByRole("radio", { name: /SQL statement/ }));
  fill("SQL statement", "SELECT COUNT(*) FROM sales.returns");
  fill("Tables read", "sales.returns");
  click("Create and add metric");
  await screen.findByText(/Created metric.*Returns counted.*unconfirmed/);
  expect(requests.some(r => r.url.pathname.endsWith("/catalog/tree"))).toBe(false);
  expect(writes()[0].body).toMatchObject({ sql: "SELECT COUNT(*) FROM sales.returns", tables: ["sales.returns"],
    connection: "store", source: null, measure: null });
  failPlacement = false;
  click("Retry assignment");
  await waitFor(() => expect(saved).toHaveBeenCalledTimes(1));
  expect(writes().map(w => w.method)).toEqual(["POST", "PUT", "PUT"]);
  expect(writes()[2].body).toEqual({ kind: "metric", id: "store/return_count", area: "returns" });
});

it("resets the selected agent when switching asset types and searches within that type", async () => {
  render(<Panel mode="asset" />);
  fireEvent.click(await screen.findByRole("button", { name: /Returns analyst/ }));
  fill("Asset type", "metric");
  fill("Find by name or description", "sales");
  expect(screen.queryByText("Add selected asset")).toBeNull();
  await waitFor(() => expect(Object.fromEntries(requests.at(-1)!.url.searchParams)).toMatchObject({
    kind: "metric", q: "sales", workspace_id: "w1", connection_id: "store",
  }));
  expect(screen.queryByText("Returns analyst")).toBeNull();
  expect(writes()).toHaveLength(0);
});

it("reports creation and stops before placement if the workspace changes during the first write", async () => {
  render(<Panel mode="agent" />);
  await screen.findByLabelText("Schema");
  fill("Name", "Assistant");
  fill("Instructions", "Review returns");
  const existingFetch = globalThis.fetch;
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    const response = await existingFetch(url, init);
    if (init?.method === "POST") setActiveWorkspace("w2");
    return response;
  });
  click("Create and add agent");
  expect(await screen.findByRole("alert")).toHaveTextContent("workspace changed before assignment");
  expect(screen.getByText(/Created agent.*Assistant.*unconfirmed/)).toBeInTheDocument();
  expect(writes().map(w => w.method)).toEqual(["POST"]);
  expect(saved).not.toHaveBeenCalled();
});
