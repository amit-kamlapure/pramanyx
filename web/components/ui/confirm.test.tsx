// @vitest-environment jsdom
/**
 * The app asks in the app (audit 2026-12-08, R7a): `askConfirm` / `askText` answer through the one <ConfirmHost/>, and a
 * ratchet over the source holds the browser's own `confirm(` / `alert(` / `prompt(` to the few still to move — a count
 * that may fall, never rise.
 */
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative, resolve } from "node:path";

import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ConfirmHost, askConfirm, askText } from "./confirm";

describe("askConfirm", () => {
  it("answers true on its button and false on Cancel", async () => {
    render(<ConfirmHost />);
    let yes: Promise<boolean> = Promise.resolve(false);
    act(() => { yes = askConfirm({ title: "Delete “AUDIT R7”?", body: "It cannot be undone.", confirm: "Delete", destructive: true }); });
    expect(await screen.findByText("Delete “AUDIT R7”?")).toBeInTheDocument();
    expect(screen.getByText("It cannot be undone.")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("confirm-yes"));
    await expect(yes).resolves.toBe(true);
    expect(screen.queryByTestId("confirm-dialog")).toBeNull();

    let no: Promise<boolean> = Promise.resolve(true);
    act(() => { no = askConfirm({ title: "Again?" }); });
    fireEvent.click(await screen.findByTestId("confirm-no"));
    await expect(no).resolves.toBe(false);
  });

  it("asks for words, and Cancel is not an empty answer", async () => {
    render(<ConfirmHost />);
    let said: Promise<string | null> = Promise.resolve(null);
    act(() => { said = askText({ title: "Dismiss this finding?", label: "Why", confirm: "Dismiss" }); });
    fireEvent.change(await screen.findByLabelText("Why"), { target: { value: " stale period " } });
    fireEvent.click(screen.getByTestId("confirm-yes"));
    await expect(said).resolves.toBe("stale period");
    let left: Promise<string | null> = Promise.resolve("");
    act(() => { left = askText({ title: "Dismiss this finding?", label: "Why" }); });
    fireEvent.click(await screen.findByTestId("confirm-no"));
    await expect(left).resolves.toBeNull();
  });
});

// The browser's dialogs still in the source: lib/api.ts's two "anyway?" approvals and the Memory page's trusted-query
// removal, in files another workstream held when this landed. Lower it when one moves; never raise it.
const BASELINE = 3;
const NATIVE = /(?<![\w.])(?:window\.)?(?:confirm|alert|prompt)\(\s*[`"'(]/g;

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap(name => {
    const path = join(dir, name);
    if (name === "node_modules" || name.startsWith(".")) return [];
    if (statSync(path).isDirectory()) return sources(path);
    return /\.(tsx?|jsx?)$/.test(name) && !/\.test\./.test(name) ? [path] : [];
  });
}

describe("the browser's own dialogs", () => {
  it("are not added — a question is asked with askConfirm or askText", () => {
    const root = resolve(__dirname, "../..");
    const found = ["app", "components", "lib"].flatMap(d => sources(join(root, d))).flatMap(path =>
      [...readFileSync(path, "utf8").matchAll(NATIVE)].map(m => `${relative(root, path)}: ${m[0]}`));
    expect(found.length, found.join("\n")).toBeLessThanOrEqual(BASELINE);
  });
});
