// @vitest-environment jsdom
import { useState } from "react";
import { expect, it, vi } from "vitest";
import { change, fireEvent, screen, within } from "@/lib/testing";
import { render } from "@/lib/testingProfile";
import { readPages, type Page } from "@/lib/pages";
import { PagesHome } from "./PagesHome";

vi.mock("@/lib/pages", async original => ({
  ...await original<typeof import("@/lib/pages")>(), readPages: vi.fn(),
}));

const folder: Page = {
  id: "policies", kind: "folder", title: "Shipping operations", parent_id: "", domain: "",
  owner: "sam", synonyms: [], description: "", body: "", related: [], sources: [],
  state: "published", revision: 1, updated_at: "2026-12-23T01:00:00Z",
};

function Library() {
  const [conn, setConn] = useState("north");
  const [id, select] = useState<string | null>("policies");
  return <PagesHome connectionId={conn} connections={[{id:"north", name:"Northwind"}, {id:"shop", name:"theLook"}]}
    onConnectionChange={c => { select(null); setConn(c); }} openId={id} onSelect={select} />;
}

it("restores the addressed folder, protects a pending edit and clears the tree when switching connections", async () => {
  vi.mocked(readPages).mockImplementation(async conn => ({
    pages: conn === "north" ? [folder] : [], me: "sam", can_write: true,
  }));
  render(<Library />);
  await screen.findByRole("heading", {name: folder.title});
  const tree = screen.getByLabelText("Page tree");
  expect(within(tree).getByRole("button", {name: folder.title})).toHaveAttribute("aria-current", "page");
  fireEvent.click(screen.getByRole("button", {name:"Hide page tree"}));
  expect(screen.getByRole("button", {name:"Show page tree"})).toHaveAttribute("aria-expanded","false");
  expect(screen.getByRole("heading", {name:folder.title})).toBeVisible();
  fireEvent.click(screen.getByRole("button", {name:"Show page tree"}));
  fireEvent.click(screen.getByRole("button", {name:"Rename"}));
  const picker = screen.getByRole("combobox", {name:"Connection"});
  expect(picker).toBeDisabled();
  fireEvent.click(screen.getByRole("button", {name:"Cancel"}));
  expect(picker).toBeEnabled();
  change(picker, {target:{value:"shop"}});
  await screen.findByRole("heading", {name:"Your first page"});
  expect(readPages).toHaveBeenLastCalledWith("shop");
  expect(screen.queryByText(folder.title)).toBeNull();
});
