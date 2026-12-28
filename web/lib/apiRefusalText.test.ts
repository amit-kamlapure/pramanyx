/**
 * A refusal the server explains as an OBJECT reaches the screen as a sentence.
 *
 * 2026-10-07, the metric editor: pressing Approve on an Uber metric showed "[object Object]" under
 * the buttons. Approving a metric is high-risk, so the approval gate answered 428 with
 * `{error: "approval_required", action, hint, …}`, and `transitionMetric` did `new Error(detail)`.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { downloadAnswerPdf, transitionMetric } from "./api";
import { getActiveWorkspace, setActiveWorkspace } from "./workspace";

function refuse(status: number, detail: unknown) {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail }), { status })));
}

afterEach(() => vi.unstubAllGlobals());

describe("answer downloads", () => {
  it.each([403, 404, 200])("discards a delayed response if final access is unconfirmed (%d)", async status => {
    const request = vi.fn()
      .mockResolvedValueOnce(new Response("report"))
      .mockResolvedValueOnce(new Response(null, { status }));
    vi.stubGlobal("fetch", request);
    await expect(downloadAnswerPdf("saved35")).rejects.toThrow(/confirm download access/);
    expect(request).toHaveBeenCalledTimes(2);
    expect(request).toHaveBeenLastCalledWith(request.mock.calls[0][0],
      { method: "HEAD", cache: "no-store", redirect: "error" });
  });

  it("refuses a denied response before opening a file", async () => {
    refuse(403, "Workspace access required");
    await expect(downloadAnswerPdf("saved35")).rejects.toThrow(/Workspace access required/);
  });

  it("discards a file when its workspace changes during the transfer", async () => {
    const original = getActiveWorkspace();
    try {
      setActiveWorkspace("initial");
      vi.stubGlobal("fetch", vi.fn(async () => ({
        ok: true,
        blob: async () => {
          setActiveWorkspace("other");
          return new Blob(["report"]);
        },
      })));
      await expect(downloadAnswerPdf("saved35")).rejects.toThrow(/Workspace changed/);
    } finally {
      setActiveWorkspace(original);
    }
  });
});

/** The error a call rejected with — and a failure of its own when it did not reject. */
async function failure(call: Promise<unknown>): Promise<Error> {
  try {
    await call;
  } catch (e) {
    return e as Error;
  }
  throw new Error("expected the call to be refused");
}

describe("a structured refusal is read, not stringified", () => {
  it("the approval gate's 428 says approval comes first, naming the action", async () => {
    refuse(428, { error: "approval_required", action: "metric.approve", scope: "rides", risk: "high",
                  hint: "High-risk action 'metric.approve' requires approval." });
    const err = await failure(transitionMetric("rides", "approve", "workspace"));
    expect(err.message).not.toContain("[object Object]");
    expect(err.message).toBe('This needs approval first: approve "metric.approve" in the approval prompt, then try again.');
  });

  it("a {code, why} refusal shows its why", async () => {
    refuse(403, { code: "ORGANISATION_SCOPE_DENIED", why: "'org:b' is another organisation's scope" });
    const err = await failure(transitionMetric("rides", "approve", "org:b"));
    expect(err.message).toBe("'org:b' is another organisation's scope");
  });

  it("a plain sentence and an unexplained refusal still read as before", async () => {
    refuse(404, "Metric 'rides' not found for connection 'workspace'.");
    expect((await failure(transitionMetric("rides", "approve"))).message)
      .toBe("Metric 'rides' not found for connection 'workspace'.");
    refuse(500, { unexpected: true });
    expect((await failure(transitionMetric("rides", "approve"))).message)
      .toBe("Changing the metric's state failed (500)");
  });
});
