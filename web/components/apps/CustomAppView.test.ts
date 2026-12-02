import { describe, expect, it } from "vitest";

import { framedPage } from "./CustomAppView";
import { frameWords } from "./NewCustomApp";

const host = { sdk: "window.Pramanyx={};", policy: "default-src 'none'; connect-src 'none'", sandbox: "allow-scripts" };

describe("a custom app's frame (Arc CA)", () => {
  it("puts the content policy and the SDK before anything of the page's own, as apps/sdk.py does", () => {
    const doc = framedPage("<!doctype html><html><head><script>own()</script></head><body></body></html>", host);
    const policyAt = doc.indexOf('http-equiv="Content-Security-Policy"');
    const sdkAt = doc.indexOf("window.Pramanyx={};");
    expect(policyAt).toBeGreaterThan(0);
    expect(sdkAt).toBeGreaterThan(policyAt);
    expect(doc.indexOf("own()")).toBeGreaterThan(sdkAt);
    expect(doc).toContain("connect-src &#39;none&#39;".replace(/&#39;/g, "'"));
  });

  it("gives a page with no head one, and a fragment a whole document", () => {
    expect(framedPage("<html><body>x</body></html>", host)).toMatch(/^<html><head><meta/);
    expect(framedPage("<p>x</p>", host)).toMatch(/^<!doctype html><html><head><meta[\s\S]*<body><p>x<\/p><\/body><\/html>$/);
  });

  it("says each thing the builder did in a person's words", () => {
    expect(frameWords({ type: "tried", op: "metric", ok: true, rows: 6 })).toBe("Tried a metric: 6 rows.");
    expect(frameWords({ type: "tested", round: 2, status: "failed", findings: ["a", "b"], kept: "kept", app_id: "x" }))
      .toBe("Page 2 did not pass: 2 findings; fixing them.");
    expect(frameWords({ type: "refused", round: 1, points: 2 })).toBe("The draft was refused on 2 points; fixing them.");
    expect(frameWords({ type: "refused", points: 1, said: ["The page writes its own colours (#fff)."] }))
      .toBe("The draft was refused on 1 point; fixing them. The page writes its own colours (#fff).");
    expect(frameWords({ type: "end" })).toBe("");
  });
});
