// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { Theme } from "@radix-ui/themes";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const putMyPreference = vi.fn(async (_key: string, _value: unknown) => {});
vi.mock("@/lib/api", () => ({ putMyPreference: (key: string, value: unknown) => putMyPreference(key, value) }));

import { LookPanel } from "@/components/LookPanel";
import { DEFAULT_LOOK, PRESETS, forgetLook, getLook } from "@/lib/look";

const panel = () => render(<Theme><LookPanel /></Theme>);

describe("the look panel", () => {
  beforeEach(() => { putMyPreference.mockClear(); });
  afterEach(() => { cleanup(); window.localStorage.clear(); forgetLook(); });

  it("marks the look in force", () => {
    panel();
    // Blue is everyone's default since 2026-11-10 (ROADMAP §6 item 64); indigo is still offered.
    expect(screen.getByRole("radio", { name: "Blue" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("radio", { name: "Indigo" })).toHaveAttribute("aria-checked", "false");
    expect(screen.getByRole("radio", { name: "Teal" })).toHaveAttribute("aria-checked", "false");
    expect(screen.queryByRole("button", { name: "Reset colours and layout" })).toBeNull();
  });

  it("moves keyboard focus and selection together in a colour group", () => {
    panel();
    const group = within(screen.getByRole("radiogroup", { name: "Accent" }));
    const selected = group.getByRole("radio", { name: "Blue" });
    fireEvent.keyDown(selected, { key: "End" });
    const radios = group.getAllByRole("radio");
    const last = radios[radios.length - 1];
    expect(last).toHaveFocus();
    expect(last).toHaveAttribute("aria-checked", "true");
    expect(selected).toHaveAttribute("tabindex", "-1");
    fireEvent.keyDown(last, { key: "ArrowRight" });
    expect(radios[0]).toHaveFocus();
  });

  it("moves the page and writes the person's own setting, one key per knob", () => {
    panel();
    fireEvent.click(screen.getByRole("radio", { name: "Teal" }));
    expect(getLook().accent).toBe("teal");
    expect(putMyPreference.mock.calls).toEqual([["accent", "teal"]]);
    expect(screen.getByRole("radio", { name: "Teal" })).toHaveAttribute("aria-checked", "true");
  });

  it("sets all six knobs from a preset, each written to the person's settings, and marks the preset in force", () => {
    panel();
    const presets = within(screen.getByRole("radiogroup", { name: "Preset" }));
    expect(presets.getByRole("radio", { name: "Pramanyx" })).toHaveAttribute("aria-checked", "true");
    fireEvent.click(presets.getByRole("radio", { name: "Workbench" }));
    expect(getLook()).toEqual(PRESETS.workbench);
    expect(Object.fromEntries(putMyPreference.mock.calls)).toEqual(PRESETS.workbench);
    expect(presets.getByRole("radio", { name: "Workbench" })).toHaveAttribute("aria-checked", "true");
    expect(presets.getByRole("radio", { name: "Pramanyx" })).toHaveAttribute("aria-checked", "false");
    // the page follows the two knobs the Theme does not know, under their own attributes
    expect(screen.getByRole("radio", { name: "On" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("radio", { name: "Source Sans" })).toHaveAttribute("aria-checked", "true");
    // one knob moved by hand and it is no preset any more — the knobs stay the person's own
    fireEvent.click(screen.getByRole("radio", { name: "Teal" }));
    expect(presets.getByRole("radio", { name: "Workbench" })).toHaveAttribute("aria-checked", "false");
    expect(getLook()).toEqual({ ...PRESETS.workbench, accent: "teal" });
  });

  it("offers the way back once the look is not the default, and it stores all six", () => {
    panel();
    fireEvent.click(screen.getByRole("radio", { name: "Sage" }));
    putMyPreference.mockClear();
    fireEvent.click(screen.getByRole("button", { name: "Reset colours and layout" }));
    expect(getLook()).toEqual(DEFAULT_LOOK);
    expect(Object.fromEntries(putMyPreference.mock.calls)).toEqual(DEFAULT_LOOK);
  });
});
