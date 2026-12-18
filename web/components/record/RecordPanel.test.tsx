// @vitest-environment jsdom
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Connection } from "@/lib/api";
import type { Claim, ClaimCrossLink } from "@/lib/record";

import { clearRunFindings } from "@/lib/evidenceRun";
import { NAVIGATE_EVENT } from "@/lib/navigate";
import { ClaimLine } from "./kit";
import { RecordPanel } from "./RecordPanel";

const record = vi.hoisted(() => ({ getClaim: vi.fn(), getClaimVersions: vi.fn(), getClaimCrossLinks: vi.fn(), confirmClaim: vi.fn() }));
vi.mock("@/lib/record", async (original) => ({ ...(await original<typeof import("@/lib/record")>()), ...record }));

const CONNECTIONS = [{ id: "shop", name: "The shop" }, { id: "crm", name: "The CRM" }] as unknown as Connection[];

const claim = (extra: Partial<Claim> = {}): Claim => ({
  id: "c1", key: "claim:c1", version: 1, kind: "finding", about: { kind: "connection", key: "shop" },
  statement: { text: "Orders fell 4% in September", metric: "", value: null, unit: "", range_start: "", range_end: "", object_set: "" },
  tier: "measured", status: "Final", state: "", as_of: "2026-10-05", owner: "", author: "agent:explorer", author_kind: "agent",
  warrants: [], falsifier: "", superseded_by: "", extra: {}, relied_on_by: [], told: [], told_note: "", ...extra,
} as unknown as Claim);

const LINK: ClaimCrossLink = {
  domain: "default", relationship: "Order_RELATES_TO_Account", name: "order placed by account", near_type: "Order",
  far_type: "Account", far_connection: "crm", cardinality: "N:1", withheld: false, far_claims_total: 7,
  far_claims: [{ id: "far-1", text: "Enterprise accounts renew at 91%", kind: "finding", tier: "measured", status: "Final", as_of: "2026-10-01" }],
};

const show = (onInspectClaim = vi.fn(), onOpen: (id: string | null) => void = () => undefined) => {
  render(<RecordPanel connections={CONNECTIONS} selectedConn="shop" openId="c1" onOpen={onOpen}
    onOpenDecision={() => undefined} onInspectClaim={onInspectClaim} onOpenRun={() => undefined}
    onOpenReceipt={() => undefined} onOpenDefinitions={() => undefined} onOpenMap={() => undefined} />);
  return onInspectClaim;
};

beforeEach(() => {
  for (const f of Object.values(record)) f.mockReset();
  record.getClaimVersions.mockResolvedValue([]);
  record.getClaim.mockResolvedValue(claim());
});

describe("Evidence on a cited claim", () => {
  it("keeps the cited version in place and opens only its linked sources", () => {
    const inspect = vi.fn();
    const c = claim({ superseded_by: "later", extra: { investigation_id: "run1" }, warrants: [
      { kind: "run", ref: "receipt1", detail: "SELECT 1", reproducible: true, why_not: "" },
      { kind: "claim", ref: "prior", detail: "Earlier measurement", reproducible: null, why_not: "" },
    ] });
    render(<ClaimLine claim={c} onOpen={inspect} />);
    expect(screen.queryByText("SELECT 1")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Evidence" }));
    expect(screen.getByText("SELECT 1")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Open that claim" }));
    expect(inspect).toHaveBeenCalledWith("prior");
    const navigate = vi.fn();
    window.addEventListener(NAVIGATE_EVENT, navigate);
    try {
      fireEvent.click(screen.getByRole("button", { name: "Run evidence" }));
      expect(navigate.mock.calls[0][0].detail).toEqual({ tab: "evidence", params: { conn: "shop" } });
    } finally {
      window.removeEventListener(NAVIGATE_EVENT, navigate);
      clearRunFindings();
    }
  });

  it("opens the analysis by its run id and the receipt by its own reference", async () => {
    record.getClaimCrossLinks.mockResolvedValue([]);
    record.getClaim.mockResolvedValue(claim({ extra: { investigation_id: "run1" }, warrants: [
      { kind: "run", ref: "receipt1", detail: "SELECT 1", reproducible: true, why_not: "" },
    ] }));
    const openRun = vi.fn(), openReceipt = vi.fn();
    render(<RecordPanel connections={CONNECTIONS} selectedConn="shop" openId="c1" onOpen={vi.fn()}
      onOpenDecision={vi.fn()} onOpenRun={openRun} onOpenReceipt={openReceipt}
      onOpenDefinitions={vi.fn()} onOpenMap={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Open the run" }));
    fireEvent.click(screen.getByRole("button", { name: "Its receipt" }));
    expect(openRun).toHaveBeenCalledWith("run1");
    expect(openReceipt).toHaveBeenCalledWith("receipt1");
  });
});

describe("a claim's page cites links into other connections", () => {
  it("names the link, the far connection and its newest claims, which open beside the page", async () => {
    record.getClaimCrossLinks.mockResolvedValue([LINK]);
    const inspect = show();
    expect(await screen.findByText("Linked in other connections")).toBeInTheDocument();
    expect(screen.getByText("Order is linked to Account, in The CRM")).toBeInTheDocument();
    expect(screen.getByText("the newest 1 of 7 claims about Account there")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Enterprise accounts renew at 91%" }));
    expect(inspect).toHaveBeenCalledWith("far-1");
  });

  it("says a far connection the reader may not see is withheld, and names nothing of it", async () => {
    record.getClaimCrossLinks.mockResolvedValue([{ ...LINK, withheld: true, far_type: "", far_connection: "", far_claims: [], far_claims_total: 0 }]);
    show();
    expect(await screen.findByText("Order is linked to a type in a connection you may not see.")).toBeInTheDocument();
    expect(screen.queryByText(/Account/)).toBeNull();
  });

  it("has no such section for a claim tied to no link, and says so when the ontology could not be read", async () => {
    record.getClaimCrossLinks.mockResolvedValue([]);
    const first = render(<RecordPanel connections={CONNECTIONS} selectedConn="shop" openId="c1" onOpen={() => undefined}
      onOpenDecision={() => undefined} onOpenRun={() => undefined} onOpenReceipt={() => undefined}
      onOpenDefinitions={() => undefined} onOpenMap={() => undefined} />);
    expect(await screen.findByText("Who else was told")).toBeInTheDocument();
    expect(screen.queryByText("Linked in other connections")).toBeNull();
    first.unmount();
    expect(record.getClaimCrossLinks).toHaveBeenCalledWith("c1");            // asked of the ontology's own door
    record.getClaimCrossLinks.mockRejectedValue(new Error("The organisation's ontology could not be read (500)"));
    show();
    expect(await screen.findByText(/could not be read just now, so no link is listed/)).toBeInTheDocument();
  });
});

describe("a person confirms a measured claim (2026-11-17)", () => {
  it("offers Confirm on a measured finding and follows the confirmed version", async () => {
    record.getClaimCrossLinks.mockResolvedValue([]);
    record.confirmClaim.mockResolvedValue({ ...claim({ tier: "approved", version: 2 }), id: "c2", superseded: "c1" });
    const opened = vi.fn();
    show(vi.fn(), opened);
    fireEvent.click(await screen.findByRole("button", { name: "Confirm" }));
    expect(record.confirmClaim).toHaveBeenCalledWith("c1");
    await vi.waitFor(() => expect(opened).toHaveBeenCalledWith("c2"));
  });

  it("does not offer it on what a person already stands behind, or on what was never measured", async () => {
    record.getClaimCrossLinks.mockResolvedValue([]);
    for (const extra of [{ tier: "approved" }, { tier: "said" }, { kind: "hypothesis" }, { state: "withdrawn" }] as Partial<Claim>[]) {
      record.getClaim.mockResolvedValue(claim(extra));
      const view = render(<RecordPanel connections={CONNECTIONS} selectedConn="shop" openId="c1" onOpen={() => undefined}
        onOpenDecision={() => undefined} onOpenRun={() => undefined} onOpenReceipt={() => undefined}
        onOpenDefinitions={() => undefined} onOpenMap={() => undefined} />);
      expect((await screen.findAllByText("Orders fell 4% in September")).length).toBeGreaterThan(0);
      expect(screen.queryByRole("button", { name: "Confirm" })).toBeNull();
      view.unmount();
    }
  });
});
