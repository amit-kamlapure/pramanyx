/**
 * The chat proxy's shared server-side plumbing — FL-1b.
 *
 * Extracted from `app/api/chat/route.ts` when the resume route arrived: a
 * `route.ts` must not export helpers (Next validates a route file's exports —
 * the `sseFrames.ts` lesson), so anything two routes share lives here instead.
 * Server-side only — the backend URL and key never reach the client bundle.
 */

/** The Python API. */
export function backendBase(): string {
  return (
    process.env.PRAMANYX_API_BASE ||
    process.env.NEXT_PUBLIC_API_BASE ||
    process.env.NEXT_PUBLIC_API_URL ||
    "http://127.0.0.1:8000"
  ).replace(/\/+$/, "");
}

/**
 * What the person's browser said about itself on the way in, carried on to the API: the clock it is in
 * (`lib/clock.ts`) and the workspace it has open (`lib/workspace.ts`). The app stamps both on every request it makes,
 * this route's included — and the route dropped them, so a question asked in the Ask panel or a Data Canvas read
 * "yesterday" and "last month" in UTC and outside any workspace while every other door read the person's
 * (the 2026-12-08 audit: one "yesterday", two figures). Named here as text: this file loads on the server, where the
 * modules that own the two names must not (`app/api/chat/serverSafe.test.ts`).
 */
export const FORWARDED_HEADERS = ["x-pramanyx-clock", "x-pramanyx-workspace"] as const;

/** The headers a request to the API carries. `from` is the browser's request to this route (or its headers): what
 *  it says of the person's clock and workspace rides on; nothing else of it does. */
export function backendHeaders(from?: Request | Headers | null): Record<string, string> {
  const incoming = from instanceof Headers ? from : from?.headers;
  const carried: Record<string, string> = {};
  for (const name of FORWARDED_HEADERS) {
    const value = (incoming?.get(name) ?? "").trim();
    if (value) carried[name] = value;
  }
  return {
    "content-type": "application/json",
    accept: "text/event-stream",
    ...carried,
    ...(process.env.PRAMANYX_SECRET_KEY
      ? { "x-pramanyx-key": process.env.PRAMANYX_SECRET_KEY }
      : {}),
  };
}
