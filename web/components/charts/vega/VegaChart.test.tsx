// @vitest-environment jsdom
import { act, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { VegaChart } from "./VegaChart";

const { compile, run, finalize } = vi.hoisted(() => ({
  compile: vi.fn((spec: unknown) => ({ spec })),
  run: vi.fn(async () => {}),
  finalize: vi.fn(),
}));

vi.mock("vega-lite", () => ({ compile }));
vi.mock("vega-tooltip", () => ({ Handler: class { call = vi.fn(); } }));
vi.mock("vega", () => ({
  parse: (spec: unknown) => spec,
  View: class {
    // Vega clears the entire host, including any React-owned nodes inside.
    constructor(_runtime: unknown, { container }: { container: Element }) { container.textContent = ""; }
    tooltip() {}
    addEventListener() {}
    runAsync = run;
    finalize = finalize;
  },
}));

let width: number;
let notify: () => void;
const observe = vi.fn();
beforeEach(() => {
  width = 460;
  vi.spyOn(Element.prototype, "clientWidth", "get").mockImplementation(() => width);
  vi.stubGlobal("ResizeObserver", class {
    constructor(callback: () => void) { notify = callback; }
    observe = observe;
    disconnect() {}
  });
});

afterEach(() => {
  vi.clearAllMocks();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

async function resize(w: number) {
  width = w;
  await act(async () => {
    notify();
    await new Promise(requestAnimationFrame);
  });
}

it("keeps the first view on observe and only recompiles on a real width change", async () => {
  render(<VegaChart spec={{ mark: "bar" }} />);
  await waitFor(() => expect(run).toHaveBeenCalledOnce());
  await resize(460);
  expect(compile).toHaveBeenCalledOnce();
  expect(finalize).not.toHaveBeenCalled();
  await resize(546);
  await resize(546);
  expect(compile.mock.calls.map(([spec]) => spec)).toEqual([
    { mark: "bar", width: 460, height: 300 },
    { mark: "bar", width: 546, height: 300 },
  ]);
  expect(run).toHaveBeenCalledTimes(2);
  expect(finalize).toHaveBeenCalledOnce();
});

it("waits for a visible host and still redraws on spec, height and theme changes", async () => {
  width = 0;
  const { rerender } = render(<VegaChart spec={{ mark: "bar" }} />);
  await waitFor(() => expect(observe).toHaveBeenCalledOnce());
  expect(compile).not.toHaveBeenCalled();
  await resize(460);
  expect(run).toHaveBeenCalledOnce();
  const spec = { mark: "line" };
  rerender(<VegaChart spec={spec} />);
  await waitFor(() => expect(run).toHaveBeenCalledTimes(2));
  rerender(<VegaChart spec={spec} height={200} />);
  await waitFor(() => expect(run).toHaveBeenCalledTimes(3));
  const root = document.documentElement;
  const previous = root.getAttribute("data-theme");
  try {
    root.setAttribute("data-theme", previous === "dark" ? "light" : "dark");
    await waitFor(() => expect(run).toHaveBeenCalledTimes(4));
    await resize(460);
    expect(compile).toHaveBeenCalledTimes(4);
    expect(compile.mock.calls.at(-1)?.[0]).toEqual({ mark: "line", width: 460, height: 200 });
  } finally {
    if (previous === null) root.removeAttribute("data-theme");
    else root.setAttribute("data-theme", previous);
  }
});

it("retries a failed compile at the same width", async () => {
  compile.mockImplementationOnce(() => { throw new Error("Compile failed"); });
  render(<VegaChart spec={{ mark: "bar" }} />);
  await screen.findByText("Compile failed");
  await resize(460);
  expect(screen.queryByText("Compile failed")).toBeNull();
  expect(run).toHaveBeenCalledOnce();
  await resize(460);
  expect(compile).toHaveBeenCalledTimes(2);
});

it("retries a rejected draw without letting an old rejection invalidate a newer view", async () => {
  run.mockRejectedValueOnce(new Error("Draw failed"));
  render(<VegaChart spec={{ mark: "bar" }} />);
  await screen.findByText("Draw failed");
  let fail!: (reason: Error) => void;
  run.mockImplementationOnce(() => new Promise<void>((_resolve, reject) => { fail = reject; }));
  await resize(460);
  await resize(610);
  expect(screen.queryByText("Draw failed")).toBeNull();
  await act(async () => fail(new Error("Old failure")));
  expect(screen.queryByText("Old failure")).toBeNull();
  await resize(610);
  expect(compile).toHaveBeenCalledTimes(3);
});
