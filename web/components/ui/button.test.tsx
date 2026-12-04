// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { Button } from "@/components/ui/button";

const pressScales = (name: string) => screen.getByRole("button", { name }).classList.contains("aug-press");

describe("an action looks like a button at rest", () => {
  afterEach(cleanup);
  const variantOf = (name: string) => screen.getByRole("button", { name }).className.match(/rt-variant-\w+/)?.[0];

  it("gives an action an outline at rest, never a grey fill (2026-12-04), and none to a row or an icon alone", () => {
    render(<>
      <Button variant="ghost">Check again</Button>
      <Button variant="secondary">Keep</Button>
      <Button variant="plain">A whole row</Button>
      <Button variant="ghost" style={{ justifyContent: "flex-start" }}>A list's line</Button>
      <Button variant="ghost" size="icon-xs" aria-label="Close">×</Button>
    </>);
    expect(variantOf("Check again")).toBe("rt-variant-outline");
    expect(variantOf("Keep")).toBe("rt-variant-outline");
    expect(variantOf("A whole row")).toBe("rt-variant-ghost");
    expect(variantOf("A list's line")).toBe("rt-variant-ghost");
    expect(variantOf("Close")).toBe("rt-variant-ghost");
  });

  it("fills only the chosen one: a secondary that says it is pressed, open, selected or current, and a chosen row", () => {
    const on = (name: string) => screen.getByRole("button", { name }).classList.contains("aug-btn-on");
    render(<>
      <Button variant="secondary">Alone</Button>
      <Button variant="secondary" aria-pressed>Pressed</Button>
      <Button variant="secondary" aria-expanded="true">Open</Button>
      <Button variant="ghost" aria-pressed={false}>Not pressed</Button>
      <Button variant="secondary" style={{ justifyContent: "flex-start" }}>Chosen row</Button>
    </>);
    expect(on("Alone")).toBe(false);
    expect(on("Pressed")).toBe(true);
    expect(on("Open")).toBe(true);
    expect(on("Not pressed")).toBe(false);
    expect(on("Chosen row")).toBe(true);
  });
});

describe("press feedback", () => {
  afterEach(cleanup);

  it("scales the Primary and no other variant", () => {
    render(<>
      <Button>Run</Button>
      <Button variant="secondary">Cancel</Button>
      <Button variant="ghost">Row action</Button>
      <Button variant="outline">Filter</Button>
    </>);
    expect(pressScales("Run")).toBe(true);
    expect(pressScales("Cancel")).toBe(false);
    expect(pressScales("Row action")).toBe(false);
    expect(pressScales("Filter")).toBe(false);
  });

  it("keeps a Primary still when it is static", () => {
    render(<Button static>Submit</Button>);
    expect(pressScales("Submit")).toBe(false);
  });
});
