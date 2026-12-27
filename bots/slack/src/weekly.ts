import type { Chat, Message, Thread } from "chat";
import type { BotRecord } from "./registry.js";

export interface Weekly {
  offer(thread: Thread, message: Message, turn: import("./pramanyx.js").TurnArtifacts): Promise<void>;
  command(thread: Thread, message: Message, text: string): Promise<boolean>;
  listen(bot: Chat): void;
}

const help = "To use a private weekly briefing, DM me “link” and enter your code under Settings → Integrations → Slack bots → Your Slack account. Check that the agent has approved metrics.";
const unavailable = "I couldn’t start this briefing. Check your date and try again.";
const commands = /^(?:show (?:me )?(?:the |my )?)?(?:weekly(?: executive)?|executive) briefing(?: (?:ending )?(\d{4}-\d{2}-\d{2}))?[.!?]?$/i;

type Action = {
  team?: {id: string}; channel?: {id: string}; message?: {ts: string};
  container?: {channel_id?: string; message_ts?: string};
  actions?: {action_id: string; block_id: string; value?: string; selected_date?: string; selected_option?: {value: string}}[];
};

export function weeklyClient(record: Pick<BotRecord, "id" | "team_id">, base: string,
                             env = process.env, send = fetch): Weekly {
  async function submit(data: object, path = "weekly") {
    try {
      const res = await send(base.replace(/\/$/, "") + "/slack-bots/" + encodeURIComponent(record.id) + "/" + path, {
        method: "POST", signal: AbortSignal.timeout(90000),
        headers: {
          "content-type": "application/json",
          "x-pramanyx-runtime-key": env.PRAMANYX_RUNTIME_KEY ?? "",
          ...(env.PRAMANYX_API_KEY ? {"x-api-key": env.PRAMANYX_API_KEY} : {}),
        },
        body: JSON.stringify(data),
      });
      if (res.ok) return "";
      console.warn("Slack request refused", path, res.status);
      return res.status === 403 ? help : unavailable;
    } catch {
      return "I couldn’t confirm the briefing request. Wait for the result before trying again.";
    }
  }
  return {
    async offer(thread, message, turn) {
      const raw = message.raw as {team?: string; channel?: string; ts?: string};
      const channel = raw?.channel ?? thread.id.split(":")[1];
      if (!thread.isDM || !channel?.startsWith("D") || !record.team_id || (raw?.team && raw.team !== record.team_id)
          || !turn.investigationId || !turn.envelope || turn.envelope.error) return;
      await submit({team:record.team_id, user:message.author.userId, channel, ts:raw?.ts ?? message.id,
        answer:turn.investigationId}, "offer");
    },
    async command(thread, message, text) {
      const match = commands.exec(text);
      if (!match) return false;
      if (!thread.isDM) {
        await thread.post("Ask for a weekly briefing in a direct message.");
        return true;
      }
      const raw = message.raw as {team?: string; channel?: string; ts?: string};
      const channel = raw?.channel ?? thread.id.split(":")[1];
      if (!channel?.startsWith("D") || !record.team_id || (raw?.team && raw.team !== record.team_id)) return true;
      const error = await submit({action: "start", team: record.team_id, channel, user: message.author.userId,
                                  ts: raw?.ts ?? message.id, selected: match[1]});
      if (error) await thread.post(error);
      return true;
    },
    listen(bot) {
      bot.onAction(["weekly_refresh", "weekly_date", "weekly_previous", "weekly_begin", "weekly_range",
        "weekly_compare", "weekly_channel", "weekly_country", "weekly_metric", "weekly_drill", "weekly_ask",
        "weekly_reset", "weekly_explore", "collab_continue"], async event => {
        const body = event.raw as Action;
        const action = body.actions?.find(a => a.action_id === event.actionId);
        const parts = /^weekly\.([a-f0-9]{32})\.(\d+)(?:\.(?:period|filter|tools|view))?$/.exec(action?.block_id ?? "");
        const channel = body.channel?.id ?? body.container?.channel_id;
        if (!channel?.startsWith("D") || !record.team_id || body.team?.id !== record.team_id) return;
        const ts = body.message?.ts ?? body.container?.message_ts;
        if (!ts || ts !== event.messageId) return;
        if (event.actionId === "collab_continue" && action?.value) {
          await submit({team:record.team_id, user:event.user.userId, channel, ts, value:action.value}, "continue");
          return;
        }
        if (!parts) return;
        const error = await submit({action: event.actionId.slice(7), team: record.team_id, channel,
          user: event.user.userId, ts, card: parts[1], revision: Number(parts[2]), value: action?.selected_option?.value, selected: action?.selected_date});
        if (error && event.thread?.isDM) await event.thread.post(error);
      });
    },
  };
}
