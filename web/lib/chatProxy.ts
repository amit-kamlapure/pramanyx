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

/** Hosted chat uses the same host-only session as direct API requests. Only
 * an explicitly configured app origin may use this relay. The API still
 * verifies the session, tenant and permissions for each request. */
export function chatAccessError(req: Request): Response | null {
  const origin = process.env.PRAMANYX_CHAT_ORIGIN;
  if (!origin) return null;
  const secure = (url: URL) => url.protocol === "https:" ||
    (url.protocol === "http:" && ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname));
  try {
    const app = new URL(origin);
    const target = new URL(process.env.PRAMANYX_API_BASE ?? "");
    if (app.origin !== origin || !secure(app) || !secure(target) ||
        target.username || target.password || target.search || target.hash) throw Error();
  } catch {
    return new Response("Check the hosted chat origin and API address.", { status: 503 });
  }
  const site = req.headers.get("sec-fetch-site");
  const sender = req.headers.get("origin");
  if ((site && site !== "same-origin") || (sender && sender !== origin) ||
      (req.method === "POST" && (sender !== origin ||
        req.headers.get("content-type")?.split(";")[0].trim().toLowerCase() !== "application/json")) ||
      (!sender && site !== "same-origin")) {
    return new Response("Open this conversation from the app.", { status: 403 });
  }
  if (!sessionCookie(req.headers)) return new Response("Sign in to continue.", { status: 401 });
  return null;
}

// Match secrets.token_urlsafe(32) in security/sessions.py. Reject ambiguous
// cookies and never send unrelated browser cookies or a vault key upstream.
function sessionCookie(headers?: Headers): string | undefined {
  const matches = (headers?.get("cookie") ?? "").split(";").map(v => v.trim())
    .filter(v => v.startsWith("pramanyx_session="));
  return matches.length === 1 && /^pramanyx_session=[A-Za-z0-9_-]{43}$/.test(matches[0])
    ? matches[0] : undefined;
}

export function backendHeaders(from?: Request | Headers | null): Record<string, string> {
  const incoming = from instanceof Headers ? from : from?.headers;
  const carried: Record<string, string> = {};
  for (const name of FORWARDED_HEADERS) {
    const value = (incoming?.get(name) ?? "").trim();
    if (value) carried[name] = value;
  }
  const session = process.env.PRAMANYX_CHAT_ORIGIN && sessionCookie(incoming);
  return {
    "content-type": "application/json",
    accept: "text/event-stream",
    ...carried,
    ...(session ? { cookie: session } : {}),
  };
}
