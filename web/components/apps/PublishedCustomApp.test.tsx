// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@/lib/testing";
import { noEdits, withEdits } from "@/lib/apps/edits";
import { BriefingDashboards } from "@/components/dashboards/BriefingDashboards";
import { CustomAppPiece } from "./CustomAppPiece";

const api = vi.hoisted(() => ({
  listDashboards: vi.fn(), listSharedDashboards: vi.fn(), getSharedDashboard: vi.fn(),
  getDashboard: vi.fn(), appCall: vi.fn(), getAppsHost: vi.fn(), getGroups: vi.fn(),
}));
const sheet = vi.hoisted(() => ({ readSheet: vi.fn(), readRows: vi.fn(), setCells: vi.fn() }));
const actions = vi.hoisted(() => ({ getDeclaredActions: vi.fn(), runOrPropose: vi.fn() }));
vi.mock("@/lib/api", async orig => ({ ...await orig<typeof import("@/lib/api")>(), ...api }));
vi.mock("@/lib/sheets", async orig => ({ ...await orig<typeof import("@/lib/sheets")>(), ...sheet }));
vi.mock("@/lib/objects", async orig => ({ ...await orig<typeof import("@/lib/objects")>(), ...actions,
  cachedObjectCatalog: async () => null }));
vi.mock("@/components/query/editor/SqlEditorPane", () => import("@/components/query/editor/SqlEditorPane.stand-in"));
// jsdom has no geometry. Supply the one visible row to the real sheet grid.
vi.mock("@tanstack/react-virtual", () => ({
  useVirtualizer: () => ({
    getVirtualItems: () => [{ index: 0, start: 0, size: 30, key: 0 }],
    getTotalSize: () => 30, scrollToIndex: () => {},
  }),
}));

const access = { reader: "editor", scope: "editor-scope" };
const binding = { sheet: "plan", fields: ["c1", "c2"], settings: { target: "c1" }, action: "approve" };
const html = withEdits("<html><body>Plan</body></html>", { ...noEdits(), binding });
const spec = { root: "root", elements: {
  root: { type: "Cockpit", props: { title: "Board" }, children: ["section"] },
  section: { type: "Section", props: { title: "Plans" }, children: ["piece"] },
  piece: { type: "CustomApp", props: { app: "plan", label: "Plan" }, children: [] },
} };
const published = (id: string, version: number) => ({
  connection_id: "sample", owner: "author", cockpit_id: id, title: id, version, reader_access: access,
  published_by: "user:author", published_to: [{ kind: "group", id: "team", name: "Team" }],
  range: { status: "standing" }, cards: [], images: {},
});
const boardRow = published("board", 3);
const planRow = published("plan", 2);
const board = { ...boardRow, cockpit: { version: 3, spec } };
const plan = { ...planRow, cockpit: { version: 2, kind: "custom_app", app: { title: "Plan", html } } };
const rows = { columns: ["c1","c2"], rows: [[42,25,50]], changed: {}, versions: { 42: { c1: 3 } }, total: 1 };

beforeEach(() => {
  vi.resetAllMocks();
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  api.listDashboards.mockResolvedValue({ person: "editor", cockpits: [], from_canvases: [] });
  api.getGroups.mockResolvedValue({ ladder: [], builtin_groups: [], groups: [] });
  api.listSharedDashboards.mockResolvedValue([boardRow, planRow]);
  api.getSharedDashboard.mockImplementation(async (_connection, _owner, id) => id === "board" ? board : plan);
  api.getDashboard.mockResolvedValue(plan);
  api.getAppsHost.mockResolvedValue({ sdk: "", policy: "default-src 'none'", sandbox: "allow-scripts" });
  actions.getDeclaredActions.mockResolvedValue({ approve: { kind: "write", params: [], name: "Approve" } });
  sheet.readSheet.mockResolvedValue({ id: "plan", name: "Targets", access: "edit", rules: [], source: { kind: "blank" }, columns: [
    { id: "c1", name: "Units", role: "stored", kind: "number" },
    { id: "c2", name: "Total", role: "computed", kind: "number" },
  ] });
  sheet.readRows.mockResolvedValue(rows);
  sheet.setCells.mockResolvedValue({ change_id: "ok" });
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
  sessionStorage.clear();
});

function open(id: string) {
  localStorage.setItem("pramanyx:dashboard-to-open:sample", "shared:author/" + id);
  return render(<BriefingDashboards connectionId="sample" schema="sample" />);
}
function message(frame: HTMLIFrameElement, data: object) {
  fireEvent(window, new MessageEvent("message", { source: frame.contentWindow, data }));
}

it.each(["plan", "board"])("keeps the sheet editor read-only when opening published %s", async id => {
  open(id);
  const frame = await screen.findByTestId("custom-app-frame") as HTMLIFrameElement;
  expect(screen.getByTestId("dashboard-shared-by")).toHaveTextContent("Reading as editor");
  expect(!!screen.queryByTestId("custom-app-piece")).toBe(id === "board");
  expect(screen.getByText("25")).toBeVisible();
  expect(screen.getByText(/Preview only/)).toBeVisible();
  expect(screen.queryByRole("textbox", { name: "Units" })).toBeNull();
  message(frame, { type: "pramanyx:input", name: "target", value: "99" });
  fireEvent.click(screen.getByText("Show table"));
  const cell = screen.getAllByRole("gridcell").find(el => el.dataset.column === "c1")!;
  expect(cell).toHaveTextContent("25");
  fireEvent.doubleClick(cell);
  expect(screen.queryByLabelText("New value for Units")).toBeNull();
  expect(screen.queryByText(/Review changes|Save to sheet|Unsaved preview/)).toBeNull();
  expect(actions.getDeclaredActions).not.toHaveBeenCalled();
  expect(actions.runOrPropose).not.toHaveBeenCalled();
  expect(sheet.setCells).not.toHaveBeenCalled();
  expect(api.getDashboard).not.toHaveBeenCalled();
});

it("retains normal editing, review and versioned save for the same sheet editor", async () => {
  render(<CustomAppPiece connectionId="sample" appId="plan" label="Plan" focus={[]} />);
  fireEvent.change(await screen.findByLabelText("Units"), { target: { value: "30" } });
  fireEvent.click(screen.getByText("Review changes"));
  expect(sheet.setCells).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Save to sheet"));
  await screen.findByText(/Change ok/);
  expect(sheet.setCells).toHaveBeenCalledExactlyOnceWith("plan",
    [{ row: 42, column: "c1", version: 3, app_before: 25, value: "30" }]);
  expect(actions.getDeclaredActions).toHaveBeenCalled();
  expect(api.getSharedDashboard).not.toHaveBeenCalled();
});

it("checks the owner's published child even though the shared list excludes own releases", async () => {
  api.listDashboards.mockResolvedValue({ person: "author", cockpits: [], from_canvases: [] });
  api.listSharedDashboards.mockResolvedValue([]);
  const author = { reader: "author", scope: "author-scope" };
  api.getSharedDashboard.mockImplementation(async (_connection, _owner, id) =>
    ({ ...(id === "board" ? board : plan), reader_access: author }));
  open("board");
  await screen.findByText(/Preview only/);
  api.getSharedDashboard.mockImplementation(async (_connection, _owner, id) => {
    if (id === "plan") throw new Error("Withdrawn");
    return { ...board, reader_access: author };
  });
  fireEvent.click(screen.getByText("Refresh"));
  await screen.findByTestId("custom-app-piece-problem");
  expect(screen.queryByText("25")).toBeNull();
  expect(api.getDashboard).not.toHaveBeenCalled();
});

it("refuses a different reader scope before mounting any linked data", async () => {
  api.getSharedDashboard.mockImplementation(async (_connection, _owner, id) => id === "board" ? board
    : { ...plan, reader_access: { ...access, scope: "other" } });
  open("board");
  await screen.findByTestId("custom-app-piece-problem");
  expect(sheet.readSheet).not.toHaveBeenCalled();
  expect(api.getDashboard).not.toHaveBeenCalled();
});

it("drops a replaced child on the visible poll while the parent remains published", async () => {
  const timers = vi.spyOn(window, "setInterval");
  open("board");
  await screen.findByTestId("custom-app-frame");
  const calls = sheet.readRows.mock.calls.length;
  api.listSharedDashboards.mockResolvedValue([boardRow, published("plan", 4)]);
  await act(async () => {
    for (const [poll, delay] of timers.mock.calls) if (delay === 20000 && typeof poll === "function") poll();
  });
  await screen.findByTestId("custom-app-piece-problem");
  expect(screen.getByTestId("dashboard-shared")).toBeVisible();
  expect(screen.queryByTestId("custom-app-frame")).toBeNull();
  expect(sheet.readRows).toHaveBeenCalledTimes(calls);
});

it.each(["plan", "board"])("discards a late SDK answer on withdrawal in %s", async id => {
  open(id);
  const frame = await screen.findByTestId("custom-app-frame") as HTMLIFrameElement;
  const send = vi.spyOn(frame.contentWindow!, "postMessage");
  api.appCall.mockResolvedValueOnce({ ok: true, result: "visible" });
  message(frame, { type: "pramanyx:call", id: 1, op: "metric", args: {} });
  await waitFor(() => expect(send).toHaveBeenCalledWith(
    { type: "pramanyx:result", id: 1, ok: true, result: "visible" }, "*"));
  api.appCall.mockImplementationOnce(async () => {
    api.listSharedDashboards.mockResolvedValue([boardRow]);
    return { ok: true, result: "withdrawn" };
  });
  message(frame, { type: "pramanyx:call", id: 2, op: "metric", args: {} });
  await waitFor(() => expect(screen.queryByTestId("custom-app-frame")).toBeNull());
  expect(api.appCall).toHaveBeenCalledTimes(2);
  expect(send).not.toHaveBeenCalledWith(expect.objectContaining({ id: 2 }), "*");
  expect(screen.queryByText("25")).toBeNull();
});

it("discards linked rows returned after child withdrawal", async () => {
  sheet.readRows.mockImplementationOnce(async () => {
    api.listSharedDashboards.mockResolvedValue([boardRow]);
    return rows;
  });
  open("board");
  await screen.findByTestId("custom-app-piece-problem");
  expect(sheet.readRows).toHaveBeenCalledOnce();
  expect(screen.queryByText("25")).toBeNull();
  expect(api.getAppsHost).not.toHaveBeenCalled();
});

it("removes the old frame immediately when the same owner and child are opened on another connection", async () => {
  const piece = (connectionId: string) =>
    <CustomAppPiece connectionId={connectionId} appId="plan" label="Plan" owner="author" focus={[]} />;
  const view = render(piece("sample"));
  await screen.findByTestId("custom-app-frame");
  // A late response for the previous connection must not populate the new one.
  view.rerender(piece("second"));
  expect(screen.queryByTestId("custom-app-frame")).toBeNull();
  expect(screen.queryByText("25")).toBeNull();
  await screen.findByTestId("custom-app-piece-problem");
  expect(sheet.readRows).toHaveBeenCalledOnce();
  expect(api.getDashboard).not.toHaveBeenCalled();
});
