import { describe, expect, it } from "vitest";

import type { SlackBotPermissions, SlackKnowledgeStatus } from "@/lib/api";

import { knowledgeSaid } from "./SlackKnowledgeRow";

const refused: SlackKnowledgeStatus = {
  bot_id: "sb_1", last_sync: "2026-12-08T10:00:00Z", pages_indexed: 0, channels: [], pages_skipped: [], skipped_count: 0,
  refused: "Slack refused conversations.list: missing_scope (needs the channels:read,groups:read permission)",
};
const perms = (state: SlackBotPermissions["state"], checked_at: string): SlackBotPermissions =>
  ({ state, checked_at, expected_scopes: [], granted_scopes: [], missing: [] } as unknown as SlackBotPermissions);

describe("the Slack channel-reading line", () => {
  it("dates a refusal", () => {
    expect(knowledgeSaid(refused)).toMatch(/^Slack refused conversations\.list: missing_scope .* · .+$/);
    expect(knowledgeSaid(refused)).not.toMatch(/read again/);
  });

  it("says a refusal is older than a later check that found every permission", () => {
    // the 2026-12-15 card: an undated refusal from before the reinstall, beside "has all 12 permissions · checked 12-10"
    expect(knowledgeSaid(refused, perms("ok", "2026-12-10T12:25:00Z"))).toMatch(/before the app was checked on .+ and found to have every permission it needs; read again$/);
  });

  it("does not call a refusal stale when the check is older, or found something missing", () => {
    expect(knowledgeSaid(refused, perms("ok", "2026-12-01T00:00:00Z"))).not.toMatch(/read again/);
    expect(knowledgeSaid(refused, perms("missing", "2026-12-10T12:25:00Z"))).not.toMatch(/read again/);
  });

  it("says what was read when nothing was refused", () => {
    const ok = { ...refused, refused: "", pages_indexed: 16, channels: [{ name: "ask_pramanyx", readers: 2, unmatched: 0 }] };
    expect(knowledgeSaid(ok)).toMatch(/^16 channel-days read from #ask_pramanyx · /);
  });
});
