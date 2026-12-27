// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { appCall, runCard } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { openPublication, PublicationContext, publishedPieceUrl, visualSource } from "./PublishedVisuals";
import { askedArgs, forgetAnswers, heldNow, useQueryAnswer } from "./QueryViewPiece";
import { QuestionPiece } from "./QuestionPiece";
import { PiecesProvider, usePieces, ValuesBar } from "./OntologyPieces";
import { dashboardDefaults } from "@/components/query/SavedChartAction";
import type { DashboardQueryDef } from "@/lib/dashboards/catalog";

vi.mock("@/lib/api", async original => ({
  ...await original<typeof import("@/lib/api")>(), appCall: vi.fn(), runCard: vi.fn(),
}));
afterEach(() => { vi.clearAllMocks(); vi.unstubAllGlobals(); forgetAnswers(); });

const card = { owner: "author", dashboard: "report", version: 2, connection: "orders" };
const session = (reader: string, allowed = async () => true, revoked = vi.fn()) =>
  openPublication(card, { reader, scope: reader }, allowed, revoked);
const answer = (total: number) => ({ ok: true, result: { columns: ["amount"], rows: [[total]] } });
const query: DashboardQueryDef = { op: "sql", args: { sql: "SELECT sum(amount) FROM orders" }, label: "Sales" };

function Reader() {
  const result = useQueryAnswer("orders", query, query.args);
  return <span>{result.error || String(result.answer?.rows[0][0] ?? "pending")}</span>;
}

it("cannot reuse the editor or another reader's answer, even for identical SQL", async () => {
  vi.mocked(appCall).mockResolvedValueOnce(answer(9999)).mockResolvedValueOnce(answer(1111))
    .mockResolvedValueOnce(answer(113)).mockResolvedValueOnce({ ok: false, error: "Access refused" });
  const { rerender } = render(<Reader />);
  await screen.findByText("9999");
  for (const [reader, text] of [["analyst", "1111"], ["north", "113"], ["viewer", "Access refused"]]) {
    rerender(<PublicationContext.Provider value={session(reader)}><Reader /></PublicationContext.Provider>);
    expect(screen.getByText("pending")).toBeVisible();
    await screen.findByText(text);
  }
  expect(appCall).toHaveBeenCalledTimes(4);
});

it("checks again after a slow query and discards the response on withdrawal", async () => {
  let allowed = true;
  const revoked = vi.fn();
  const published = session("north", async () => allowed, revoked);
  vi.mocked(appCall).mockImplementationOnce(async () => { allowed = false; return answer(113); });
  render(<PublicationContext.Provider value={published}><Reader /></PublicationContext.Provider>);
  await screen.findByText(/access changed/i);
  expect(screen.queryByText("113")).toBeNull();
  expect(revoked).toHaveBeenCalledOnce();
  const reload = vi.fn();
  await expect(published.read(reload)).rejects.toThrow(/access changed/);
  expect(reload).not.toHaveBeenCalled();
});

const filtered: DashboardQueryDef = {
  op: "sql", label: "Regional sales", args: { sql: "SELECT sum(amount) FROM orders WHERE region IN ({{regions}})" },
};
const defaults = dashboardDefaults({ regions: ["001", "North, East"] }, {});

function RegionalSales() {
  const { valueOf, wire } = usePieces();
  const { args } = askedArgs(filtered, name => heldNow(valueOf(name)), [], name => wire.values?.[name]?.kind);
  const result = useQueryAnswer("orders", filtered, args);
  return <><ValuesBar /><span>{result.error || String(result.answer?.rows[0][0] ?? "pending")}</span></>;
}

function regionalBoard(published: ReturnType<typeof session>) {
  return <PublicationContext.Provider value={published}>
    <PiecesProvider connectionId="orders" dashboardId="shared:author:regional" elements={{}} values={defaults}>
      <RegionalSales />
    </PiecesProvider>
  </PublicationContext.Provider>;
}

it("keeps saved multiselect codes and commas on blur, edit, reload and reset within one reader", async () => {
  vi.mocked(appCall).mockResolvedValue(answer(113));
  const sent = () => vi.mocked(appCall).mock.calls.at(-1)?.[2];
  const request = (value: string[]) => ({ ...filtered.args, values: { regions: { kind: "list", value } } });
  const start = ["001", "North, East"];
  const first = render(regionalBoard(session("north")));
  await screen.findByText("113");
  expect(sent()).toEqual(request(start));
  const input = screen.getByLabelText("Regions") as HTMLInputElement;
  fireEvent.focus(input);
  fireEvent.blur(input);
  expect(screen.queryByTestId("dashboard-value-reset")).toBeNull();
  fireEvent.change(input, { target: { value: input.value + ", West" } });
  fireEvent.blur(input);
  await waitFor(() => expect(sent()).toEqual(request([...start, "West"])));
  first.unmount();
  const peer = render(regionalBoard(session("other")));
  await screen.findByText("113");
  expect(sent()).toEqual(request(start));
  peer.unmount();
  const reopened = render(regionalBoard(session("north")));
  await screen.findByText("113");
  expect(sent()).toEqual(request([...start, "West"]));
  fireEvent.click(screen.getByTestId("dashboard-value-reset"));
  await waitFor(() => expect(sent()).toEqual(request(start)));
  await screen.findByText("113");
  reopened.unmount();
  vi.mocked(appCall).mockReset();
});

it("withholds a changed multiselect's named SQL answer if its audience is withdrawn mid-read", async () => {
  let allowed = true;
  const revoked = vi.fn();
  const publication = session("withdrawn", async () => allowed, revoked);
  let finish!: (result: ReturnType<typeof answer>) => void;
  vi.mocked(appCall).mockResolvedValueOnce(answer(113))
    .mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  render(regionalBoard(publication));
  await screen.findByText("113");
  const input = screen.getByLabelText("Regions");
  fireEvent.change(input, { target: { value: "South, West" } });
  fireEvent.blur(input);
  await waitFor(() => expect(appCall).toHaveBeenLastCalledWith("orders", "sql", {
    ...filtered.args, values: { regions: { kind: "list", value: ["South", "West"] } },
  }));
  expect(screen.queryByText("113")).toBeNull();
  allowed = false;
  finish(answer(9901));
  await screen.findByText(/access changed/i);
  expect(screen.queryByText("9901")).toBeNull();
  expect(revoked).toHaveBeenCalledOnce();
  await expect(publication.check()).rejects.toThrow(/access changed/);
  expect(appCall).toHaveBeenCalledTimes(2);
});

it("never falls back to a live query when the saved sample is no longer readable", async () => {
  const fetchSample = vi.fn().mockResolvedValue({ ok: false });
  vi.stubGlobal("fetch", fetchSample);
  function Sample() {
    const def = { op: "metric" as const, args: { worker_receipt: "s1" }, label: "Sample" };
    const result = useQueryAnswer("orders", def, def.args);
    return <span>{result.error}</span>;
  }
  render(<PublicationContext.Provider value={session("north")}><Sample /></PublicationContext.Provider>);
  await screen.findByText(/Saved sample unavailable/);
  expect(fetchSample).toHaveBeenCalledWith(expect.stringContaining("/canvas-receipt"), expect.objectContaining({ cache: "no-store" }));
  expect(appCall).not.toHaveBeenCalled();
});

it("binds images and saved Questions to the published version without retrying an unscoped read", async () => {
  const published = session("north");
  const read = vi.fn().mockResolvedValue({ ok: false });
  vi.stubGlobal("fetch", read);
  render(<PublicationContext.Provider value={published}>
    <QuestionPiece automation="question01" first="seed01" connectionId="orders" />
  </PublicationContext.Provider>);
  await waitFor(() => expect(read).toHaveBeenCalledOnce());
  const url = (value: string) => new URL(value, "https://example.invalid");
  const question = url(read.mock.calls[0][0]);
  expect(question.pathname).toMatch(/\/dashboards\/questions\/question01$/);
  expect(question.searchParams.get("first")).toBe("seed01");
  const image = url(publishedPieceUrl(published, "images", "image01"));
  expect(image.pathname).toMatch(/\/dashboards\/images\/image01$/);
  for (const resource of [question, image]) {
    expect(Object.fromEntries(resource.searchParams)).toMatchObject({
      connection_id: "orders", owner: "author", dashboard_id: "report", version: "2",
    });
  }
  await screen.findByText(/saved question is unavailable/i);
  expect(read).toHaveBeenCalledOnce();
});

it("keeps saved scenario values separate for readers opening the same board in the same browser", () => {
  function Scenarios() {
    const { scenarios, saveScenario } = usePieces();
    return <Button onClick={() => saveScenario({ price: 998 })}>{scenarios[0]?.values.price ?? "Empty"}</Button>;
  }
  const board = (who: string) => <PublicationContext.Provider key={who} value={session(who)}>
    <PiecesProvider dashboardId="shared:author:report" connectionId="orders" elements={{}}><Scenarios /></PiecesProvider>
  </PublicationContext.Provider>;
  const { rerender } = render(board("analyst"));
  fireEvent.click(screen.getByText("Empty"));
  expect(screen.getByText("998")).toBeVisible();
  rerender(board("north"));
  expect(screen.getByText("Empty")).toBeVisible();
  rerender(board("analyst"));
  expect(screen.getByText("998")).toBeVisible();
});

it("reads a card-backed canvas value with the published placement and version", async () => {
  function Value() {
    const got = usePieces().valueOf("amount");
    return <span>{"value" in got ? String(got.value) : "waiting"}</span>;
  }
  vi.mocked(runCard).mockResolvedValueOnce({ columns: ["amount"], rows: [[113]] } as Awaited<ReturnType<typeof runCard>>);
  render(<PublicationContext.Provider value={session("north")}>
    <PiecesProvider connectionId="orders" elements={{}} cardSql={() => "select 113"}
      values={{ amount: { label: "Amount", kind: "number", from: { by: "query", card: "sum", column: "amount" } } }}>
      <Value />
    </PiecesProvider>
  </PublicationContext.Provider>);
  await waitFor(() => expect(runCard).toHaveBeenCalledWith("sum", null, { publication: card }));
  await screen.findByText("113");
});

it("distinguishes saved answers, fixed editions, worker samples and live reads", () => {
  const report = (config: object) => visualSource("ReportView", { report: config });
  expect(report({ kind: "brief", view: "original" })).toBe("Fixed edition");
  expect(report({ kind: "brief", source: "orders" })).toBe("Latest saved edition");
  expect(report({ kind: "answer" })).toMatch(/Saved answer/);
  expect(visualSource("Note", {})).toBe("Fixed at publication");
  expect(visualSource("Question", {})).toMatch(/Latest saved/);
  expect(visualSource("ObjectMap", {})).toBe("Live data");
  expect(visualSource("ChooseOne", {})).toBe("Live object choices");
  expect(visualSource("AddRow", {})).toBe("Live sheet records");
  const queries = { sales: query, sample: { ...query, op: "metric" as const, args: { worker_receipt: "saved" } } };
  expect(visualSource("QueryView", { query: "sales" }, queries)).toBe("Live query");
  expect(visualSource("QueryView", { query: "sample" }, queries)).toBe("Fixed sample");
  expect(visualSource("ScenarioCompare", { view: "v" }, queries,
    { v: { type: "QueryView", props: { query: "sample" } } })).toBe("Fixed sample");
});
