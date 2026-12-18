import { readFile } from "node:fs/promises";
import path from "node:path";
import { runtimeAssets } from "@/components/notebooks/runtimeAssets";

// Static files from the locally installed browser distribution. This handler
// never accepts source, runs Python, downloads packages or proxies URLs.
export const runtime = "nodejs";

export async function GET(request: Request) {
  const file = new URL(request.url).searchParams.get("asset");
  if (!file || !Object.hasOwn(runtimeAssets, file)) return new Response(null, { status: 404 });
  try {
    const bytes = await readFile(path.join(process.cwd(), "node_modules", "pyodide", file));
    return new Response(new Uint8Array(bytes), { headers: {
      "Content-Type": "application/octet-stream", "X-Content-Type-Options": "nosniff",
      "Cache-Control": "private, max-age=3600", "Cross-Origin-Resource-Policy": "same-origin",
    } });
  } catch {
    return new Response("Install pyodide@0.27.7 in the web app to enable Python.", { status: 503 });
  }
}
