// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { EvidenceDrawer, RevalidateRow } from "./BriefingPanel";
import type { ExplorationInsight, FindingDossier } from "@/lib/api";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const show = (data_version: string, onWithheld = vi.fn()) => {
  render(<RevalidateRow dossier={{ data_version, generated_at: "" } as FindingDossier}
    connectionId="sales" insightId="one" onWithheld={onWithheld} />);
};

it("keeps live confirmation distinct from expired evidence", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({
    status: "confirmed", reproduced: null, evidence: "expired", interpretation: "Only current data was checked.",
  })));
  show("dl:lake:7");
  expect(screen.getByText(/Replay unchecked/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Re-validate" }));
  expect(await screen.findByText("Snapshot expired")).toBeInTheDocument();
  expect(screen.getByText(/still holds against current data/)).toBeInTheDocument();
  expect(screen.queryByText("Pinned snapshot")).toBeNull();
});

it("shows partial coverage before a live read", () => {
  show("mixed:a");
  expect(screen.getByText("Mixed inputs")).toBeInTheDocument();
  expect(screen.getByText(/Only current data/)).toBeInTheDocument();
});

it("clears the visible receipt when access changes", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, {status:403})));
  const clear = vi.fn();
  show("fp:old", clear);
  expect(screen.getByText("Fingerprint only")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Re-validate" }));
  expect(await screen.findByText("Evidence withheld")).toBeInTheDocument();
  expect(clear).toHaveBeenCalledOnce();
});

it("keeps the old statement and SQL out of a denied drawer", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, {status:403})));
  const insight = { id: "restricted", sql: "select private_amount", finding: "Sensitive total" } as ExplorationInsight;
  render(<EvidenceDrawer domain="Sales" insight={insight} connectionId="sales" onClose={vi.fn()} />);
  expect(screen.queryByText("Sensitive total")).toBeNull();
  expect(await screen.findByRole("alert")).toHaveTextContent("Check your access");
  expect(screen.queryByText("select private_amount")).toBeNull();
  expect(screen.queryByText("Sensitive total")).toBeNull();
});
