// @vitest-environment jsdom
/**
 * Settings ▸ Organization, redone to CLARITY (2026-10-12). Pinned: the figures row says what is in force — the
 * industries read, this quarter's priorities, the owners the platform can reach, the Explorer's budget — and "Needs
 * you" holds an owner nobody can reach, folded into one row with the button that takes a person to its Link box. A
 * link made in the owners' panel is announced, and the count follows it. An owners read that fails is said, never
 * taken for "nobody is unresolved". The one Save still writes the settings the form holds.
 */
import { act, change, fireEvent, optionsOf, render, screen, valueOf, waitFor, within } from "@/lib/testing";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { IndustryChoice, OrgSettings, OwnerEntry } from "@/lib/api";

const api = vi.hoisted(() => ({
  getOrgSettings: vi.fn(), getWorkspace: vi.fn(), getCapabilities: vi.fn(), getEffectiveSettings: vi.fn(),
  updateOrgSettings: vi.fn(), patchOrgSettings: vi.fn(), updateWorkspace: vi.fn(), listOwners: vi.fn(), linkOwner: vi.fn(), unlinkOwner: vi.fn(),
  getIndustryChoice: vi.fn(), updateIndustryChoice: vi.fn(), getAgentPolicy: vi.fn(), updateAgentPolicy: vi.fn(),
  clearAgentPolicy: vi.fn(), getMyAccess: vi.fn(), getOrgLLM: vi.fn(), getOrgAllows: vi.fn(),
}));
vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  ...api,
}));

import { ConfirmHost } from "./ui/confirm";
import { OrgSettingsPanel } from "./OrgSettingsPanel";
import { OWNERS_CHANGED } from "./OwnersPanel";

const SETTINGS: OrgSettings = {
  company_name: "", website: "", hq_location: "", industry: "", currency_code: "USD", timezone: "", date_format: "",
  fiscal_year_start_month: 1, chart_palette: "", chat_first_home: false, exploration_monthly_tokens: 0,
  priorities: [
    { metric: "return rate", target: "< 8%", direction: "down", by: "Q4", note: "" },
    { metric: "AOV", target: "$90", direction: "up", by: "Q4", note: "" },
  ],
};
const CHOICE: IndustryChoice = {
  industries: ["retail"], source: "settings", updated_at: "", ignored: [], problem: "", profiles_refreshed: 0,
  shipped: [
    { id: "airline", name: "Airline", title: "", description: "" },
    { id: "retail", name: "Retail and e-commerce", title: "", description: "" },
    { id: "saas", name: "SaaS", title: "", description: "" },
  ],
};
const unresolved: OwnerEntry = { owner_text: "Revenue team", owner_key: "revenue team",
  uses: [{ kind: "metric", id: "revenue", connection_id: "" }, { kind: "metric", id: "aov", connection_id: "" }],
  principal: null, resolved: false, how: "unresolved", linked_by: "", linked_at: "" };
const reachable: OwnerEntry = { owner_text: "group:finance", owner_key: "group:finance",
  uses: [{ kind: "metric", id: "margin", connection_id: "" }], principal: "group:finance", resolved: true,
  how: "principal", linked_by: "", linked_at: "" };

beforeEach(() => {
  for (const fn of Object.values(api)) fn.mockReset();
  api.getOrgSettings.mockResolvedValue(SETTINGS);
  api.getCapabilities.mockResolvedValue({ multi_tenant: false });
  api.getEffectiveSettings.mockResolvedValue(SETTINGS);
  api.updateOrgSettings.mockImplementation(async (s: OrgSettings) => s);
  api.patchOrgSettings.mockImplementation(async (changes: Partial<OrgSettings>) =>
    ({ settings: { ...SETTINGS, ...changes }, saved: Object.keys(changes), refused: [] }));
  api.listOwners.mockResolvedValue({ owners: [unresolved, reachable], links: [] });
  api.getIndustryChoice.mockResolvedValue(CHOICE);
  api.getAgentPolicy.mockResolvedValue({
    effective: { level: "run", connections: null, tools: null, set_by: "", updated_at: "", source: "default", narrowed_by: [] },
    saved: null, environment: { level: null, connections: null, tools: null }, levels: ["read", "run", "act"],
  });
  api.getMyAccess.mockResolvedValue(null);
  const off = { allowed: false, set: false };
  api.getOrgAllows.mockResolvedValue({ share_aggregates: off, outside_row_model: off, reason_to_read_runs: off,
                                       scheduled_model_work: off, read_query_history: off });
  // The playbook's count is read with a bare fetch; this test is about the figures, so it answers nothing.
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: false, json: async () => [] })));
});

const value = (id: string) => screen.getByTestId(`${id}-value`);

describe("Settings ▸ Organization", () => {
  it("opens on four figures: the industries read, the priorities, the owners reachable, the budget", async () => {
    render(<OrgSettingsPanel />);
    await waitFor(() => expect(value("fig-industries")).toHaveTextContent("1 of 3"));
    expect(screen.getByTestId("fig-industries")).toHaveTextContent("Retail and e-commerce");
    expect(value("fig-priorities")).toHaveTextContent("2");
    expect(screen.getByTestId("fig-priorities")).toHaveTextContent("return rate · AOV");
    await waitFor(() => expect(value("fig-owners")).toHaveTextContent("1 of 2"));
    expect(value("fig-budget")).toHaveTextContent("Uncapped");
  });

  it("preserves unsaved organization edits when a scope change is cancelled", async () => {
    render(<><OrgSettingsPanel workspaceId="w1" workspaceName="Default" /><ConfirmHost /></>);
    const input = await screen.findByLabelText("Company name");
    fireEvent.change(input, { target: { value: "Draft company" } });
    fireEvent.click(screen.getByRole("button", { name: "Workspace · Default" }));
    expect(await screen.findByText("Discard unsaved changes?")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(input).toHaveValue("Draft company");
    expect(api.getWorkspace).not.toHaveBeenCalled();
    expect(api.patchOrgSettings).not.toHaveBeenCalled();
  });

  it("distinguishes app scope from the Default workspace and avoids empty counts", async () => {
    api.getOrgSettings.mockResolvedValue({ ...SETTINGS, priorities: [] });
    api.listOwners.mockResolvedValue({ owners: [], links: [] });
    render(<OrgSettingsPanel workspaceId="w1" workspaceName="Default" />);
    expect(await screen.findByRole("button", { name: "All workspaces" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Workspace · Default" })).toHaveAttribute("aria-pressed", "false");
    await waitFor(() => expect(value("fig-owners")).toHaveTextContent("None"));
    expect(value("fig-priorities")).toHaveTextContent("None");
    expect(screen.getByTestId("org-figures")).not.toHaveTextContent("0 of 0");
  });

  // Audit R9: the one Needs you list carries an unresolved owner; this page keeps no "Needs you" box of its own — the
  // owner is under a plain heading in the page's words, drawn only when one is unresolved.
  it("puts an owner nobody can reach under Owners to link, with the button that goes to its Link box", async () => {
    render(<OrgSettingsPanel />);
    const row = await screen.findByTestId("needs-owners");
    expect(screen.getByTestId("org-needs")).toHaveAccessibleName("Owners to link");
    expect(screen.getByTestId("org-needs")).toHaveTextContent("Owners to link");
    expect(document.querySelector('section[aria-label="Needs you"]')).toBeNull();
    expect(row).toHaveTextContent("1 owner is unresolved");
    expect(row).toHaveTextContent("Revenue team · 2 metrics");
    expect(within(row).getByRole("button", { name: "Link" })).toBeInTheDocument();
  });

  it("draws no section when every owner is reachable, and follows a link made in the owners' panel", async () => {
    render(<OrgSettingsPanel />);
    await screen.findByTestId("needs-owners");
    api.listOwners.mockResolvedValue({ owners: [{ ...unresolved, resolved: true, how: "linked", principal: "user:ana@corp" }, reachable], links: [] });
    await act(async () => { window.dispatchEvent(new Event(OWNERS_CHANGED)); });
    await waitFor(() => expect(screen.queryByTestId("needs-owners")).toBeNull());
    expect(screen.queryByTestId("org-needs")).toBeNull();
    expect(value("fig-owners")).toHaveTextContent("2 of 2");
  });

  it("says the owners could not be read, rather than that nobody is unresolved", async () => {
    api.listOwners.mockRejectedValue(new Error("listOwners failed: 500"));
    render(<OrgSettingsPanel />);
    await waitFor(() => expect(screen.getByTestId("fig-owners")).toHaveTextContent("Could not load owners"));
    expect(screen.queryByTestId("org-needs")).toBeNull();   // said on the figure, never as "nothing is unresolved"
  });

  // Audit R11 — Save sends only what the person changed, with what the page showed for it, so a field another admin
  // changed meanwhile is refused and said, never reverted from a page that never refreshed.
  it("marks an edit unsaved, and Save sends only that change with what the page showed for it", async () => {
    render(<OrgSettingsPanel />);
    const name = await screen.findByLabelText("Company name");
    fireEvent.change(name, { target: { value: "theLook" } });
    expect(screen.getByTestId("org-save")).toHaveTextContent("unsaved changes");
    fireEvent.click(within(screen.getByTestId("org-save")).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.patchOrgSettings).toHaveBeenCalledWith({ company_name: "theLook" }, { company_name: "" }));
    expect(api.updateOrgSettings).not.toHaveBeenCalled();
  });

  it("says a field someone else changed since the page loaded was not saved, and what it reads now", async () => {
    api.patchOrgSettings.mockResolvedValue({ settings: SETTINGS, saved: ["company_name"],
      refused: [{ key: "currency_code", now: "GBP", yours: "EUR" }] });
    render(<OrgSettingsPanel />);
    fireEvent.change(await screen.findByLabelText("Company name"), { target: { value: "theLook" } });
    change(screen.getByLabelText("Reporting currency"), { target: { value: "EUR" } });
    fireEvent.click(within(screen.getByTestId("org-save")).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.getByTestId("org-save-refused")).toHaveTextContent(
      "Not saved: Reporting currency was changed by someone else since this page was loaded — it now reads GBP. "
      + "Your other change was saved."));
  });

  // ROADMAP §3.65 — the choices an organisation makes (§3.68 added the fifth), off unless chosen; one the server's environment turns on
  // while nobody has chosen says so, rather than looking off.
  it("keeps the instructions every answer is told, and the one Save writes them (punch list 94)", async () => {
    render(<OrgSettingsPanel />);
    const box = await screen.findByRole("textbox", { name: "Instructions for every answer" });
    fireEvent.change(box, { target: { value: "Fiscal year starts in February." } });
    fireEvent.click(within(screen.getByTestId("org-save")).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.patchOrgSettings).toHaveBeenCalledWith(
      { instructions: "Fiscal year starts in February." }, { instructions: null }));
  });

  // Audit R11 — each choice says what is in force and why, and can return to the install's default (stored as unset).
  it("says what is in force for each choice and why, and saves a choice or a return to the install's default", async () => {
    const off = { allowed: false, set: false, source: "default" as const };
    api.getOrgSettings.mockResolvedValue({ ...SETTINGS, reason_to_read_runs: false });
    api.getOrgAllows.mockResolvedValue({ share_aggregates: off, scheduled_model_work: off, read_query_history: off,
      reason_to_read_runs: { allowed: false, set: true, source: "chosen", chosen_by: "amit", chosen_at: "2026-12-08T10:00:00+00:00" },
      outside_row_model: { allowed: true, set: false, source: "environment", variable: "PRAMANYX_SEMOPS_JEV_CHEAP_TIER" } });
    render(<OrgSettingsPanel />);
    const card = await screen.findByTestId("org-allows");
    await waitFor(() => expect(screen.getByTestId("org-allows-outside_row_model")).toHaveAttribute("data-on", "true"));
    expect(screen.getByTestId("org-allows-outside_row_model-state")).toHaveTextContent(
      "Enabled by PRAMANYX_SEMOPS_JEV_CHEAP_TIER. Choose Off to override.");
    expect(screen.getByTestId("org-allows-share_aggregates")).toHaveTextContent("Default (off)");
    expect(screen.queryByTestId("org-allows-share_aggregates-state")).toBeNull();
    expect(screen.getByTestId("org-allows-outside_row_model")).toHaveTextContent("Default (on)");
    expect(screen.getByTestId("org-allows-reason_to_read_runs-state")).toHaveTextContent("Set by amit on Tue 8 Dec.");
    expect(within(card).getByLabelText("Export summary statistics")).toBeInTheDocument();
    change(within(card).getByLabelText("Export summary statistics"), { target: { value: "on" } });
    change(within(card).getByLabelText("Require a reason for run access"), { target: { value: "" } });
    expect(screen.getByTestId("org-allows-reason_to_read_runs-state")).toHaveTextContent("Restores the installation default on save.");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.patchOrgSettings).toHaveBeenCalledWith(
      { share_aggregates: true, reason_to_read_runs: null }, { share_aggregates: null, reason_to_read_runs: false }));
  });

  // 2026-11-17 — the map under a map answer: none unless chosen, an own tile server by its style URL.
  it("draws no base map unless one is chosen, and saves an own tile server with its style URL", async () => {
    render(<OrgSettingsPanel />);
    const choice = await screen.findByLabelText("Map background");
    expect(valueOf(choice)).toBe("");
    expect(optionsOf(choice).map((o) => o.text)).toEqual(
      ["None (blank background)", "OpenFreeMap", "Your own tile server"]);
    expect(screen.queryByLabelText("Your tile server's style URL")).toBeNull();
    change(choice, { target: { value: "own" } });
    fireEvent.change(await screen.findByLabelText("Your tile server's style URL"),
                     { target: { value: "https://tiles.example.org/styles/basic" } });
    fireEvent.click(within(screen.getByTestId("org-save")).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.patchOrgSettings).toHaveBeenCalledWith(
      { base_map: "own", base_map_url: "https://tiles.example.org/styles/basic" }, { base_map: null, base_map_url: null }));
  });
});
