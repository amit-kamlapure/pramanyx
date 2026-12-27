// @vitest-environment jsdom
/**
 * Integrations, redone to CLARITY (2026-10-13), on the live install's shape: Google's app set up with none of its five
 * products connected, Slack reached through its app with one bot listening, Microsoft not set up. The screen opens on
 * the figures, puts the half-set-up provider under To set right with a Connect on the row, and keeps the technical facts —
 * the client id among them — behind Details.
 */
import { Theme } from "@radix-ui/themes";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";

vi.mock("@/lib/useMe", () => ({ useMe: () => ({ org_id: "default", permissions: ["resource.write", "admin.manage_org"] }) }));

const api = vi.hoisted(() => ({
  getIntegrationsCatalog: vi.fn(),
  getSlackBotList: vi.fn(),
  getSlackKnowledgeStatus: vi.fn(),
  checkSlackBotPermissions: vi.fn(),
  getSlackBotManifest: vi.fn(),
  listUserAgents: vi.fn(),
  getConnections: vi.fn(),
  getManagedSupervisor: vi.fn(),
  getSupervisorKeyStatus: vi.fn(),
  listMcpServers: vi.fn(),
}));

vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  ...api,
}));

import { IntegrationsPanel } from "@/components/IntegrationsPanel";

const product = (id: string, name: string) => ({ id, name, blurb: `${name} things.`, scopes: `scope.${id}`, connected: false, tools: [] });
const GOOGLE = {
  id: "google", name: "Google", category: "Productivity", blurb: "The one Google app.", configured: true,
  client_id: "client-id-under-details", secret_preview: "abcd••••••", redirect_uri: "", console_url: "https://console.example",
  oauth_ready: true, alt_door: "", https_only: false, connection: null,
  products: [product("gmail", "Gmail"), product("sheets", "Google Sheets")],
};
const SLACK = {
  id: "slack", name: "Slack", category: "Communication", blurb: "Post and read as a Slack app.", configured: true,
  client_id: "x", secret_preview: "x••••••", redirect_uri: "", console_url: "", oauth_ready: false, alt_door: "slack_app",
  https_only: true, connection: null,
};
const MICROSOFT = {
  id: "microsoft", name: "Microsoft", category: "Productivity", blurb: "Outlook mail, OneDrive and Teams.", configured: false,
  client_id: "", secret_preview: "", redirect_uri: "", console_url: "", oauth_ready: true, alt_door: "", https_only: false,
  connection: null,
};
const BOT = {
  id: "sb_1", name: "Pramanyx", enabled: true, disabled_reason: "", liveness_hint: "", team_id: "T", bot_user_id: "U1",
  agent_id: "ua_1", connection_id: "c1", agent_view: false, channel_id: "", rehearse: false,
  listening: { supervisor_id: "s", since: "2026-10-12T22:49:18Z", last_seen_at: new Date().toISOString() },
};

it("opens on the figures, asks about the half-set-up provider, and keeps the client id behind Details", async () => {
  api.getIntegrationsCatalog.mockResolvedValue({ providers: [GOOGLE, SLACK, MICROSOFT], redirect_uri: "http://localhost:8000/oauth/callback" });
  api.getSlackBotList.mockResolvedValue({ bots: [BOT], elsewhere: { bots: 0, listening: 0 } });
  api.listUserAgents.mockResolvedValue([{ id: "ua_1", name: "The Look Analyst", connection_id: "c1" }]);
  api.getConnections.mockResolvedValue([{ id: "c1", name: "theLook" }]);
  api.getManagedSupervisor.mockResolvedValue({
    managed: true, state: "running", pid: 1, started_at: "2026-10-12T22:49:16Z", restarts: 0, last_exit_code: null,
    last_error: "", command: [], cwd: "", preconditions: [], waiting_on: "", log_path: "",
    heartbeat: { supervisor_id: "s", since: "2026-10-12T22:49:18Z", last_seen_at: new Date().toISOString(), running: 1, failed: 0, fresh: true },
  });
  api.getSupervisorKeyStatus.mockResolvedValue({ issued: true, issued_at: "", previous_valid_until: "", grace_s: 600 });
  api.listMcpServers.mockResolvedValue({ servers: [] });

  render(<Theme><IntegrationsPanel /></Theme>);

  await screen.findByTestId("integration-figures");
  expect(screen.getByTestId("fig-connected-value").textContent).toBe("1 of 3");
  expect(screen.getByTestId("fig-connected").textContent).toContain("Slack, by its app");
  expect(screen.getByTestId("fig-bots-value").textContent).toBe("1");
  expect(await screen.findByTestId("fig-supervisor-value")).toHaveTextContent("Running");

  // Google's app is set up and nothing of it is connected: that needs a person, with the way to act on the row.
  const needs = screen.getByTestId("integrations-to-set-right");
  // in the page's own words — the one "Needs you" list is the only place that says a person is needed (audit R9)
  expect(needs).not.toHaveAttribute("open");
  expect(needs.querySelector("summary")).toHaveTextContent("Google is set up, but nothing is connected");
  fireEvent.click(within(needs).getByText("Setup issues"));
  expect(needs).toHaveAttribute("open");
  expect(screen.queryByText(/Needs you/)).toBeNull();
  const half = within(needs).getByTestId("needs-half-set-up");
  expect(half.textContent).toContain("Google is set up, but nothing is connected");
  expect(within(half).getByRole("button", { name: /connect/i })).toBeTruthy();
  // Slack is connected through its app and its bot listens — nothing about it needs anyone.
  expect(within(needs).queryByTestId("needs-bot")).toBeNull();

  // The bot's row names its agent and connection, never their ids.
  fireEvent.mouseDown(screen.getByRole("tab", { name: "Slack bots" }));
  const bot = screen.getByTestId("slack-bot-row");
  expect(bot.textContent).toContain("answers as The Look Analyst · asks on theLook");

  // Read first: no form open, and the client id only behind Details.
  expect(screen.queryByTestId("integration-setup-google")).toBeNull();
  expect(screen.queryByText("client-id-under-details")).toBeNull();
  fireEvent.mouseDown(screen.getByRole("tab", { name: "Providers" }));
  fireEvent.click(within(screen.getByTestId("integration-card-google")).getByRole("button", { name: /details/i }));
  const details = screen.getByTestId("integration-details-google");
  expect(details.textContent).toContain("client-id-under-details");
  // The secret is said to exist, never shown — not even its masked preview.
  expect(details.textContent).toContain("stored, encrypted — never shown");
  expect(details.textContent).not.toContain("abcd");
});

it("a stored client id the provider will refuse is said, and Connect is held until the app is fixed", async () => {
  // Found 2026-10-27: a placeholder left in the store was offered as configured, and Google answered invalid_client.
  const problem = "“demo-client-id.apps.googleusercontent.com” is not a Google client id — one looks like 1-a.apps.googleusercontent.com";
  api.getIntegrationsCatalog.mockResolvedValue({ providers: [{ ...GOOGLE, client_id_problem: problem, oauth_ready: false }],
    redirect_uri: "http://localhost:8000/oauth/callback" });
  api.getSlackBotList.mockResolvedValue({ bots: [], elsewhere: { bots: 0, listening: 0 } });
  api.listUserAgents.mockResolvedValue([]);
  api.getConnections.mockResolvedValue([]);
  api.getManagedSupervisor.mockResolvedValue({ managed: false, state: "stopped", pid: null, started_at: "",
    restarts: 0, last_exit_code: null, last_error: "", command: [], cwd: "", preconditions: [], waiting_on: "", log_path: "",
    heartbeat: null });
  api.getSupervisorKeyStatus.mockResolvedValue({ issued: false, issued_at: "", previous_valid_until: "", grace_s: 600 });
  api.listMcpServers.mockResolvedValue({ servers: [] });
  render(<Theme><IntegrationsPanel /></Theme>);
  const row = await screen.findByTestId("needs-client-problem");
  expect(row.textContent).toContain("Google's stored client id is wrong");
  expect(within(row).getByRole("button", { name: "Edit app" })).toBeTruthy();
  expect(screen.queryByTestId("needs-half-set-up")).toBeNull();
  const card = screen.getByTestId("integration-card-google");
  expect(within(card).getByTestId("integration-client-problem-google").textContent).toContain("Connect is held until then");
  for (const b of within(card).getAllByRole("button", { name: /^Connect / })) expect(b).toBeDisabled();
});

it("a card the provider did not grant on the last connect is named, so a sign-in alone never reads as connected", async () => {
  api.getIntegrationsCatalog.mockResolvedValue({ providers: [{ ...GOOGLE, withheld_products: ["Google Drive comments"] }],
    redirect_uri: "http://localhost:8000/oauth/callback" });
  api.getSlackBotList.mockResolvedValue({ bots: [], elsewhere: { bots: 0, listening: 0 } });
  api.listUserAgents.mockResolvedValue([]);
  api.getConnections.mockResolvedValue([]);
  api.getManagedSupervisor.mockResolvedValue({ managed: false, state: "stopped", pid: null, started_at: "",
    restarts: 0, last_exit_code: null, last_error: "", command: [], cwd: "", preconditions: [], waiting_on: "", log_path: "",
    heartbeat: null });
  api.getSupervisorKeyStatus.mockResolvedValue({ issued: false, issued_at: "", previous_valid_until: "", grace_s: 600 });
  api.listMcpServers.mockResolvedValue({ servers: [] });
  render(<Theme><IntegrationsPanel /></Theme>);
  const line = await screen.findByTestId("integration-withheld-google");
  expect(line.textContent).toContain("Google did not grant Google Drive comments on the last connect");
});

const WAITING = "Not started: no `npx` on PATH — install Node.js 20+. Press Restart once that is done.";
const waitingSupervisor = () => ({ managed: true, state: "waiting", pid: null, started_at: "", restarts: 0,
  last_exit_code: null, last_error: "", command: [], cwd: "", preconditions: ["no `npx` on PATH — install Node.js 20+"],
  waiting_on: WAITING, log_path: "", heartbeat: null });

it("a supervisor waiting on its setup says what is missing, and is no outage while no bot needs it", async () => {
  api.getIntegrationsCatalog.mockResolvedValue({ providers: [GOOGLE, SLACK], redirect_uri: "" });
  api.getSlackBotList.mockResolvedValue({ bots: [], elsewhere: { bots: 0, listening: 0 } });
  api.listUserAgents.mockResolvedValue([]);
  api.getConnections.mockResolvedValue([]);
  api.getManagedSupervisor.mockResolvedValue(waitingSupervisor());
  api.getSupervisorKeyStatus.mockResolvedValue({ issued: false, issued_at: "", previous_valid_until: "", grace_s: 600 });
  api.listMcpServers.mockResolvedValue({ servers: [] });
  render(<Theme><IntegrationsPanel /></Theme>);
  expect(await screen.findByTestId("fig-supervisor-value")).toHaveTextContent("Waiting on setup");
  fireEvent.mouseDown(screen.getByRole("tab", { name: "Slack bots" }));
  expect(screen.getByTestId("slack-supervisor").textContent).toContain(WAITING);
  expect(screen.queryByTestId("needs-supervisor")).toBeNull();
});

it("with a bot to answer, a supervisor waiting on its setup is said once under To set right, with Restart", async () => {
  api.getIntegrationsCatalog.mockResolvedValue({ providers: [SLACK], redirect_uri: "" });
  api.getSlackBotList.mockResolvedValue({ bots: [{ ...BOT, listening: null }], elsewhere: { bots: 0, listening: 0 } });
  api.listUserAgents.mockResolvedValue([{ id: "ua_1", name: "The Look Analyst", connection_id: "c1" }]);
  api.getConnections.mockResolvedValue([{ id: "c1", name: "theLook" }]);
  api.getManagedSupervisor.mockResolvedValue(waitingSupervisor());
  api.getSupervisorKeyStatus.mockResolvedValue({ issued: true, issued_at: "", previous_valid_until: "", grace_s: 600 });
  api.listMcpServers.mockResolvedValue({ servers: [] });
  render(<Theme><IntegrationsPanel /></Theme>);
  const row = await screen.findByTestId("needs-supervisor");
  expect(row.textContent).toContain("The Slack supervisor is waiting on its setup — no bot is answering");
  expect(row.textContent).toContain(WAITING);
  expect(within(row).getByRole("button", { name: "Restart" })).toBeTruthy();
  // said once: the bot it leaves unanswered does not say it again
  expect(within(screen.getByTestId("integrations-to-set-right")).queryByTestId("needs-bot")).toBeNull();
});


// ── 2026-12-08 · what the Slack app is missing, and a bot a workspace hides ──────────────────────────────────────

const PERMS = (missing: string[]) => ({
  state: missing.length ? "missing" : "ok", checked_at: "2026-12-08T10:00:00Z",
  expected_scopes: Array.from({ length: 12 }, (_, i) => `scope:${i}`), granted_scopes: [],
  missing: missing.map(scope => ({ scope, why: scope === "users:read" ? "it cannot name who asked" : "it cannot read its channels as knowledge" })),
  events: ["app_mention", "message.im", "message.channels", "reaction_added"],
  events_note: "Slack does not let an app's subscribed events be read with its bot token, so they are not checked here.",
});

function slackOnly(bot: object, elsewhere = { bots: 0, listening: 0 }) {
  api.getIntegrationsCatalog.mockResolvedValue({ providers: [SLACK], redirect_uri: "" });
  api.getSlackBotList.mockResolvedValue({ bots: [bot], elsewhere });
  api.getSlackKnowledgeStatus.mockResolvedValue(null);
  api.listUserAgents.mockResolvedValue([{ id: "ua_1", name: "The Look Analyst", connection_id: "c1" }]);
  api.getConnections.mockResolvedValue([{ id: "c1", name: "theLook" }]);
  api.getManagedSupervisor.mockResolvedValue(null);
  api.getSupervisorKeyStatus.mockResolvedValue({ issued: true, issued_at: "", previous_valid_until: "", grace_s: 600 });
  api.listMcpServers.mockResolvedValue({ servers: [] });
}

it("a Slack app short of its manifest says how many permissions, which, what each costs — with the manifest to copy", async () => {
  slackOnly({ ...BOT, permissions: PERMS(["users:read", "channels:read"]) });
  api.getSlackBotManifest.mockResolvedValue({ manifest: { display_information: { name: "Pramanyx" } }, agent_view: false,
    instructions: ["Open api.slack.com/apps and choose this bot's app.", "Open **App Manifest** and paste."] });
  api.checkSlackBotPermissions.mockResolvedValue({ ...BOT, permissions: PERMS([]) });
  render(<Theme><IntegrationsPanel /></Theme>);
  await screen.findByTestId("integration-figures");
  fireEvent.mouseDown(screen.getByRole("tab", { name: "Slack bots" }));
  const row = await screen.findByTestId("slack-permissions");
  expect(within(row).getByTestId("slack-permissions-said").textContent).toBe(
    "This Slack app is missing 2 permissions (users:read, channels:read) — it cannot name who asked; it cannot read its "
    + "channels as knowledge. Update it from the manifest, then reinstall it in Slack.");

  // the manifest is the bot's OWN (asked by its id), shown to copy, with the events said to be unchecked
  fireEvent.click(within(row).getByRole("button", { name: "Show manifest" }));
  const shown = await within(row).findByTestId("slack-permissions-json");
  expect(api.getSlackBotManifest).toHaveBeenCalledWith({ botId: "sb_1" });
  expect(shown.textContent).toContain('"name": "Pramanyx"');
  const panel = within(row).getByTestId("slack-permissions-manifest");
  expect(panel.textContent).toContain("Events the manifest sets (4): app_mention, message.im, message.channels, reaction_added");
  expect(panel.textContent).toContain("they are not checked here");
  expect(within(panel).getByRole("button", { name: /Copy JSON/ })).toBeTruthy();

  // Check again asks Slack and the list is read again
  const reads = api.getSlackBotList.mock.calls.length;
  fireEvent.click(within(row).getByRole("button", { name: "Check again" }));
  await vi.waitFor(() => expect(api.checkSlackBotPermissions).toHaveBeenCalledWith("sb_1"));
  await vi.waitFor(() => expect(api.getSlackBotList.mock.calls.length).toBeGreaterThan(reads));
});

it("a bot never checked says so and offers the check — it is never shown as fine", async () => {
  slackOnly({ ...BOT, permissions: { ...PERMS([]), state: "unchecked", checked_at: "" } });
  render(<Theme><IntegrationsPanel /></Theme>);
  await screen.findByTestId("integration-figures");
  fireEvent.mouseDown(screen.getByRole("tab", { name: "Slack bots" }));
  const row = await screen.findByTestId("slack-permissions");
  expect(row.textContent).toContain("have not been checked against the manifest yet");
  expect(within(row).getByRole("button", { name: "Check now" })).toBeTruthy();
});

it("a workspace that hides a bot says so — on the figure and under the list", async () => {
  slackOnly({ ...BOT, permissions: PERMS([]) }, { bots: 1, listening: 1 });
  render(<Theme><IntegrationsPanel /></Theme>);
  await screen.findByTestId("integration-figures");
  expect(screen.getByTestId("fig-bots").textContent).toContain("1 listening · 1 more in another workspace");
  fireEvent.mouseDown(screen.getByRole("tab", { name: "Slack bots" }));
  expect((await screen.findByTestId("slack-bots-elsewhere")).textContent).toBe(
    "1 more bot belongs to another workspace and is not listed here (1 listening). The supervisor below serves every "
    + "workspace's bots; switch workspace to see it.");
});
