/**
 * The chart edge (CP-5). The bot no longer rasterizes: `POST /charts/png` runs the
 * platform's one rasterizer, and this file only carries the bytes. So the tests pin the
 * request (one grammar, drawn where it is defined, in the org's currency) and that every
 * way of not getting a PNG — 204, a dead API, a body that is not a PNG, a 500 — returns
 * null, so the caller posts its data table alone.
 */
import { describe, expect, it } from "vitest";

import { createChartRenderer, slackCharts } from "./chart.js";

const PNG = Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), Buffer.from("IHDR…")]);

const request = {
  columns: ["region", "revenue"],
  rows: [["East", 12], ["West", 9]] as unknown[][],
  chart_type: "bar",
  chart_config: {},
  title: "Revenue by region",
};

describe("createChartRenderer", () => {
  it("asks the platform for the PNG — one rasterizer, the platform's", async () => {
    let seen: { url: string; body: unknown } | null = null;
    const render = createChartRenderer(
      { PRAMANYX_API_URL: "http://api.test", PRAMANYX_API_KEY: "k", PRAMANYX_CONNECTION_ID: "lux" },
      async (url, init) => {
        seen = { url: String(url), body: JSON.parse(String(init?.body)) };
        expect((init?.headers as Record<string, string>)["x-api-key"]).toBe("k");
        return new Response(PNG, { status: 200, headers: { "content-type": "image/png" } });
      },
    );
    const png = await render(request);
    expect(seen!.url).toBe("http://api.test/charts/png");
    // The connection rides along so the door can resolve the org's currency —
    // the symbol is never on the `/ask` wire for a headless caller to relay.
    expect(seen!.body).toEqual({ ...request, connection_id: "lux" });
    expect(png).toEqual(PNG);
  });

  it("204 means the data has no honest chart — not an error to report", async () => {
    const render = createChartRenderer({}, async () => new Response(null, { status: 204 }));
    expect(await render(request)).toBeNull();
  });

  it("a down door, a body that is not a PNG, and a failed render all degrade to the table", async () => {
    const down = createChartRenderer({}, async () => { throw new Error("ECONNREFUSED"); });
    expect(await down(request)).toBeNull();

    const wrong = createChartRenderer({}, async () => new Response("<svg/>", { status: 200 }));
    expect(await wrong(request)).toBeNull();

    const failed = createChartRenderer({}, async () => new Response("boom", { status: 500 }));
    expect(await failed(request)).toBeNull();
  });
});

describe("native Slack charts", () => {
  const block = { type: "data_visualization", title: "Revenue", chart: { type: "bar" } };
  for (const thread of ["slack:D123:", "slack:C123:100.25"]) {
    it("uses the exact Slack destination and separates credentials for " + thread, async () => {
      const calls: [string, RequestInit | undefined][] = [];
      const render = slackCharts({PRAMANYX_API_URL:"http://local",PRAMANYX_API_KEY:"api"}, "bot", async (url, init) => {
        calls.push([String(url), init]);
        return Response.json(calls.length === 1 ? block : {ok:true});
      });
      expect(await render(request, thread)).toBeNull();
      expect(calls.map(([u]) => u)).toEqual(["http://local/charts/slack","https://slack.com/api/chat.postMessage"]);
      expect(calls[0][1]?.headers).not.toHaveProperty("authorization");
      expect(calls[1][1]?.headers).not.toHaveProperty("x-api-key");
      expect(JSON.parse(String(calls[1][1]?.body))).toMatchObject({channel: thread.split(":")[1], blocks:[block]});
      expect(JSON.parse(String(calls[1][1]?.body)).thread_ts).toBe(thread.split(":")[2] || undefined);
    });
  }
  it("falls back on unsupported forms or a definite rejection only", async () => {
    for (const mode of ["unsupported","rejected","timeout"]) {
      const render = slackCharts({}, "bot", async url => {
        if (String(url).endsWith("/charts/slack")) return Response.json(mode === "unsupported" ? null : block);
        if (String(url).endsWith("/charts/png")) return new Response(PNG);
        if (mode === "timeout") throw Error("unknown send state");
        return Response.json({ok:false,error:"invalid_blocks"});
      });
      expect(await render(request, "slack:D123:")).toEqual(mode === "timeout" ? null : PNG);
    }
  });
});
