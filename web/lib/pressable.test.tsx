/**
 * A thing a pointer can click is a thing a keyboard can reach and press (the unslop audit, 2026-12-04: 23 rows, tiles,
 * heads and drop zones answered a click and nothing else).
 */
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { StatTile } from "@/components/brief/StatTile";
import { pressable, pressKeys } from "@/lib/pressable";

describe("pressable", () => {
  it("is announced as a button, sits in the tab order, and Enter or Space does what a click does", () => {
    const act = vi.fn();
    render(<div {...pressable(act)}>Revenue <button>inner</button></div>);
    const el = screen.getByRole("button", { name: /Revenue/ });
    expect(el.tabIndex).toBe(0);
    fireEvent.keyDown(el, { key: "Enter" });
    fireEvent.keyDown(el, { key: " " });
    fireEvent.click(el);
    expect(act).toHaveBeenCalledTimes(3);
  });

  it("leaves a key pressed on a control inside it to that control", () => {
    const act = vi.fn();
    render(<div {...pressable(act)}>Revenue <button>inner</button></div>);
    fireEvent.keyDown(screen.getByRole("button", { name: "inner" }), { key: "Enter" });
    expect(act).not.toHaveBeenCalled();
  });

  it("adds nothing when the element is not clickable now", () => {
    for (const off of [undefined, null, false, "", 0] as const) expect(pressable(off)).toEqual({});
  });
});

describe("pressKeys", () => {
  it("keeps the element's own role (a table row stays a row) and answers Enter", () => {
    const act = vi.fn();
    render(<table><tbody><tr {...pressKeys(act)} onClick={act}><td>Orders</td></tr></tbody></table>);
    const row = screen.getByRole("row");
    expect(row.tabIndex).toBe(0);
    fireEvent.keyDown(row, { key: "Enter" });
    expect(act).toHaveBeenCalledTimes(1);
  });
});

describe("a clickable stat tile", () => {
  it("is pressed from the keyboard and says whether it is open", () => {
    const onClick = vi.fn();
    render(<StatTile label="Revenue" value="$1.2M" expandable open={false} onClick={onClick} />);
    const tile = screen.getByRole("button");
    expect(tile.getAttribute("aria-expanded")).toBe("false");
    fireEvent.keyDown(tile, { key: "Enter" });
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it("is not a button when it has nothing to do", () => {
    render(<StatTile label="Revenue" value="$1.2M" />);
    expect(screen.queryByRole("button")).toBeNull();
  });
});
