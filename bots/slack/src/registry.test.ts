/**
 * The registry read and the heartbeat (Arc AO-2a) — the two things this process says to
 * Pramanyx, driven with a fake fetch so the headers and the body are read, not assumed.
 */
import { describe, expect, it } from "vitest";

import { createHeartbeat, createRegistry, createScopeReader, fingerprint, type BotRecord } from "./registry.js";

type Call = { url: string; init?: RequestInit };

function fakeFetch(status: number, body: unknown = {}) {
  const calls: Call[] = [];
  const impl = (async (url: string | URL | Request, init?: RequestInit) => {
    calls.push({ url: String(url), init });
    return new Response(JSON.stringify(body), { status,
      headers: { "content-type": "application/json" } });
  }) as unknown as typeof fetch;
  return { calls, impl };
}

describe("the registry read", () => {
  it("sends the supervisor key and keeps only enabled bots with both tokens", async () => {
    const { calls, impl } = fakeFetch(200, { bots: [
      { id: "a", enabled: true, bot_token: "xoxb", app_token: "xapp" },
      { id: "b", enabled: false, bot_token: "xoxb", app_token: "xapp" },
      { id: "c", enabled: true, bot_token: "", app_token: "xapp" },
    ] });
    const read = createRegistry({ PRAMANYX_API_URL: "http://api/", PRAMANYX_RUNTIME_KEY: "k1" }, impl);
    const bots = await read();
    expect(bots.map(b => b.id)).toEqual(["a"]);
    expect(calls[0].url).toBe("http://api/slack-bots/runtime");
    expect((calls[0].init?.headers as Record<string, string>)["x-pramanyx-runtime-key"]).toBe("k1");
  });

  it("names the remedy on a 503", async () => {
    const { impl } = fakeFetch(503);
    await expect(createRegistry({ PRAMANYX_API_URL: "http://api" }, impl)()).rejects.toThrow(
      /supervisor key/);
  });
});

describe("the fingerprint", () => {
  const rec: BotRecord = { id: "sb_1", name: "salesbot", enabled: true, agent_id: "ua_1", connection_id: "c1",
    bot_token: "xoxb-1", app_token: "xapp-1", signing_secret: "s", agent_view: true };
  it("AO-6 — flipping rehearse changes how the socket answers, so it reconciles; a rename does not", () => {
    expect(fingerprint({ ...rec, rehearse: true })).not.toBe(fingerprint(rec));
    expect(fingerprint({ ...rec, name: "renamed" })).toBe(fingerprint(rec));
    // An older API's row carries no `rehearse`; it reads as off, the same as an explicit false.
    expect(fingerprint({ ...rec, rehearse: false })).toBe(fingerprint(rec));
  });
});

describe("the heartbeat", () => {
  const beat = { supervisor_id: "host:1:now", running: ["a"], failed: [{ id: "b", error: "boom" }],
    reconcile_ms: 30_000 };

  it("POSTs what is listening, with the same key the registry read sends", async () => {
    const { calls, impl } = fakeFetch(200, { ok: true });
    const post = createHeartbeat({ PRAMANYX_API_URL: "http://api", PRAMANYX_RUNTIME_KEY: "k1" }, impl);
    expect(await post(beat)).toBe(true);
    expect(calls[0].url).toBe("http://api/slack-bots/runtime/heartbeat");
    expect(calls[0].init?.method).toBe("POST");
    expect((calls[0].init?.headers as Record<string, string>)["x-pramanyx-runtime-key"]).toBe("k1");
    expect(JSON.parse(String(calls[0].init?.body))).toEqual(beat);
  });

  it("never throws — a refused or unreachable API is a false, not a crash", async () => {
    const refused = createHeartbeat({ PRAMANYX_API_URL: "http://api" }, fakeFetch(503).impl);
    expect(await refused(beat)).toBe(false);
    const down = createHeartbeat({ PRAMANYX_API_URL: "http://api" },
      (async () => { throw new Error("ECONNREFUSED"); }) as unknown as typeof fetch);
    expect(await down(beat)).toBe(false);
  });
});

describe("createScopeReader — what Slack granted each bot's app", () => {
  function slack(header: string | null, ok = true) {
    const calls: { url: string; auth: string }[] = [];
    const impl = (async (url: string, init?: RequestInit) => {
      calls.push({ url: String(url), auth: String((init?.headers as Record<string, string>).authorization) });
      return new Response(JSON.stringify({ ok }), {
        status: 200, headers: header === null ? {} : { "x-oauth-scopes": header } });
    }) as unknown as typeof fetch;
    return { calls, impl };
  }

  it("reads the scopes off auth.test's header, with the bot's own token, and caches them", async () => {
    const { calls, impl } = slack("chat:write, app_mentions:read,im:history");
    let t = 0;
    const read = createScopeReader(impl, 600_000, () => t);
    const bots = [{ id: "sb_1", bot_token: "xoxb-test-1" }];
    expect(await read(bots)).toEqual({ sb_1: ["app_mentions:read", "chat:write", "im:history"] });
    expect(calls).toEqual([{ url: "https://slack.com/api/auth.test", auth: "Bearer xoxb-test-1" }]);
    t = 30_000;
    await read(bots);
    expect(calls).toHaveLength(1);                 // a heartbeat every 30 s is not a Slack call every 30 s
    t = 700_000;
    await read(bots);
    expect(calls).toHaveLength(2);                 // read again later: a reinstall changes the grant
  });

  it("an app Slack does not answer for is left out — never reported as granted nothing", async () => {
    expect(await createScopeReader(slack(null).impl)([{ id: "sb_1", bot_token: "x" }])).toEqual({});
    expect(await createScopeReader(slack("chat:write", false).impl)([{ id: "sb_1", bot_token: "x" }])).toEqual({});
    const down = (async () => { throw new Error("ENOTFOUND"); }) as unknown as typeof fetch;
    expect(await createScopeReader(down)([{ id: "sb_1", bot_token: "x" }])).toEqual({});
  });
});
