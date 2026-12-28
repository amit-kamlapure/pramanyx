// @vitest-environment jsdom
import { fireEvent, render, screen } from "@/lib/testing";
import { expect, it, vi } from "vitest";
import { PacksManager } from "./PacksManager";

vi.mock("@/lib/api", async original => ({
  ...await original<typeof import("@/lib/api")>(),
  getPacks: async () => ({
    enabled: true,
    packs: Array.from({ length: 8 }, (_, index) => ({
      id: String(index), name: `Pack ${index + 1}`, status: "active", ok: true, layer: "industry",
      scope: index === 7 ? ["engine:spanner"] : [],
    })),
  }),
}));
vi.mock("./PackInstalls", () => ({ PackInstalls: () => null }));

it("searches beyond the first six packs and keeps an open pack through filtering", async () => {
  render(<PacksManager />);
  const filter = await screen.findByRole("searchbox", { name: "Search packs" });
  const last = () => screen.queryByRole("button", { name: /^Pack 8 / });
  expect(last()).toBeNull();
  fireEvent.change(filter, { target: { value: "Spanner" } });
  expect(screen.getByRole("status")).toHaveTextContent("1 pack");
  fireEvent.click(screen.getByRole("button", { name: /^Pack 8 / }));
  fireEvent.change(filter, { target: { value: "unmatched" } });
  expect(screen.getByText(/No matching packs/)).toBeVisible();
  fireEvent.keyDown(filter, { key: "Escape" });
  expect(last()).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Show all 8 packs" }));
  expect(last()).toHaveAttribute("aria-expanded", "true");
  fireEvent.click(screen.getByRole("button", { name: "Show fewer" }));
  expect(last()).toBeNull();
});
