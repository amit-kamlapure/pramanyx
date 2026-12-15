"use client";

/**
 * Under a Slack bot: what was said in the channels it is in, read as knowledge (`connectors/knowledge/slack.py`) —
 * one document a day per channel, readable by that channel's members only. Reading is a person's click; the line says
 * what was read, for whom, and what Slack refused, with the permission it named.
 */
import { useCallback, useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { getSlackKnowledgeStatus, syncSlackKnowledge, type SlackBotPermissions, type SlackKnowledgeStatus } from "@/lib/api";
import { formatDateTime } from "@/lib/format";

/** The row's line. A refusal says when it happened, and when the app's permissions were checked AFTER it and found
 *  complete it says the refusal is older than that check: on 2026-12-15 a card read "Slack refused conversations.list:
 *  missing_scope" undated, beside "has all 12 permissions · checked 2026-12-10" — the refusal was from before the app
 *  was reinstalled, and Read again read 16 channel-days. */
export function knowledgeSaid(status: SlackKnowledgeStatus | null, permissions?: SlackBotPermissions): string {
  if (!status) return "";
  if (status.refused) {
    const when = status.last_sync ? ` · ${formatDateTime(status.last_sync)}` : "";
    const since = !!status.last_sync && permissions?.state === "ok" && !!permissions.checked_at
      && Date.parse(permissions.checked_at) > Date.parse(status.last_sync);
    return status.refused + when
      + (since ? ` — before the app was checked on ${formatDateTime(permissions.checked_at)} and found to have every permission it needs; read again` : "");
  }
  if (status.last_sync) {
    return `${status.pages_indexed} channel-days read from ${status.channels.map(c => `#${c.name}`).join(", ") || "no channel"} · ${formatDateTime(status.last_sync)}`;
  }
  return "Not read yet. Only the channels the bot was invited to are read, and each is readable here by its members only.";
}

export function SlackKnowledgeRow({ botId, permissions }: { botId: string; permissions?: SlackBotPermissions }) {
  const [status, setStatus] = useState<SlackKnowledgeStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const read = useCallback(async () => {
    try { setStatus(await getSlackKnowledgeStatus(botId)); } catch (e) { setErr(e instanceof Error ? e.message : "Reading failed"); }
  }, [botId]);
  useEffect(() => { void read(); }, [read]);

  const go = async () => {
    setBusy(true); setErr("");
    try {
      await syncSlackKnowledge(botId);
      // The read runs in the background; look again shortly, then once more.
      window.setTimeout(() => void read(), 4000);
      window.setTimeout(() => { void read(); setBusy(false); }, 15000);
    } catch (e) { setErr(e instanceof Error ? e.message : "The read was refused"); setBusy(false); }
  };

  const said = knowledgeSaid(status, permissions);
  return (
    <div data-testid="slack-knowledge" className="aug-fs-sm" style={{ display: "flex", gap: 8, alignItems: "center", marginTop: 6, paddingLeft: 38, color: "var(--t2)" }}>
      <span style={{ flex: 1, minWidth: 0, color: status?.refused ? "var(--amb4)" : "var(--t2)" }}>{err || said}</span>
      <Button variant="outline" size="xs" disabled={busy} onClick={() => void go()}
        title="Read what was said in the channels this bot is in, readable here by each channel's members only">
        {busy ? "Reading…" : status?.last_sync ? "Read again" : "Read its channels"}
      </Button>
    </div>
  );
}
