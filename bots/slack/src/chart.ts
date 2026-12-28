/**
 * RC-2 — the turn's chart, as a PNG Slack will actually show.
 *
 * Slack does not preview SVG; it files it as an attachment nobody opens. So the bot posts
 * a PNG — and since CP-5 it does not make one. The grammar was always single-sourced (the
 * SVG comes from the same Vega resolver the browser and the PDF use); the last conversion,
 * SVG to PNG, used to happen HERE too, with a second copy of resvg, and Arc CP's census
 * found the same transparent-background defect fixed twice in one day because of it. Now
 * `POST /charts/png` runs the platform's one rasterizer (`export.echarts.svg_to_png`, drawn
 * on white so a dark Slack theme cannot swallow the axis text) and this file only carries
 * the bytes.
 *
 * Every failure returns null and the caller posts its data table alone. A chart is the
 * nice-to-have half of an answer; the numbers are the answer.
 */

export interface ChartRequest {
  columns: string[];
  rows: unknown[][];
  chart_type: string;
  chart_config: Record<string, unknown>;
  title: string;
}

export type ChartRenderer = (req: ChartRequest, threadId?: string) => Promise<Buffer | null>;

interface Env {
  PRAMANYX_API_URL?: string;
  PRAMANYX_API_KEY?: string;
  PRAMANYX_CONNECTION_ID?: string;
}

const PNG_MAGIC = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);

// The Chat SDK's file transport cannot carry a data_visualization block.
// Keep the SDK thread destination, including the empty root of a flat DM.
export function slackCharts(env: Env, token: string, send: typeof fetch = fetch): ChartRenderer {
  const png = createChartRenderer(env, send);
  const base = (env.PRAMANYX_API_URL ?? "http://127.0.0.1:8000").replace(/\/+$/, "");
  return async (req, threadId) => {
    const dest = /^slack:([DCG][A-Z0-9]+)(?::(\d+\.\d+)?)?$/.exec(threadId ?? "");
    if (!dest || !token) return png(req);
    let block;
    try {
      const res = await send(base + "/charts/slack", {
        method: "POST", signal: AbortSignal.timeout(15000),
        headers: { "content-type": "application/json",
          ...(env.PRAMANYX_API_KEY ? { "x-api-key": env.PRAMANYX_API_KEY } : {}) },
        body: JSON.stringify({ ...req, connection_id: env.PRAMANYX_CONNECTION_ID ?? "workspace" }),
      });
      block = res.status === 200 ? await res.json() : null;
    } catch { return png(req); }
    if (block?.type !== "data_visualization") return png(req);
    try {
      const response = await send("https://slack.com/api/chat.postMessage", {
        method: "POST", redirect: "error", signal: AbortSignal.timeout(15000),
        headers: { authorization: "Bearer " + token, "content-type": "application/json; charset=utf-8" },
        body: JSON.stringify({ channel: dest[1], thread_ts: dest[2], text: block.title,
          blocks: [block], mrkdwn: false, unfurl_links: false, unfurl_media: false }),
      });
      const reply = await response.json();
      if (reply.ok) {
        console.info("Slack accepted native chart", block.chart.type);
        return null;
      }
      if (reply.ok === false) {
        console.warn("Slack refused native chart", reply.error);
        return png(req);
      }
    } catch { /* An ambiguous send must never be retried. The table still goes out. */ }
    console.warn("Could not confirm Slack chart delivery");
    return null;
  };
}

export function createChartRenderer(
  env: Env = process.env,
  fetchImpl: typeof fetch = fetch,
): ChartRenderer {
  const base = (env.PRAMANYX_API_URL ?? "http://127.0.0.1:8000").replace(/\/+$/, "");
  // The connection names the org whose currency the axis should read in. It is
  // never on the `/ask` wire, so the renderer supplies it the same way the ask
  // stream does — otherwise a euro business gets charts in bare numbers.
  const connection = env.PRAMANYX_CONNECTION_ID ?? "workspace";

  return async function renderChart(req) {
    try {
      const res = await fetchImpl(`${base}/charts/png`, {
        method: "POST",
        headers: {
          "content-type": "application/json",
          ...(env.PRAMANYX_API_KEY ? { "x-api-key": env.PRAMANYX_API_KEY } : {}),
        },
        body: JSON.stringify({ ...req, connection_id: connection }),
      });
      // 204 is the platform's honest "this data has no chart worth drawing" (or no
      // raster could be made) — the same verdict the browser reaches, not an error.
      if (res.status === 204 || !res.ok) return null;
      const png = Buffer.from(await res.arrayBuffer());
      return png.subarray(0, 8).equals(PNG_MAGIC) ? png : null;
    } catch {
      return null; // the API is down; the answer already went out without a picture
    }
  };
}
