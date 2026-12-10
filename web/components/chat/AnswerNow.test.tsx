// @vitest-environment jsdom
import { fireEvent, render, screen, waitFor } from "@/lib/testing";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AnswerNow } from "@/components/chat/AnswerNow";
import { answerableRun, DEEP_ANALYSIS_MODE } from "@/lib/api";

const answerRunNow = vi.fn();
vi.mock("@/lib/api", async (original) => ({ ...(await original<typeof import("@/lib/api")>()), answerRunNow: (...a: unknown[]) => answerRunNow(...a) }));
beforeEach(() => { answerRunNow.mockReset(); });

describe("Wrap up and answer (it was \"Answer now\", which did not answer now — R7b)", () => {
  it("asks only when pressed, for this run, and says what happens — never that it is answering now", async () => {
    answerRunNow.mockResolvedValue(undefined);
    render(<AnswerNow runId="inv7" />);
    expect(answerRunNow).not.toHaveBeenCalled();
    // its accessible name is its words, not the explanation on hover
    const button = screen.getByRole("button", { name: "Wrap up and answer" });
    expect(button.tagName).toBe("BUTTON");                 // a native button: in the tab order, Enter and Space press it
    fireEvent.click(button);
    await waitFor(() => expect(screen.getByTestId("answer-now-asked")).toHaveTextContent(
      "no further step will start. The step under way finishes first, then the answer is written from what it has found."));
    expect(screen.getByRole("status")).not.toHaveTextContent(/answering now/i);
    expect(answerRunNow).toHaveBeenCalledWith("inv7");
  });

  it("still says it is wrapping up when its row is drawn again, as a running turn's is (the 2026-12-10 audit)", async () => {
    answerRunNow.mockResolvedValue(undefined);
    const first = render(<AnswerNow runId="inv-redrawn" />);
    fireEvent.click(screen.getByRole("button", { name: "Wrap up and answer" }));
    await waitFor(() => expect(screen.getByTestId("answer-now-asked")).toBeInTheDocument());
    first.unmount();
    render(<AnswerNow runId="inv-redrawn" />);
    expect(screen.getByTestId("answer-now-asked")).toHaveTextContent("Wrapping up");
    expect(screen.queryByRole("button", { name: "Wrap up and answer" })).toBeNull();
    expect(answerRunNow).toHaveBeenCalledTimes(1);
  });

  it("says why a run could not be asked, and can be pressed again", async () => {
    answerRunNow.mockImplementation(async () => { throw new Error("It is not running: there is nothing to answer early."); });
    render(<AnswerNow runId="inv-not-running" />);       // a run of its own: an asked run stays asked in the tab
    fireEvent.click(screen.getByRole("button", { name: "Wrap up and answer" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("It is not running");
    expect(screen.getByRole("button", { name: "Wrap up and answer" })).toBeEnabled();
  });
});

describe("which run a turn can answer early", () => {
  const running = { status: "loading" };

  it("a turn routed deep, by its run", () => {
    expect(answerableRun({ ...running, mode: DEEP_ANALYSIS_MODE, runHandle: "inv7" })).toBe("inv7");
    expect(answerableRun({ ...running, status: "done", mode: DEEP_ANALYSIS_MODE, runHandle: "inv7" })).toBeNull();
  });

  it("a quick turn whose conversation started a deep analysis, until its report lands (2026-11-23)", () => {
    expect(answerableRun({ ...running, mode: "ask" })).toBeNull();                       // a quick answer: no run
    expect(answerableRun({ ...running, mode: "ask", runHandle: "inv9" })).toBe("inv9");  // the analyst's start
    expect(answerableRun({ ...running, mode: "ask", runHandle: "inv9", deepReport: { headline: "…" } })).toBeNull();
  });
});
