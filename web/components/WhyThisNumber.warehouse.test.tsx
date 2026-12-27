// @vitest-environment jsdom
import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { TrustReceiptPage, WhyThisNumber } from "@/components/WhyThisNumber";
import { CONNECTORS } from "@/lib/connectors.gen";
import { AUTH_EXPIRED_EVENT } from "@/lib/auth";
import { WORKSPACE_EVENT } from "@/lib/workspace";

const read = vi.hoisted(() => vi.fn());
const profile = vi.hoisted(() => ({ ready: true, canAnalyze: true, scope: "reader", builder: true }));
vi.mock("@/lib/profiles", () => ({
  useExperience: () => ({ ...profile, allows: (tool: string) => tool === "builder" && profile.builder }),
}));
vi.mock("@/lib/api", async (orig) => ({
  ...(await orig<typeof import("@/lib/api")>()),
  getPublicReceipt: read,
  getAnswerTrace: vi.fn(async () => null),
}));

const engine = Object.values(CONNECTORS).find(c => c.fields.some(f => f.key === "http_path"))!;
const statement = "01ef0000-0000-1000-8000-000000000001";
const sql = { sql: "SELECT 17 AS total", label: "query 1", duration_ms: null, row_count: null };
const warehouse = {
  dialect: engine.dialect, statement_id: statement, statement_id_status: "driver_reported",
  statement_id_source: "cursor.query_id", identity_status: "unverified", effective_principal: null,
  charged_usage: { status: "unknown", amount: null, currency: null, source: null },
};
const receipt = {
  receipt_version: 2, id: "r1", mode: "builder", signature: "a".repeat(64),
  connection: { id: "c1", name: "Synthetic SQL", dialect: engine.dialect },
  executed_sql: [sql], input_tables: [], columns: { columns: [], tables_only: [] },
  guards: [], caveats: [], metrics: { used: [], drifted: [], available: [], proposed: [] },
  confidence: {}, data_trust: {}, model: {}, resolved_readings: [], activations: [], grounded_in_graph: [],
  cost: { query_count: 1 }, warehouse_execution: warehouse,
};

function open() {
  fireEvent.click(screen.getByRole("button", { name: /Why this number/ }));
}

function expectWithheld() {
  expect(screen.queryByText("Warehouse execution")).not.toBeInTheDocument();
  expect(document.body.innerHTML).not.toContain(statement);
  expect(document.body.innerHTML).not.toContain("private-value");
}

describe("warehouse evidence on signed receipts", () => {
  beforeEach(() => {
    read.mockReset();
    Object.assign(profile, { ready: true, canAnalyze: true, scope: "reader", builder: true });
  });

  it("opens outside the result's stacking context and keeps the standalone receipt inline", async () => {
    read.mockResolvedValue(receipt);
    const view = render(<div style={{ isolation: "isolate" }}><WhyThisNumber receiptId="r1" /></div>);
    const trigger = screen.getByRole("button", { name: /Why this number/ });
    open();
    await screen.findByText(statement);
    expect(view.container).not.toContainElement(screen.getByRole("dialog"));
    expect(screen.getByRole("button", { name: "Close" })).toHaveFocus();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
    open();
    await screen.findByText(statement);
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();

    view.rerender(<TrustReceiptPage receiptId="r1" />);
    await screen.findByText(statement);
    expect(view.container).toContainElement(screen.getByRole("main"));
  });

  it("reads on open, separates driver evidence from platform usage and rechecks on reopen", async () => {
    read.mockResolvedValueOnce(receipt).mockResolvedValueOnce({ ...receipt, warehouse_execution: undefined });
    render(<WhyThisNumber receiptId="r1" />);
    expect(read).not.toHaveBeenCalled();
    open();
    expect(await screen.findByText(statement)).toBeVisible();
    expect(screen.getByText(engine.label)).toBeVisible();
    expect(screen.getByText("Reported by the SQL driver")).toBeVisible();
    expect(screen.getByText("Warehouse identity").nextElementSibling).toHaveTextContent("Unverified");
    expect(screen.getByText("Warehouse charge").nextElementSibling).toHaveTextContent("Unknown");
    expect(screen.getByText("Platform usage: 1 query")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    open();
    await screen.findByText(sql.sql);
    expect(read).toHaveBeenCalledTimes(2);
    expectWithheld();
  });

  it("says unknown when the driver supplied no ID and ignores private extras", async () => {
    read.mockResolvedValue({ ...receipt, warehouse_execution: {
      ...warehouse, statement_id: null, statement_id_status: "unknown", statement_id_source: null,
      history_id: statement, executed_by: "private-value",
    } });
    render(<TrustReceiptPage receiptId="r1" />);
    expect((await screen.findByText("Statement ID")).nextElementSibling).toHaveTextContent("Unknown");
    expect(screen.queryByText(/Reported by/)).not.toBeInTheDocument();
    expect(document.body.innerHTML).not.toContain(statement);
    expect(document.body.innerHTML).not.toContain("private-value");
  });

  it.each([
    ["unsigned", { signature: "" }],
    ["invalid signature shape", { signature: "not-a-signature" }],
    ["unrelated mode", { mode: "quick" }],
    ["multiple statements", { executed_sql: [sql, sql] }],
    ["wrong connection dialect", { connection: { ...receipt.connection, dialect: "duckdb" } }],
    ["no connection", { connection: { ...receipt.connection, id: null } }],
    ["restricted", { warehouse_execution: undefined, history_id: statement }],
    ["untrusted source", { warehouse_execution: { ...warehouse, statement_id_source: "history" } }],
    ["unexpected identity", { warehouse_execution: { ...warehouse, effective_principal: "private-value" } }],
    ["malformed ID", { warehouse_execution: { ...warehouse, statement_id: statement + "|private-value" } }],
    ["unattributed amount", { warehouse_execution: { ...warehouse, charged_usage: { ...warehouse.charged_usage, amount: 0 } } }],
  ])("withholds private fields for %s", async (_, changes) => {
    read.mockResolvedValue({ ...receipt, ...changes });
    render(<TrustReceiptPage receiptId="r1" />);
    await screen.findAllByText(sql.sql);
    expectWithheld();
    if ("signature" in changes) expect(screen.queryByText(/server-signed/)).not.toBeInTheDocument();
  });

  it("clears the previous page immediately and rejects a mismatched receipt", async () => {
    read.mockResolvedValue(receipt);
    const page = render(<TrustReceiptPage receiptId="r1" />);
    await screen.findByText(statement);
    page.rerender(<TrustReceiptPage receiptId="other" />);
    expectWithheld();
    await screen.findByText(/No receipt is available/);
    expectWithheld();
  });

  it.each(["builder", "canAnalyze", "ready"] as const)("withholds even a signed ID when %s is lost", async flag => {
    read.mockResolvedValue(receipt);
    const page = render(<TrustReceiptPage receiptId="r1" />);
    await screen.findByText(statement);
    profile[flag] = false;
    page.rerender(<TrustReceiptPage receiptId="r1" />);
    expectWithheld();
    await screen.findByText(sql.sql);
    expectWithheld();
  });

  it.each([WORKSPACE_EVENT, AUTH_EXPIRED_EVENT])("clears open evidence on %s", async event => {
    read.mockResolvedValue(receipt);
    render(<WhyThisNumber receiptId="r1" />);
    open();
    await screen.findByText(statement);
    act(() => { window.dispatchEvent(new Event(event)); });
    expectWithheld();
  });

  it("ignores an allowed response arriving after a denied navigation", async () => {
    let finish!: (value: unknown) => void;
    read.mockReturnValueOnce(new Promise(resolve => { finish = resolve; })).mockResolvedValueOnce(null);
    const page = render(<WhyThisNumber receiptId="r1" />);
    open();
    page.rerender(<WhyThisNumber receiptId="restricted" />);
    await screen.findByText(/No receipt is available/);
    await act(async () => { finish(receipt); });
    expectWithheld();
  });
});
