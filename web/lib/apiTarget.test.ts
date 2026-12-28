// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import { isApiTarget } from "./apiTarget";
import { authHeaderFor, credentialsFor } from "./auth";

const base = "https://api.example.invalid/v1";

describe("API destination", () => {
  it.each(["//outside.example.invalid/data", "https://api.example.invalid/v10", base + "/../elsewhere",
    "https://api.example.invalid:8443/v1", "https://api.example.invalid.other.invalid/v1", "http://["])
  ("leaves unrelated or malformed destinations alone (%s)", url => {
    expect(isApiTarget(url, base, true)).toBe(false);
    expect(authHeaderFor(url, base, "test")).toBeNull();
    expect(credentialsFor(url, base)).toBeUndefined();
  });
  it("preserves configured API routes and same-origin proxies", () => {
    expect(isApiTarget(base + "?q=one", base)).toBe(true);
    expect(isApiTarget(base + "/metrics", base + "/")).toBe(true);
    expect(isApiTarget("/demo-api/metrics", "/demo-api")).toBe(true);
    expect(isApiTarget("/api/chat", base, true)).toBe(true);
    expect(isApiTarget("/api/chat", base)).toBe(false);
    expect(isApiTarget("//external.example.invalid/path", "", true)).toBe(false);
  });
});
