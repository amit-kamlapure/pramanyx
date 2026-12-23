// @vitest-environment jsdom
import { Theme } from "@radix-ui/themes";
import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { PageEmoji } from "./PageEmoji";

async function picker() {
  const user = userEvent.setup();
  const pick = vi.fn();
  render(<Theme><PageEmoji onPick={pick} /></Theme>);
  const results = await screen.findByRole("group", { name: "Emoji results" });
  const search = screen.getByRole("textbox", { name: "Search emoji" });
  function find(value: string) {
    fireEvent.change(search, { target: { value } });
  }
  async function choose(field: string, option: RegExp) {
    await user.click(screen.getByRole("combobox", { name: field }));
    await user.click(await screen.findByRole("option", { name: option }));
  }
  return { user, pick, results, search, find, choose };
}

it("pages the local catalog, roves focus and inserts with the keyboard", async () => {
  const { user, pick, results, search } = await picker();
  expect(search).toHaveFocus();
  expect(screen.getByRole("status")).toHaveTextContent("1–60 of 1,958");
  const buttons = within(results).getAllByRole("button");
  expect(buttons).toHaveLength(60);
  expect(buttons[0]).toHaveAccessibleName("grinning face");
  expect(buttons.filter(button => button.tabIndex === 0)).toEqual([buttons[0]]);
  await user.keyboard("{ArrowDown}{ArrowRight}");
  expect(buttons[1]).toHaveFocus();
  await user.keyboard("{End}{ArrowRight}");
  expect(screen.getByRole("status")).toHaveTextContent("61–120");
  expect(within(results).getAllByRole("button")[0]).toHaveFocus();
  await user.keyboard("{PageUp}{Home}{ArrowUp}");
  expect(search).toHaveFocus();
  await user.keyboard("rocket{Enter}");
  expect(pick).toHaveBeenCalledWith("🚀");
});

it("filters by category, label and keywords and handles empty results", async () => {
  const { choose, find, pick, user } = await picker();
  await choose("Emoji category", /^Flags$/);
  find("rocket");
  expect(screen.getByRole("status")).toHaveTextContent("No matching emoji");
  find("INDIA");
  await user.click(screen.getByRole("button", { name: "flag: India" }));
  expect(pick).toHaveBeenLastCalledWith("🇮🇳");
  await choose("Emoji category", /All categories/);
  find("woman coder");
  await user.click(screen.getByRole("button", { name: "woman technologist" }));
  expect(pick).toHaveBeenLastCalledWith("👩‍💻");
});

it("returns complete Unicode sequences for single and mixed tones, leaving other emoji intact", async () => {
  const { choose, find, user, pick } = await picker();
  find("handshake");
  await choose("Skin tone", / Light$/);
  await choose("Second skin tone", / Dark$/);
  await user.click(screen.getByRole("button", { name: "handshake: light skin tone, dark skin tone" }));
  expect(pick).toHaveBeenLastCalledWith("🫱🏻‍🫲🏿");
  find("woman technologist");
  await user.click(screen.getByRole("button", { name: "woman technologist: light skin tone" }));
  expect(pick).toHaveBeenLastCalledWith("👩🏻‍💻");
  find("red heart");
  await user.click(screen.getByRole("button", { name: "red heart" }));
  expect(pick).toHaveBeenLastCalledWith("❤️");
});
