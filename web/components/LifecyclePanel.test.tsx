// @vitest-environment jsdom
/**
 * A canvas's Versions (audit 2026-12-08, R7a): while the read is in flight it says so — "No versions yet" over a
 * canvas with versions was a false empty — and on a canvas, whose changes take effect when made, Revert to goes
 * through the canvas's own door while Publish and Freeze, which no reader honoured, are not offered.
 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LifecyclePanel } from "./LifecyclePanel";

const history = { revisions: [
  { version: 2, state: "draft", created_at: "2026-12-09T10:00:00Z" },
  { version: 1, state: "draft", created_at: "2026-12-09T09:00:00Z" },
], published_version: null };

afterEach(() => vi.unstubAllGlobals());

describe("LifecyclePanel", () => {
  it("says it is reading the versions, never 'no versions', while the read is in flight", () => {
    vi.stubGlobal("fetch", vi.fn(() => new Promise(() => {})));
    render(<LifecyclePanel kind="canvas" naturalKey="canvas:c1" empty="No versions yet." />);
    expect(screen.getByTestId("lifecycle-loading")).toHaveTextContent("Reading the versions…");
    expect(screen.queryByText("No versions yet.")).toBeNull();
  });

  it("on a canvas: Revert to applies through the canvas's door; Publish and Freeze are not offered, and why is said", async () => {
    const fetch = vi.fn(async (_url: string) => new Response(JSON.stringify(history), { status: 200 }));
    vi.stubGlobal("fetch", fetch);
    const applyVersion = vi.fn(async () => {});
    render(<LifecyclePanel kind="canvas" naturalKey="canvas:c1" empty="No versions yet." applyVersion={applyVersion}
      appliesNote="A change to a canvas takes effect when it is made." />);
    expect(await screen.findByText("A change to a canvas takes effect when it is made.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Publish" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Freeze" })).toBeNull();
    expect(screen.queryByTestId("lifecycle-revert-2")).toBeNull();          // the version in use is not reverted to
    fireEvent.click(screen.getByTestId("lifecycle-revert-1"));
    await waitFor(() => expect(applyVersion).toHaveBeenCalledWith(1));
    expect(fetch.mock.calls.some(c => String(c[0]).includes("/lifecycle/canvas/revert"))).toBe(false);
    expect(fetch.mock.calls.some(c => String(c[0]).includes("/freeze"))).toBe(false);
  });
});
