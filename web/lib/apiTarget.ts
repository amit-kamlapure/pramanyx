/** Match the configured origin and path after URL resolution. The browser may
 * also send workspace and clock headers to local Next.js proxy routes. */
export function isApiTarget(url: string, apiBase: string, allowLocalRoute = false): boolean {
  if (!url) return false;
  try {
    const page = typeof window === "undefined" ? undefined : window.location;
    const target = new URL(url, typeof document === "undefined" ? undefined : document.baseURI);
    if (target.protocol !== "http:" && target.protocol !== "https:") return false;
    if (allowLocalRoute && url.startsWith("/") && target.origin === page?.origin) return true;
    if (!apiBase) return false;
    const base = new URL(apiBase, page?.href);
    const path = base.pathname.replace(/\/+$/, "");
    return target.origin === base.origin &&
      (target.pathname === path || target.pathname.startsWith(path + "/"));
  } catch {
    return false;
  }
}
