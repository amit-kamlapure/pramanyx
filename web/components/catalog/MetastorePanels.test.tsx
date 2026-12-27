// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Theme } from "@radix-ui/themes";
import { PermissionsPanel } from "./MetastorePanels";
import { catalogAccess, type CatalogAccess } from "@/lib/api";

vi.mock("@/lib/api", () => ({ catalogAccess: vi.fn() }));
afterEach(() => { cleanup(); vi.resetAllMocks(); });

const sample: CatalogAccess = {
  id: "c1", label: "Retail", external_name: "c1", engine: "duckdb", authority: "Pramanyx",
  source_identity: "Saved connection", actor: "analyst", roles: ["analyst"], holdings: ["group:retail holds view"],
  unavailable: [], workspace: "w", manage: true, rename: true, supported: [], unsupported: ["DDL"],
  paths: [{ id: "w", name: "Sales", current: true, member: false, granted: null, visible: null }],
};
const show = () => render(<Theme><PermissionsPanel catalogId="c1" /></Theme>);

it("distinguishes an unavailable grant check from no grants and withholds mutations", async () => {
  vi.mocked(catalogAccess).mockResolvedValue(sample);
  show();
  expect(await screen.findByText(/Access unknown/)).toBeInTheDocument();
  expect(screen.queryByText("No workspace access")).toBeNull();
  expect(screen.queryByRole("button", {name: /grant access/i})).toBeNull();
});

it("clears old permission controls when refresh fails", async () => {
  vi.mocked(catalogAccess).mockResolvedValueOnce({ ...sample, paths: [{ ...sample.paths[0], member: true, granted: true, visible: true }] })
    .mockRejectedValueOnce(new Error("unreadable"));
  show();
  expect(await screen.findByText(/Revoking the grant keeps membership/)).toBeInTheDocument();
  expect(screen.getByRole("button", {name: /Revoke grant/})).toBeEnabled();
  fireEvent.click(screen.getByText("Refresh access"));
  expect(await screen.findByRole("alert")).toHaveTextContent("could not be verified");
  expect(screen.queryByRole("button", {name: /Revoke grant/})).toBeNull();
});

it("shows group evidence and hides changes for readers", async () => {
  vi.mocked(catalogAccess).mockResolvedValue({ ...sample, rename: false, manage: false,
    paths: [{ ...sample.paths[0], granted: true, visible: true }] });
  show();
  expect(await screen.findByText(/group:retail/)).toBeInTheDocument();
  expect(screen.getByText("Visible through an explicit grant")).toBeInTheDocument();
  expect(screen.queryByText("Rename")).toBeNull();
  expect(screen.queryByText("Revoke")).toBeNull();
});
