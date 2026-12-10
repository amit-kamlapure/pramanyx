// @vitest-environment jsdom
/**
 * Evidence, redone to CLARITY: claims sit under the question their run asked (never the run's id), a ledger that could
 * not be read says so instead of "no claims yet", "Claims to review" carries the unreviewed claims with a door to them
 * (the one list says they wait, audit R9), and a
 * review that is not saved says so and puts the claim back.
 */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { EvidenceClaim } from "@/lib/api";
import { InspectorHost, InspectorProvider } from "@/components/shell/Inspector";
import { PageChromeProvider } from "@/components/shell/PageChrome";
import { OpenInQueryProvider } from "@/lib/openInQuery";

const getRecentEvidenceClaims = vi.fn();
const listRuns = vi.fn();
const submitClaimFeedback = vi.fn();

vi.mock("@/lib/api", async importOriginal => {
  const actual = await importOriginal<Record<string, unknown>>();
  return {
    ...actual,
    getRecentEvidenceClaims: (...a: unknown[]) => getRecentEvidenceClaims(...a),
    getInvestigationsList: (...a: unknown[]) => listRuns(...a),
    submitClaimFeedback: (...a: unknown[]) => submitClaimFeedback(...a),
  };
});

const { EvidencePanel, splitClaim, tablesRead } = await import("@/components/EvidencePanel");

const claim = (over: Partial<EvidenceClaim>): EvidenceClaim => ({
  id: "cl_1", investigation_id: "run_a", hypothesis_id: null, claim_text: "Revenue rose: up 3% on price.",
  sql_source: "SELECT 1", metric_used: null, data_freshness: null, confidence: null,
  created_at: "2026-10-13T09:08:00Z", owner_feedback: null, feedback_note: null,
  downstream_recommendations: [], outcome_status: null, ...over,
});

const SCHEDULED = "[Scheduled-run context — written by code, not inferred]\nThis is a scheduled daily run.\n\nWhat changed in theLook in the last day? Give me the top three findings.";

beforeEach(() => {
  vi.clearAllMocks();
  listRuns.mockResolvedValue([{ id: "run_a", question: SCHEDULED }]);
  submitClaimFeedback.mockResolvedValue({});
});

describe("EvidencePanel", () => {
  it("heads a run's claims with the question it asked, never its id; an unnamed run is labelled", async () => {
    getRecentEvidenceClaims.mockResolvedValue([
      claim({ id: "a1" }), claim({ id: "b1", investigation_id: "run_b_123456789" }),
    ]);
    render(<EvidencePanel connectionId="c1" />);
    const runs = await screen.findAllByTestId("evidence-run");
    expect(runs[0].textContent).toContain("What changed in theLook in the last day?");
    expect(runs[0].textContent).not.toContain("Scheduled-run context");
    expect(runs[0].textContent).not.toContain("run_a");
    expect(runs[1].textContent).toContain("deep analysis run_b_12");
  });

  it("a ledger that could not be read says so, with Retry — never that there are no claims", async () => {
    getRecentEvidenceClaims.mockRejectedValue(new Error("the ledger answered 500"));
    render(<EvidencePanel connectionId="c1" />);
    expect(await screen.findByText(/Could not read the claim ledger/)).toBeTruthy();
    expect(screen.queryByText(/No claims yet/)).toBeNull();
    expect(screen.getByText("Retry")).toBeTruthy();
  });

  it("Claims to review counts the unreviewed claims, and Review narrows the list to them", async () => {
    getRecentEvidenceClaims.mockResolvedValue([
      claim({ id: "a1", claim_text: "Reviewed one: fine.", owner_feedback: "validated" }),
      claim({ id: "a2", claim_text: "Open one: still open." }),
    ]);
    render(<EvidencePanel connectionId="c1" />);
    const needs = await screen.findByTestId("evidence-needs");
    expect(needs).toHaveAccessibleName("Claims to review");
    expect(screen.queryByLabelText("Needs you")).toBeNull();
    expect(needs.textContent).toContain("1 claim no one has reviewed");
    fireEvent.click(within(needs).getByText("Review"));
    const rows = screen.getAllByTestId("evidence-claim");
    expect(rows).toHaveLength(1);
    expect(rows[0].textContent).toContain("Open one");
  });

  it("with every claim reviewed, the section draws nothing; a disputed claim still waits", async () => {
    getRecentEvidenceClaims.mockResolvedValue([claim({ owner_feedback: "validated" })]);
    const { unmount } = render(<EvidencePanel connectionId="c1" />);
    await screen.findAllByTestId("evidence-claim");
    expect(screen.queryByTestId("evidence-needs")).toBeNull();
    unmount();
    getRecentEvidenceClaims.mockResolvedValue([claim({ owner_feedback: "disputed" })]);
    render(<EvidencePanel connectionId="c1" />);
    const needs = await screen.findByTestId("evidence-needs");
    expect(needs.textContent).toContain("1 claim disputed");
    expect(needs.textContent).not.toContain("no one has reviewed");
  });

  it("a review is sent with the claim's run, and one that is not saved says so and is put back", async () => {
    getRecentEvidenceClaims.mockResolvedValue([claim({ id: "a1" })]);
    submitClaimFeedback.mockRejectedValueOnce(new Error("Claim not found"));
    render(<EvidencePanel connectionId="c1" />);
    const reader = await screen.findByTestId("evidence-reader");
    fireEvent.click(within(reader).getByText("Needs context"));
    await waitFor(() => expect(submitClaimFeedback).toHaveBeenCalledWith("run_a", "a1", "needs_context"));
    expect(await within(reader).findByText(/Not saved — Claim not found/)).toBeTruthy();
    expect(within(reader).getByText("Needs context").closest("button")?.getAttribute("aria-pressed")).toBe("false");
  });

  it("disputing a finding asks what is true instead and sends it; nothing is sent until there are words", async () => {
    getRecentEvidenceClaims.mockResolvedValue([claim({ id: "a1", claim_kind: "finding" })]);
    submitClaimFeedback.mockResolvedValueOnce(claim({ id: "v2", claim_text: "Revenue rose: up 2% on price.",
      owner_feedback: "disputed", feedback_note: "test orders included" }));
    render(<EvidencePanel connectionId="c1" />);
    const reader = await screen.findByTestId("evidence-reader");
    fireEvent.click(within(reader).getByText("Disputed"));
    const words = within(reader).getByTestId("dispute-words");
    expect(submitClaimFeedback).not.toHaveBeenCalled();
    expect(within(words).getByText("Send").closest("button")).toBeDisabled();
    fireEvent.change(within(words).getByRole("textbox", { name: "What is true instead" }),
      { target: { value: "Revenue rose: up 2% on price." } });
    fireEvent.change(within(words).getByRole("textbox", { name: "Why (optional)" }), { target: { value: "test orders included" } });
    fireEvent.click(within(words).getByText("Send"));
    await waitFor(() => expect(submitClaimFeedback).toHaveBeenCalledWith("run_a", "a1", "disputed",
      { corrected: "Revenue rose: up 2% on price.", note: "test orders included" }));
    // the row takes the claim as it now stands and keeps the id it was opened by
    await waitFor(() => expect(screen.getAllByTestId("evidence-claim")[0]).toHaveTextContent("up 2% on price."));
    expect(within(screen.getByTestId("evidence-reader")).getByText("test orders included")).toBeTruthy();
  });

  it("disputing a hypothesis asks why it is false, not for a correction", async () => {
    getRecentEvidenceClaims.mockResolvedValue([claim({ id: "h1", claim_kind: "hypothesis", sql_source: null })]);
    render(<EvidencePanel connectionId="c1" />);
    const reader = await screen.findByTestId("evidence-reader");
    fireEvent.click(within(reader).getByText("Disputed"));
    const words = within(reader).getByTestId("dispute-words");
    expect(within(words).queryByRole("textbox", { name: "Why (optional)" })).toBeNull();
    fireEvent.change(within(words).getByRole("textbox", { name: "Why it is false" }), { target: { value: "flat all month" } });
    fireEvent.click(within(words).getByText("Send"));
    await waitFor(() => expect(submitClaimFeedback).toHaveBeenCalledWith("run_a", "h1", "disputed", { note: "flat all month" }));
  });

  it("names the tables a claim's query reads — quotes off, its own WITH steps left out", () => {
    expect(tablesRead("WITH baseline AS (SELECT 1 FROM `thelook.order_items`), stats AS (SELECT 1 FROM baseline)\n" +
      "SELECT * FROM stats JOIN \"thelook\".\"users\" u ON TRUE")).toEqual(["order_items", "users"]);
    expect(tablesRead("SELECT EXTRACT(YEAR FROM created_at) FROM orders o CROSS JOIN UNNEST(o.tags) AS t")).toEqual(["orders"]);
    expect(tablesRead(null)).toEqual([]);
  });

  it("splits a claim at its headline", () => {
    expect(splitClaim("Revenue rose: up 3% on price.")).toEqual({ head: "Revenue rose", rest: "up 3% on price." });
    expect(splitClaim("One sentence only")).toEqual({ head: "One sentence only", rest: "" });
  });

  it("searches the claims, the question behind them and their queries", async () => {
    getRecentEvidenceClaims.mockResolvedValue([
      claim({ id: "a1", claim_text: "Revenue rose: up 3% on price.", sql_source: "SELECT 1 FROM thelook.order_items" }),
      claim({ id: "a2", claim_text: "Returns fell: down 2%.", sql_source: "SELECT 1 FROM thelook.returns" }),
    ]);
    render(<EvidencePanel connectionId="c1" />);
    await screen.findAllByTestId("evidence-claim");
    fireEvent.change(screen.getByRole("textbox", { name: "Search claims" }), { target: { value: "order_items" } });
    expect(screen.getAllByTestId("evidence-claim").map(r => r.textContent)).toEqual([expect.stringContaining("Revenue rose")]);
    expect(screen.getByTestId("evidence-list")).toHaveTextContent("1 of 2 shown");
    fireEvent.change(screen.getByRole("textbox", { name: "Search claims" }), { target: { value: "nothing like this" } });
    expect(screen.getByTestId("evidence-list")).toHaveTextContent("No claim matches.");
  });
});

describe("EvidencePanel in the app", () => {
  const inApp = (open = vi.fn()) => render(
    <OpenInQueryProvider value={open}><PageChromeProvider pageKey="evidence"><InspectorProvider pageKey="evidence">
      <EvidencePanel connectionId="c1" /><InspectorHost />
    </InspectorProvider></PageChromeProvider></OpenInQueryProvider>);
  const tab = (name: string) => { const t = screen.getByRole("tab", { name }); fireEvent.mouseDown(t); fireEvent.click(t); };

  it("opens a chosen claim in the inspector — nothing beside the list until one is chosen", async () => {
    getRecentEvidenceClaims.mockResolvedValue([
      claim({ id: "a1", claim_text: "Revenue rose: up 3% on price.", metric_used: "revenue", hypothesis_id: "baseline" }),
      claim({ id: "a2", claim_text: "Returns fell: down 2%.", owner_feedback: "validated" }),
    ]);
    const open = vi.fn();
    inApp(open);
    const rows = await screen.findAllByTestId("evidence-claim");
    expect(screen.queryByTestId("evidence-reader")).toBeNull();
    expect(rows[1]).toHaveTextContent("validated");
    expect(rows[0]).toHaveTextContent("not reviewed");
    fireEvent.click(rows[0]);
    expect(rows[0]).toHaveAttribute("aria-selected", "true");
    const panel = screen.getByRole("complementary", { name: /^Inspector:/ });
    const reader = within(panel).getByTestId("evidence-reader");
    expect(reader).toHaveTextContent("Narrative");
    expect(reader).toHaveTextContent("up 3% on price.");
    fireEvent.click(within(reader).getByText("Validated"));
    await waitFor(() => expect(submitClaimFeedback).toHaveBeenCalledWith("run_a", "a1", "validated"));
    await waitFor(() => expect(within(screen.getByRole("complementary", { name: /^Inspector:/ })).getByText("Validated")
      .closest("button")?.getAttribute("aria-pressed")).toBe("true"));
    tab("Definition");
    expect(screen.getByTestId("evidence-query")).toHaveTextContent("SELECT 1");
    fireEvent.click(screen.getByRole("button", { name: "Open in SQL Editor" }));
    expect(open).toHaveBeenCalledWith(expect.objectContaining({ sql: "SELECT 1", connId: "c1", mode: "sql" }));
    tab("Provenance");
    for (const said of ["What changed in theLook in the last day?", "Stagebaseline", "a1", "run_a"]) {
      expect(screen.getByRole("complementary", { name: /^Inspector:/ })).toHaveTextContent(said);
    }
  });

  it("Review under Claims to review opens the first unreviewed claim", async () => {
    getRecentEvidenceClaims.mockResolvedValue([
      claim({ id: "a1", claim_text: "Reviewed one: fine.", owner_feedback: "validated" }),
      claim({ id: "a2", claim_text: "Open one: still open." }),
    ]);
    inApp();
    const needs = await screen.findByTestId("evidence-needs");
    fireEvent.click(within(needs).getByText("Review"));
    expect(screen.getAllByTestId("evidence-claim")).toHaveLength(1);
    expect(screen.getByRole("complementary", { name: /^Inspector:/ })).toHaveTextContent("Open one");
  });
});
