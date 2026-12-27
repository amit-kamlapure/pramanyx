import { expect, it, vi } from "vitest";
import { metadata as platform } from "@/app/layout";
import { metadata as coworker } from "@/app/coworker/layout";
import { metadata as chat } from "@/app/coworker-chat/layout";

vi.mock("next/font/google", () => ({
  Inter: () => ({}),
  JetBrains_Mono: () => ({}),
  Source_Sans_3: () => ({}),
}));

it("uses fixed product titles for Platform and both Coworker routes", () => {
  expect(platform.title).toBe("Pramanyx");
  expect(coworker.title).toEqual({ absolute: "Coworker" });
  expect(chat.title).toEqual({ absolute: "Coworker" });
});
