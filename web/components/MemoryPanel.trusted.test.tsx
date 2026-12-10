// @vitest-environment jsdom
/**
 * PX-4 — the trusted-query write half's handoffs: a proposed row offers Approve and
 * the transition carries the action + actor; a draft that failed verification says
 * so and offers re-verification rather than approval.
 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { TrustedQueryRow } from "@/lib/api";

const listTrustedQueries = vi.fn();
const transitionTrustedQuery = vi.fn();
const getLearningSummary = vi.fn();
const getLearningDatasets = vi.fn();
const listRememberedReadings = vi.fn();
const getConnections = vi.fn();
const getLearningDataset = vi.fn();
const deleteTrustedQuery = vi.fn();

vi.mock("@/lib/api", async importOriginal => {
  const actual = await importOriginal<Record<string, unknown>>();
  return {
    ...actual,
    listTrustedQueries: (...a: unknown[]) => listTrustedQueries(...a),
    transitionTrustedQuery: (...a: unknown[]) => transitionTrustedQuery(...a),
    getLearningSummary: (...a: unknown[]) => getLearningSummary(...a),
    getLearningDatasets: (...a: unknown[]) => getLearningDatasets(...a),
    listRememberedReadings: (...a: unknown[]) => listRememberedReadings(...a),
    getConnections: (...a: unknown[]) => getConnections(...a),
    createTrustedQuery: vi.fn(),
    editTrustedQuery: vi.fn(),
    deleteTrustedQuery: (...a: unknown[]) => deleteTrustedQuery(...a),
    getLearningDataset: (...a: unknown[]) => getLearningDataset(...a),
    revokeRememberedReading: vi.fn(),
    runLearningExport: vi.fn(),
  };
});

const { MemoryPanel } = await import("@/components/MemoryPanel");
// the training corpus moved to the AI Factory's Corpus tab (2026-11-26, A3b): its tests moved with it, unchanged
const { CorpusTab } = await import("@/components/aiFactory/CorpusTab");

const row = (over: Partial<TrustedQueryRow>): TrustedQueryRow => ({
  id: "tq_1", connection_id: "c1", question: "Revenue by region?",
  sql: "SELECT 1", tables: [], note: "", tags: [], status: "proposed",
  version: 1, verification: null, ...over,
});

beforeEach(() => {
  vi.clearAllMocks();
  getLearningSummary.mockResolvedValue({
    ledger: { resolutions: 0, served_total: 0, by_source: {} },
    verdicts: { total: 0, acceptance_rate: null, trend: [] },
    trusted: { queries: 1 },
  });
  getLearningDatasets.mockResolvedValue(null);
  listRememberedReadings.mockResolvedValue([]);
  getConnections.mockResolvedValue([]);
  transitionTrustedQuery.mockResolvedValue({ trusted_query: {}, audit: {} });
});

describe("MemoryPanel trusted governance", () => {
  it("approving a proposed row hands the transition the action and an actor", async () => {
    listTrustedQueries.mockResolvedValue([row({ status: "proposed" })]);
    render(<MemoryPanel />);
    fireEvent.click(await screen.findByTestId("tq-approve-tq_1"));
    await waitFor(() => expect(transitionTrustedQuery).toHaveBeenCalledTimes(1));
    const [id, action, actor] = transitionTrustedQuery.mock.calls[0];
    expect(id).toBe("tq_1");
    expect(action).toBe("approve");
    expect(typeof actor).toBe("string");
    expect((actor as string).length).toBeGreaterThan(0);
  });

  it("a failed-verification draft says it stays out of prompts and never offers Approve", async () => {
    listTrustedQueries.mockResolvedValue([
      row({ id: "tq_2", status: "draft", verification: { passed: false } }),
    ]);
    render(<MemoryPanel />);
    expect(await screen.findByText(/stays a draft, out of every prompt/)).toBeTruthy();
    expect(screen.queryByTestId("tq-approve-tq_2")).toBeNull();
    expect(screen.getByText(/Re-verify & propose/)).toBeTruthy();
  });
});

// Audit R9 — the one Needs you list (Home, Now, the Inbox) carries a trusted query that waits; Memory keeps no "Needs you"
// box of its own: the rows sit under a plain heading in its words, drawn only when one waits.
describe("MemoryPanel keeps no Needs you box", () => {
  it("a waiting trusted query is under Trusted queries to approve, never under Needs you", async () => {
    listTrustedQueries.mockResolvedValue([row({ status: "proposed" })]);
    render(<MemoryPanel />);
    await screen.findByTestId("tq-approve-tq_1");
    const section = screen.getByTestId("memory-needs");
    expect(section).toHaveAccessibleName("Trusted queries to approve");
    expect(section).toHaveTextContent("Revenue by region?");
    expect(document.querySelector('section[aria-label="Needs you"]')).toBeNull();
  });

  it("Remove asks in the app, never the browser's confirm, and removes only on its button", async () => {
    const browserConfirm = vi.spyOn(window, "confirm");
    deleteTrustedQuery.mockResolvedValue({});
    listTrustedQueries.mockResolvedValue([row({ status: "proposed" })]);
    render(<MemoryPanel />);
    fireEvent.click(await screen.findByTestId("tq-delete-tq_1"));
    const dialog = await screen.findByTestId("memory-confirm");
    expect(dialog).toHaveTextContent("Remove this trusted query?");
    expect(browserConfirm).not.toHaveBeenCalled();
    expect(deleteTrustedQuery).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId("memory-confirm-go"));
    await waitFor(() => expect(deleteTrustedQuery).toHaveBeenCalledTimes(1));
    expect(deleteTrustedQuery.mock.calls[0][0]).toBe("tq_1");
    browserConfirm.mockRestore();
  });

  it("nothing waiting draws no section and no empty box", async () => {
    listTrustedQueries.mockResolvedValue([row({ status: "approved" })]);
    render(<MemoryPanel />);
    await screen.findByText("Revenue by region?");
    expect(screen.queryByTestId("memory-needs")).toBeNull();
    expect(screen.queryByText(/No trusted query waits for approval/)).toBeNull();
    expect(document.querySelector('section[aria-label="Needs you"]')).toBeNull();
  });
});

describe("MemoryPanel reads that fail, and the corpus", () => {
  it("trusted queries that could not be read say so — never that there are none", async () => {
    listTrustedQueries.mockRejectedValue(new Error("Failed to fetch trusted queries (500)"));
    render(<MemoryPanel />);
    expect((await screen.findAllByText(/Could not read the trusted queries/)).length).toBeGreaterThan(0);
    expect(screen.queryByText(/None yet/)).toBeNull();
  });

  it("a training corpus that could not be read says so instead of vanishing", async () => {
    listTrustedQueries.mockResolvedValue([]);
    render(<CorpusTab />);
    expect(await screen.findByText(/Could not read the training corpus/)).toBeTruthy();
  });

  it("Memory says where the training corpus went, and opens with the one learned list of the connection in view", async () => {
    listTrustedQueries.mockResolvedValue([]);
    render(<MemoryPanel />);
    expect(await screen.findByTestId("memory-corpus-moved")).toHaveTextContent("is on the AI Factory's Corpus tab");
    expect(screen.queryByTestId("memory-corpus")).toBeNull();
    expect(screen.getByText(/its learned list leads this page/)).toBeTruthy();
  });

  it("inspecting a corpus asks for the dataset it is exported as, and a gate that is no dataset offers none", async () => {
    listTrustedQueries.mockResolvedValue([]);
    getLearningDatasets.mockResolvedValue({
      stats: { sft: { datasets: 1, examples: 0 } },
      gates: { sft: { have: 0, need: 1000, passes: false }, guard_days: { have: 39, need: 30, passes: true } },
    });
    getLearningDataset.mockResolvedValue({ found: true, dataset: { name: "nl2sql-sft", version: 1, row_count: 0 }, lineage: [] });
    render(<CorpusTab />);
    const corpus = await screen.findByTestId("memory-corpus");
    await waitFor(() => expect(corpus.textContent).toContain("39 of 30 days"));
    const inspect = corpus.querySelectorAll("button");
    const names = [...inspect].map(b => b.textContent);
    expect(names).toContain("sft");
    expect(names).not.toContain("guard days");
    fireEvent.click([...inspect].find(b => b.textContent === "sft")!);
    await waitFor(() => expect(getLearningDataset).toHaveBeenCalledWith("nl2sql-sft"));
  });
});
