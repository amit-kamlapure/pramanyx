// @vitest-environment jsdom
import { render } from "@/lib/testingProfile";
/**
 * The Ask panel's answer, laid out the coworker's way (Stage 1, the user, 2026-11-19). An answer states its figure once in
 * words and once in the exhibit: the summary computed from the rows stands in only when no figure is shown. Seen live — a
 * restored "How many rows does netflix_titles have?" read "…contains 8,807 rows", then "Row Count: 8.8K", then 8.8K.
 */
import { beforeAll, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen } from "@testing-library/react";

import { ChatMessage } from "@/components/ChatMessage";
import { HarnessContext } from "@/components/chat/harnessLook";
import { EMPTY_TURN, type ChatTurn } from "@/lib/chatTurn";

beforeAll(() => {
  vi.stubGlobal("matchMedia", (q: string) => ({
    matches: false, media: q, addListener() {}, removeListener() {},
    addEventListener() {}, removeEventListener() {}, dispatchEvent() { return false; },
  }));
});

const TURN = {
  ...EMPTY_TURN, id: "t1", mode: "ask", status: "done",
  question: "How many rows does netflix_titles have?",
  sql: "SELECT COUNT(*) AS row_count FROM netflix_titles",
  columns: ["row_count"],
  rows: [[8807]],
  headline: "Netflix titles table contains 8,807 rows",
} as ChatTurn;

// as the Ask panel draws a turn: a source panel to open the answer's source in
const inPanel = (turn: ChatTurn) => render(
  <HarnessContext.Provider value={{ on: true }}><ChatMessage turn={turn} connectionId="sheets" onShowSource={() => {}} /></HarnessContext.Provider>);

describe("an answer in the Ask panel", () => {
  it("does not say its figure a third time beside the exhibit", () => {
    inPanel(TURN);
    expect(screen.getByText("Netflix titles table contains 8,807 rows")).toBeInTheDocument();
    expect(screen.queryByText(/Row Count/)).not.toBeInTheDocument();
  });

  it("keeps the words written for the answer", () => {
    inPanel({ ...TURN, narrative: { narrative: "Each row is one title on Netflix.", anomalies: [] } } as unknown as ChatTurn);
    expect(screen.getByText(/Each row is one title on Netflix/)).toBeInTheDocument();
  });

  // Was: "keeps the classic layout's Evidence, one click away beside the SQL" — Show the SQL and Evidence under the
  // exhibit. Since 2026-11-20 the SQL and how it was answered are the answer's source, opened from its foot
  // (`chat/AnswerFoot.test.tsx`), and a one-record answer draws no exhibit at all.
  it("draws no box for one record whose words state its figure, and says a figure they leave out in a line (2026-11-20)", () => {
    inPanel(TURN);
    expect(screen.queryByTestId("answer-exhibit")).not.toBeInTheDocument();
    expect(screen.getAllByText(/8,807/)).toHaveLength(1);                        // the headline, once
    cleanup();
    inPanel({ ...TURN, headline: "The Netflix titles sheet was counted" } as ChatTurn);
    expect(screen.queryByTestId("answer-exhibit")).not.toBeInTheDocument();
    expect(screen.getByText("8,807")).toBeInTheDocument();                        // what the words left out
  });

  it("keeps a chart's exhibit, with no SQL or evidence of its own beside the foot's source", () => {
    inPanel({ ...TURN, columns: ["type", "titles"], rows: [["Movie", 6131], ["TV Show", 2676]],
      headline: "Movies outnumber TV shows" } as ChatTurn);
    // The exhibit shows the records. The count is no longer repeated in a source line.
    const exhibit=screen.getByTestId("answer-exhibit");
    expect(exhibit).toHaveTextContent("Movie6,131");
    expect(exhibit).toHaveTextContent("TV Show2,676");
    expect(screen.queryByText("Show the SQL")).not.toBeInTheDocument();
    expect(screen.queryByText("Evidence")).not.toBeInTheDocument();
  });

  it("keeps suggested questions separate from actions on completed answers", () => {
    const onFollowUp = vi.fn(), onRegenerate = vi.fn();
    render(<HarnessContext.Provider value={{ on: true }}>
      <ChatMessage turn={{ ...TURN, followups: ["Break this out by type"] } as ChatTurn} connectionId="sheets"
        onFollowUp={onFollowUp} onRegenerate={onRegenerate} />
    </HarnessContext.Provider>);
    const fold = screen.getByRole("button", { name: /Follow-ups · 1/ });
    expect(fold).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("Break this out by type")).not.toBeInTheDocument();
    fireEvent.click(fold);
    fireEvent.click(screen.getByText("Break this out by type"));
    expect(onFollowUp).toHaveBeenCalledWith("Break this out by type");
    expect(screen.queryByText("Pin to dashboard")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Answer actions" }));
    const next = screen.getByRole("dialog", { name: "Answer actions" });
    expect(next).toHaveTextContent("Pin to dashboard");
    for (const row of next.querySelectorAll("button")) {
      expect(row).toHaveClass("rt-variant-ghost");
      expect(row.style.justifyContent).toBe("flex-start");
    }
    fireEvent.click(screen.getByText("↺ Ask again"));
    expect(onRegenerate).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(/^More/)).not.toBeInTheDocument();
  });

  it.each(["loading", "error"] as const)("keeps actions off a %s turn even with results", status => {
    inPanel({ ...TURN, status, receiptId: "r" } as ChatTurn);
    expect(screen.queryByRole("button", { name: "Answer actions" })).toBeNull();
  });

  it("draws the deep analysis a conversation ran, though the turn was not asked as one (Agent on the person's dashboard)", () => {
    const REPORT = { headline: "Movies are 69.6% of the catalogue", executive_summary: "Films span 75 years; TV about 25.",
      confidence: "HIGH", observation_period: "", comparison_basis: "", recommendations: [], data_gaps: [],
      attribution_waterfall: [], phases: [] };
    inPanel({ ...TURN, mode: "ask", headline: null, columns: [], rows: [], sql: "", deepReport: REPORT } as unknown as ChatTurn);
    expect(screen.getByText("Movies are 69.6% of the catalogue")).toBeInTheDocument();
  });
});


describe("the time a finished turn took", () => {
  // 2026-12-10: "Completed in 12m 31s · 7 steps" sat over "Answer failed" on a deep analysis the provider had refused
  it("does not recommend a blind retry for a missing ontology", () => {
    inPanel({ ...TURN, status:"error", error:"This metric needs an ontology.", errorDetail:{retryable:true} } as unknown as ChatTurn);
    expect(screen.queryByText(/Retrying is usually safe/)).not.toBeInTheDocument();
    expect(screen.getByText(/matching ontology|data steward/)).toBeInTheDocument();
  });

  it("says a failed turn stopped, and an answered one completed", () => {
    const steps = [{ tool: "run_sql", label: "Ran a query", status: "done" }];
    inPanel({ ...TURN, status: "error", error: "Stopped before answering", elapsedMs: 751_000, converseSteps: steps } as unknown as ChatTurn);
    expect(screen.getByText(/Stopped after 12m 31s/)).toBeInTheDocument();
    expect(screen.queryByText(/Completed in/)).not.toBeInTheDocument();
    cleanup();
    inPanel({ ...TURN, elapsedMs: 4_000, converseSteps: steps } as unknown as ChatTurn);
    expect(screen.getByText(/Completed in/)).toBeInTheDocument();
  });
});

it("keeps answer actions off a restored missing-value refusal", () => {
  inPanel({...TURN, rows:[], columns:[], sql:"", headline:"“campaign or” is not present in this data."});
  expect(screen.queryByRole("button", { name: "Answer actions" })).toBeNull();
});

it.each([true, undefined])("keeps a proposed comparison without results out of the action menu (calendar stop %s)", comparisonUnavailable => {
  inPanel({ ...TURN, queryMode: "direct", comparisonUnavailable, investigationId: "no-data",
    headline: "No complete day yet.", report: {headline:"No complete day yet."},
    columns: [], rows: [], sql: "", followups: ["Compare the two full weeks?"] });
  expect(screen.getByRole("button", {name:/Follow-ups/})).toBeVisible();
  expect(screen.queryByTestId("turn-foot")).toBeNull();
});

it("a restored empty analysis can carry a run ID and a suggested date range without becoming a result", () => {
  inPanel({...TURN, mode:"investigate", headline:null, rows:[], columns:[], sql:"",
    investigationId:"stored", followups:["Compare the previous two weeks?"],
    deepReport:{headline:"No complete day yet.", executive_summary:"", phases:[],
      recommendations:[], attribution_waterfall:[], data_gaps:[], observation_period:"", comparison_basis:""}
  } as unknown as ChatTurn);
  expect(screen.getByRole("button", {name:/Follow-ups/})).toBeVisible();
  expect(screen.queryByRole("button", {name:"Answer actions"})).toBeNull();
});
