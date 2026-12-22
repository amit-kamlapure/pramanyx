// @vitest-environment jsdom
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen } from "@/lib/testing";
import { AreaCircle } from "./AreaCircle";

const circle = {
  testId: "returns",
  disc: { x: 50, y: 50, r: 30 },
  area: { id: "returns", name: "Returns", question: "What came back?", counts: { table: 2, metric: 1, sheet: 0 } },
  note: "4 answers this month · 3 items",
  onClick: vi.fn(),
};

// Radix hides a detached anchor. Supply the viewport and circle bounds that jsdom lacks.
beforeEach(() => {
  vi.spyOn(document.documentElement, "clientWidth", "get").mockReturnValue(1024);
  vi.spyOn(document.documentElement, "clientHeight", "get").mockReturnValue(768);
  vi.spyOn(HTMLButtonElement.prototype, "getBoundingClientRect").mockReturnValue(new DOMRect(300, 300, 60, 60));
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  circle.onClick.mockClear();
});

describe("AreaCircle", () => {
  it("delays hover, describes an icon-only circle outside the clipped map, then dismisses on leave", async () => {
    vi.useFakeTimers();
    const { container } = render(<AreaCircle {...circle} />);
    const button = screen.getByRole("button", { name: "Returns · " + circle.note });
    expect(button).not.toHaveAttribute("title");
    fireEvent.pointerMove(button);
    await act(() => vi.advanceTimersByTimeAsync(100));
    expect(screen.queryByRole("tooltip")).toBeNull();
    await act(() => vi.advanceTimersByTimeAsync(250));
    const tip = screen.getByRole("tooltip");
    expect(container).not.toContainElement(tip);
    expect(button).toHaveAttribute("aria-describedby", tip.id);
    expect(tip).toHaveTextContent("Returns");
    expect(tip).toHaveTextContent("What came back?");
    expect(tip).toHaveTextContent(circle.note);
    expect(tip).toHaveTextContent("1 metric · 2 tables");
    expect(tip).not.toHaveTextContent("0 sheets");
    expect(tip).toHaveTextContent(/domain groups assets.*asset is one item.*ontology shows/i);
    expect(tip).not.toHaveTextContent(/curator/i);
    fireEvent.pointerLeave(button);
    expect(screen.queryByRole("tooltip")).toBeNull();
    expect(button).not.toHaveAttribute("aria-describedby");
  });

  it("explains a dotted proposal on Tab and consumes only the first Escape, keeping focus and native activation", async () => {
    const user = userEvent.setup();
    const back = vi.fn();
    render(<div onKeyDown={event => { if (event.key === "Escape" && !event.defaultPrevented) back(); }}>
      <AreaCircle {...circle} area={{ id: "suggested:Commerce", name: "Commerce" }} note={undefined} proposed chosen />
    </div>);
    const button = screen.getByRole("button", { name: "Commerce, suggested area", pressed: true });
    await user.tab();
    expect(button).toHaveFocus();
    expect(button).toHaveAccessibleDescription(/Proposed domain.*dotted.*model.*curator/i);
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("tooltip")).toBeNull();
    expect(button).toHaveFocus();
    expect(back).not.toHaveBeenCalled();
    await user.keyboard("{Escape}{Enter}");
    expect(back).toHaveBeenCalledOnce();
    expect(circle.onClick).toHaveBeenCalledOnce();
  });

  it("cancels a pending hover on click and closes an open tooltip without replacing the button", async () => {
    vi.useFakeTimers();
    render(<AreaCircle {...circle} />);
    const button = screen.getByRole("button");
    fireEvent.pointerMove(button);
    fireEvent.pointerDown(button);
    fireEvent.pointerUp(button);
    fireEvent.click(button);
    await act(() => vi.advanceTimersByTimeAsync(400));
    expect(screen.queryByRole("tooltip")).toBeNull();
    fireEvent.pointerLeave(button);
    fireEvent.pointerOver(button);
    fireEvent.pointerMove(button);
    await act(() => vi.advanceTimersByTimeAsync(400));
    expect(screen.getByRole("tooltip")).toBeInTheDocument();
    fireEvent.pointerMove(button);
    fireEvent.pointerDown(button);
    fireEvent.pointerUp(button);
    fireEvent.click(button);
    expect(screen.queryByRole("tooltip")).toBeNull();
    expect(screen.getByRole("button")).toBe(button);
    expect(circle.onClick).toHaveBeenCalledTimes(2);
  });

  it("ignores a circle that passes under the pointer during a move", async () => {
    vi.useFakeTimers();
    render(<AreaCircle {...circle} />);
    const button = screen.getByRole("button");
    const animations = vi.fn().mockReturnValue([{ playState: "running" }]);
    Object.assign(button, { getAnimations: animations });
    fireEvent.pointerOver(button);
    fireEvent.pointerMove(button);
    animations.mockReturnValue([]);
    await act(() => vi.advanceTimersByTimeAsync(400));
    expect(screen.queryByRole("tooltip")).toBeNull();
    fireEvent.pointerLeave(button);
    fireEvent.pointerOver(button);
    fireEvent.pointerMove(button);
    await act(() => vi.advanceTimersByTimeAsync(400));
    expect(screen.getByRole("tooltip")).toHaveTextContent("Returns");
  });

  it("places the card beside a circle in a short viewport and replaces it when focus moves", async () => {
    const user = userEvent.setup();
    vi.stubGlobal("innerHeight", 400);
    vi.mocked(HTMLButtonElement.prototype.getBoundingClientRect).mockReturnValue(new DOMRect(300, 170, 60, 60));
    render(<>
      <AreaCircle {...circle} />
      <AreaCircle {...circle} testId="stock" area={{ id: "stock", name: "Stock" }} note={undefined} />
    </>);
    await user.tab();
    expect(screen.getByRole("tooltip")).toHaveAttribute("data-side", "right");
    await user.tab();
    expect(screen.getByRole("tooltip")).toHaveTextContent("Stock");
    expect(screen.getByTestId("returns")).not.toHaveAttribute("aria-describedby");
    expect(screen.getByTestId("stock")).toHaveAttribute("aria-describedby", screen.getByRole("tooltip").id);
  });

  it("ignores non-visible focus and map motion, but permits ordinary hover transitions", () => {
    render(<AreaCircle {...circle} area={{ id: "returns", name: "Returns", description: "Refunds and exchanges" }} />);
    const button = screen.getByRole("button");
    const matches = vi.spyOn(button, "matches").mockReturnValue(false);
    act(() => button.focus());
    matches.mockRestore();
    expect(screen.queryByRole("tooltip")).toBeNull();
    act(() => button.blur());
    const animations = vi.fn().mockReturnValue([{ playState: "running" }]);
    Object.assign(button, { getAnimations: animations });
    act(() => button.focus());
    expect(screen.queryByRole("tooltip")).toBeNull();
    act(() => button.blur());
    animations.mockReturnValue([{ playState: "running", transitionProperty: "filter" }]);
    act(() => button.focus());
    expect(screen.getByRole("tooltip")).toHaveTextContent("Refunds and exchanges");
    act(() => button.blur());
    expect(screen.queryByRole("tooltip")).toBeNull();
  });
});
