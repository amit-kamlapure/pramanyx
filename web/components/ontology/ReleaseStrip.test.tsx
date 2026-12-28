// @vitest-environment jsdom
/**
 * Arc OC-2 — the release strip: which release everyone reads, each waiting change with its class and what it
 * touches, Publish refused while a change would break something, and a discard of one change sent with its kind and id.
 *
 * Since the Ontology tab was laid out as its approved mockup (2026-10-10) the release is a chip in the tab's bar —
 * "Release 2 · 9 Oct" — and, while changes wait, the chip says how many and opens them, with Publish and Discard.
 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ReleaseStrip } from "./ReleaseStrip";

type Call = { url: string; method: string };

function serve(state: unknown) {
  const calls: Call[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url: String(url), method: init?.method ?? "GET" });
    if (String(url).includes("/ontology/release/discard")) return new Response(JSON.stringify({ discarded: 1 }));
    if (String(url).includes("/ontology/release/publish")) {
      return new Response(JSON.stringify({ number: 3, id: "c/s@3", restated_claims: ["a1"] }));
    }
    return new Response(JSON.stringify(state));
  }));
  return calls;
}

const meaning = {
  element: "ontology:c/s/process/fulfilment", kind: "process", target_id: "fulfilment", change: "changed",
  class: "MEANING", reasons: [{ class: "MEANING", why: "the promise 'delivery' changed: within_days 5 → 7" }],
  fields: ["changed stages[2].promise.within_days"], by: "ana",
  touches: { claims: [{ id: "a1", key: "claim:x", text: "late deliveries were 12%", definition_version: "c/s@2" }],
             cards: [], automations: [{ id: "u1", name: "Delivery watch", how: "its trigger watches the process" }] },
};
const breaking = { ...meaning, element: "ontology:c/s/entity/Review", kind: "entity", target_id: "Review",
  change: "withdrawn", class: "ERR", reasons: [{ class: "ERR", why: "it is withdrawn, and 1 thing relies on it" }],
  touches: { claims: [], cards: [], automations: [] } };

function state(draft: unknown[]) {
  return { connection_id: "c", schema_name: "s", releases: [], review_id: "reviewed",
           published: { number: 2, id: "c/s@2", at: "2026-10-09T08:41:25+00:00", by: "ana", note: "", elements: 4 },
           draft };
}

afterEach(() => vi.unstubAllGlobals());

describe("ReleaseStrip", () => {
  it("with nothing waiting, is one chip naming the release everyone reads — and offers no publish", async () => {
    serve(state([]));
    render(<ReleaseStrip connectionId="c" schema="s" onChanged={() => {}} />);
    const chip = await screen.findByTestId("release-chip");
    expect(chip.textContent).toBe("Release 2 · 9 Oct · History");
    expect(chip.getAttribute("title")).toMatch(/^Live · release 2, published /);
    expect(screen.queryByRole("button", { name: "Publish" })).toBeNull();
  });

  it("says which release everyone reads and what each change touches", async () => {
    serve(state([meaning]));
    render(<ReleaseStrip connectionId="c" schema="s" onChanged={() => {}} />);
    const chip = await screen.findByTestId("release-chip");
    expect(chip.textContent).toBe("Release 2 · 9 Oct · 1 to publish");
    fireEvent.click(chip);
    expect(await screen.findByText(/1 change pending/)).toBeTruthy();
    expect(screen.getByText(/release 2 is live/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Review the changes" }));
    expect(screen.getByText("changes a meaning")).toBeTruthy();
    expect(screen.getByText(/within_days 5 → 7/)).toBeTruthy();
    expect(screen.getByText(/Touches 1 claim · 1 automation: Delivery watch/)).toBeTruthy();
    expect(screen.getByText(/publishing restates the claims/)).toBeTruthy();
  });

  it("refuses to publish while a change would break something, and discards one change by its id", async () => {
    const calls = serve(state([breaking, meaning]));
    const changed = vi.fn();
    render(<ReleaseStrip connectionId="c" schema="s" onChanged={changed} />);
    fireEvent.click(await screen.findByTestId("release-chip"));
    const publish = await screen.findByRole("button", { name: "Publish" });
    expect((publish as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Review the changes" }));
    fireEvent.click(screen.getAllByRole("button", { name: "Discard" })[0]);
    await waitFor(() => expect(changed).toHaveBeenCalled());
    const discard = calls.find(c => c.url.includes("/ontology/release/discard"));
    expect(discard?.method).toBe("POST");
    expect(discard?.url).toContain("kind=entity");
    expect(discard?.url).toContain("target_id=Review");
    expect(discard?.url).toContain("review_id=reviewed");
  });

  it("publishes and says how many claims were restated", async () => {
    const calls = serve(state([meaning]));
    render(<ReleaseStrip connectionId="c" schema="s" onChanged={() => {}} />);
    fireEvent.click(await screen.findByTestId("release-chip"));
    expect((await screen.findByRole("button", { name: "Publish" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Review the changes" }));
    fireEvent.click(screen.getByRole("button", { name: "Publish" }));
    expect(await screen.findByText("Published release 3 — 1 claim restated")).toBeTruthy();
    expect(calls.some(c => c.url.includes("/ontology/release/publish") && c.url.includes("review_id=reviewed") && c.method === "POST")).toBe(true);
  });
});

describe("Current release ownership", () => {
  const reviewed = { release_id: "c/s@2", may_assign: true, current_owner: null, version: "stamp", handoffs: [] };
  async function loadOwner(ownership = reviewed) {
    serve({ ...state([]), releases: [state([]).published], ownership });
    render(<ReleaseStrip connectionId="c" schema="selected" onChanged={() => {}} />);
    fireEvent.click(await screen.findByTestId("release-chip"));
    return screen.getByTestId("release-ownership");
  }

  it("keeps the original publisher and assigns only the reviewed release and effective schema", async () => {
    const row = await loadOwner();
    const post = vi.mocked(fetch);
    post.mockResolvedValueOnce(new Response(JSON.stringify({ ...reviewed, version: "next",
      current_owner: "bo", handoffs: [{ by: "admin", at: "2026-12-28T00:00:00Z", from_owner: null, to_owner: "bo" }] })));
    fireEvent.click(screen.getByRole("button", { name: "Assign owner" }));
    const confirm = screen.getByRole("button", { name: "Confirm assignment" });
    expect(confirm).toBeDisabled();
    fireEvent.change(screen.getByLabelText("New owner account"), { target: { value: " bo " } });
    fireEvent.click(confirm);
    await screen.findByText(/admin assigned bo/);
    expect(row).not.toBeInTheDocument();
    expect(screen.getByTestId("release-ownership")).toHaveTextContent("Current owner · bo");
    expect(screen.getByTestId("release-strip")).toHaveTextContent("· ana");
    const [url, opts] = post.mock.calls.at(-1)!;
    expect(String(url)).toContain("/ontology/release/owner?connection_id=c&schema_name=s");
    expect(opts?.method).toBe("POST");
    expect(JSON.parse(String(opts?.body))).toEqual({ release_id: "c/s@2", version: "stamp", owner_id: "bo" });
  });

  it("keeps a rejected handoff unconfirmed and offers a fresh review", async () => {
    await loadOwner();
    vi.mocked(fetch).mockResolvedValueOnce(new Response(JSON.stringify({ detail: "Owner changed" }), { status: 409 }));
    fireEvent.click(screen.getByRole("button", { name: "Assign owner" }));
    fireEvent.change(screen.getByLabelText("New owner account"), { target: { value: "bo" } });
    fireEvent.click(screen.getByRole("button", { name: "Confirm assignment" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Owner changed");
    expect(screen.getByTestId("release-ownership")).toHaveTextContent("Unassigned");
    expect(screen.getByRole("button", { name: "Refresh release" })).toBeEnabled();
  });

  it("does not offer handoff to a reader", async () => {
    expect(await loadOwner({ ...reviewed, may_assign: false })).toHaveTextContent("Unassigned");
    expect(screen.queryByRole("button", { name: "Assign owner" })).toBeNull();
  });
});
