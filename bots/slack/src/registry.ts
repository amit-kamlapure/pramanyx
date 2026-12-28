/**
 * RC-5 — the bot registry: what Pramanyx says this process should be running.
 *
 * The supervisor reads records over HTTP and never opens Pramanyx's databases. That is
 * not a style preference: `data/system.db` has been corrupted by a second process
 * mapping the same SQLite WAL index, and a long-lived bot host is exactly the kind of
 * second process that would do it.
 *
 * Records arrive with PLAINTEXT tokens — this endpoint is the one place that hands them
 * out, because a socket cannot be opened with a mask. Everything else in Pramanyx masks
 * them. Treat what comes back as a credential: never log it, never echo it.
 */

export interface BotRecord {
  id: string;
  name: string;
  enabled: boolean;
  agent_id: string;
  connection_id: string;
  bot_token: string;
  app_token: string;
  signing_secret: string;
  agent_view: boolean;
  team_id?: string;
  /** AO-6 — rehearse: a mention is answered in the asker's DM first and reaches the
   *  channel on their ✅. Absent on an older API's rows reads as off. */
  rehearse?: boolean;
}

export type FetchBots = () => Promise<BotRecord[]>;

/**
 * A fingerprint of everything that, if changed, means the running socket is wrong.
 *
 * Name is deliberately EXCLUDED: renaming a bot in Pramanyx should not drop a live
 * WebSocket and interrupt whoever is mid-thread. Credentials, bindings, agent_view and
 * rehearse are all included — each one changes what the socket IS or how it answers.
 */
export function fingerprint(b: BotRecord): string {
  return [b.bot_token, b.app_token, b.signing_secret,
          b.agent_id, b.connection_id, String(b.agent_view), String(b.rehearse ?? false)].join(" ");
}

export function createRegistry(
  env: {
    PRAMANYX_API_URL?: string;
    PRAMANYX_API_KEY?: string;
    /** The supervisor's own key, generated in Integrations → Slack. This route is the
     *  one that returns raw `xoxb-`/`xapp-` tokens, so it refuses an unauthenticated
     *  caller; a scoped key means the whole API does not have to be locked to open it. */
    PRAMANYX_RUNTIME_KEY?: string;
  } = process.env,
  fetchImpl: typeof fetch = fetch,
): FetchBots {
  const base = (env.PRAMANYX_API_URL ?? "http://127.0.0.1:8000").replace(/\/+$/, "");
  return async () => {
    const res = await fetchImpl(`${base}/slack-bots/runtime`, {
      headers: {
        accept: "application/json",
        ...(env.PRAMANYX_API_KEY ? { "x-api-key": env.PRAMANYX_API_KEY } : {}),
        ...(env.PRAMANYX_RUNTIME_KEY
          ? { "x-pramanyx-runtime-key": env.PRAMANYX_RUNTIME_KEY } : {}),
      },
    });
    // 503 is the platform refusing to hand credentials to an unauthenticated caller —
    // a configuration answer, not an outage, and worth saying so rather than letting a
    // supervisor retry-loop against a wall.
    if (res.status === 503) {
      throw new Error(
        "the API refused to serve bot credentials: generate a supervisor key in "
        + "Integrations → Slack and set it here as PRAMANYX_RUNTIME_KEY");
    }
    if (!res.ok) throw new Error(`registry read failed (HTTP ${res.status})`);
    const body = await res.json() as { bots?: BotRecord[] };
    // Disabled rows are filtered HERE rather than by the caller: "enabled" is the
    // platform's off switch, and a supervisor that opened a disabled bot's socket would
    // make that switch a lie.
    return (body.bots ?? []).filter((b) => b.enabled && b.bot_token && b.app_token);
  };
}

/** What one reconcile left running — the heartbeat's body (Arc AO-2a). */
export interface Heartbeat {
  /** This process, so two supervisors on one API are told apart: host, pid, started. */
  supervisor_id: string;
  /** Bot ids whose socket is open right now. */
  running: string[];
  /** Bot ids that could not be started this tick, with why. */
  failed: { id: string; error: string }[];
  /** How often this process reconciles, so the API can judge a silence. */
  reconcile_ms: number;
  /** What Slack says each bot's app was granted (bot id → scopes), for the ones read so far. */
  scopes?: Record<string, string[]>;
}

export type ScopeReader = (bots: Pick<BotRecord, "id" | "bot_token">[]) => Promise<Record<string, string[]>>;

/**
 * What each bot's Slack app was GRANTED, as Slack says it: `auth.test` names the token's scopes in its
 * `x-oauth-scopes` header. This process holds the tokens, so it is the one that can ask; the answer rides the
 * heartbeat and the platform compares it with the manifest it renders (the bot card's "missing permissions").
 *
 * Measured 2026-12-08: an app created from an older manifest ran for weeks 4 scopes short — no asker names, channel
 * reading refused — and nothing said so but a `missing_scope` line per message in this process's log.
 *
 * Read once per bot and again every `everyMs` (a reinstall changes the grant without changing the token). A bot that
 * cannot be read is simply absent from the answer: an unread grant is never reported as an empty one.
 */
export function createScopeReader(
  fetchImpl: typeof fetch = fetch,
  everyMs: number = 10 * 60_000,
  now: () => number = Date.now,
): ScopeReader {
  const known = new Map<string, { token: string; at: number; scopes: string[] }>();
  return async (bots) => {
    const out: Record<string, string[]> = {};
    for (const bot of bots) {
      if (!bot.id || !bot.bot_token) continue;
      const had = known.get(bot.id);
      if (had && had.token === bot.bot_token && now() - had.at < everyMs) {
        out[bot.id] = had.scopes;
        continue;
      }
      try {
        const res = await fetchImpl("https://slack.com/api/auth.test", {
          method: "POST",
          headers: { authorization: `Bearer ${bot.bot_token}`, "content-type": "application/x-www-form-urlencoded" },
        });
        const header = res.headers.get("x-oauth-scopes");
        const body = (await res.json().catch(() => ({}))) as { ok?: boolean };
        if (!res.ok || !body.ok || header === null) {
          if (had && had.token === bot.bot_token) out[bot.id] = had.scopes;   // the last reading stands
          continue;
        }
        const scopes = [...new Set(header.split(",").map((s) => s.trim()).filter(Boolean))].sort();
        known.set(bot.id, { token: bot.bot_token, at: now(), scopes });
        out[bot.id] = scopes;
      } catch {
        if (had && had.token === bot.bot_token) out[bot.id] = had.scopes;
      }
    }
    return out;
  };
}

export type PostHeartbeat = (beat: Heartbeat) => Promise<boolean>;

/**
 * The supervisor tells Pramanyx it is alive after every reconcile.
 *
 * Measured 2026-10-03 (docs/AGENT_OPS_STUDY_2026-10-03.md A1–A2): nothing starts this
 * process, nothing watches it, and the bot card read "enabled" on a machine where it was
 * not running at all. A heartbeat is the smallest fact that fixes the card: the API
 * stores the last one and shows *listening since …* or *not listening* with the command.
 *
 * Fail-soft on purpose — a heartbeat that cannot be delivered must not stop a socket that
 * is answering people. The result says whether it landed; the caller logs a change of
 * state, not every miss.
 */
export function createHeartbeat(
  env: {
    PRAMANYX_API_URL?: string;
    PRAMANYX_API_KEY?: string;
    PRAMANYX_RUNTIME_KEY?: string;
  } = process.env,
  fetchImpl: typeof fetch = fetch,
): PostHeartbeat {
  const base = (env.PRAMANYX_API_URL ?? "http://127.0.0.1:8000").replace(/\/+$/, "");
  return async (beat) => {
    try {
      const res = await fetchImpl(`${base}/slack-bots/runtime/heartbeat`, {
        method: "POST",
        headers: {
          "content-type": "application/json",
          accept: "application/json",
          ...(env.PRAMANYX_API_KEY ? { "x-api-key": env.PRAMANYX_API_KEY } : {}),
          ...(env.PRAMANYX_RUNTIME_KEY
            ? { "x-pramanyx-runtime-key": env.PRAMANYX_RUNTIME_KEY } : {}),
        },
        body: JSON.stringify(beat),
      });
      return res.ok;
    } catch {
      return false;
    }
  };
}
