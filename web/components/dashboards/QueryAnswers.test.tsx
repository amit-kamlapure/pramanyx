/**
 * Each query's answers kept for the canvas (2026-12-03, the user: "the Viz editor load takes a lot of time… Do we need
 * cache all the data/SQL outputs?"): asked once for what was asked and shared; the chart editor reads any answer of its
 * query the canvas holds; "Read just now" lets them go and each view asks again.
 */
import { act, render, screen, waitFor } from "@/lib/testing";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({ appCall: vi.fn() }));
vi.mock("@/lib/api", async (original) => ({ ...(await original<typeof import("@/lib/api")>()), ...api }));

import { forgetAnswers, useQueryAnswer } from "@/components/dashboards/QueryViewPiece";
import type { DashboardQueryDef } from "@/lib/dashboards/catalog";

const DEF: DashboardQueryDef = { label: "Centres", op: "query", args: { object_type: "Order", measures: [{ agg: "count", name: "n" }] } };

function Reader({ id, args, anyAnswer = false }: { id: string; args: Record<string, unknown>; anyAnswer?: boolean }) {
  const { answer, reading } = useQueryAnswer("c", DEF, args, { anyAnswer });
  return <span data-testid={id}>{reading ? "reading" : String(answer?.rows[0]?.[0] ?? "none")}</span>;
}

beforeEach(() => {
  forgetAnswers();
  api.appCall.mockReset();
  api.appCall.mockImplementation(async (_c: string, _op: string, args: { centre?: string }) =>
    ({ ok: true, result: { columns: ["n"], rows: [[args.centre === "Houston TX" ? 7 : 42]] } }));
});

describe("a canvas's answers", () => {
  it("are asked once for what was asked, and shared by every view that asks the same", async () => {
    render(<><Reader id="a" args={{ centre: "Houston TX" }} /><Reader id="b" args={{ centre: "Houston TX" }} /></>);
    await waitFor(() => expect(screen.getByTestId("a")).toHaveTextContent("7"));
    expect(screen.getByTestId("b")).toHaveTextContent("7");
    expect(api.appCall).toHaveBeenCalledTimes(1);
  });

  it("give the chart editor any answer of its query the canvas holds, at once — never asked again", async () => {
    const { rerender } = render(<Reader id="view" args={{ centre: "Houston TX" }} />);
    await waitFor(() => expect(screen.getByTestId("view")).toHaveTextContent("7"));
    rerender(<><Reader id="view" args={{ centre: "Houston TX" }} /><Reader id="editor" args={{}} anyAnswer /></>);
    expect(screen.getByTestId("editor")).toHaveTextContent("7");
    expect(api.appCall).toHaveBeenCalledTimes(1);
  });

  it("are let go by Read just now, and each view asks again", async () => {
    render(<Reader id="a" args={{}} />);
    await waitFor(() => expect(screen.getByTestId("a")).toHaveTextContent("42"));
    api.appCall.mockResolvedValue({ ok: true, result: { columns: ["n"], rows: [[43]] } });
    act(() => forgetAnswers());
    await waitFor(() => expect(screen.getByTestId("a")).toHaveTextContent("43"));
    expect(api.appCall).toHaveBeenCalledTimes(2);
  });
});
