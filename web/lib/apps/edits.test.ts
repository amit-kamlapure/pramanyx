import { describe, expect, it } from "vitest";

import { changesBetween, editsOf, isEmptyEdits, noEdits, reopenKey, withEdits, type AppEdits } from "@/lib/apps/edits";
import type { QueryShown } from "@/lib/api";

const PAGE = "<!doctype html><html><head><title>Sales</title></head><body><script>run()</script></body></html>";
const SHOWN: QueryShown = { as: "bar", summed: false, x: "status", bucket: "", series: [{ column: "orders", agg: "sum" }], split: "", top: 6,
  segments: "stacked", running: false, labels: false, columns: [], sort: "", descending: true, label: "" };

describe("an app's edits, kept beside its page", () => {
  it("is placed first in <head>, read back whole, and replaced — never doubled", () => {
    const e: AppEdits = { ...noEdits(), queries: { by_status: { limit: 3 } }, settings: { top_n: 3 } };
    const once = withEdits(PAGE, e);
    expect(once.indexOf('id="pramanyx-edits"')).toBeLessThan(once.indexOf("<title>"));
    expect(editsOf(once)).toEqual(e);
    const again = withEdits(once, { ...e, settings: { top_n: 4 } });
    expect(again.match(/pramanyx-edits/g)).toHaveLength(1);
    expect(withEdits(again, noEdits())).toBe(PAGE);
  });

  it("keeps a value that would close the script inside it", () => {
    const html = withEdits(PAGE, { ...noEdits(), settings: { note: "</script><b>x</b>" } });
    expect(html.match(/<\/script>/g)).toHaveLength(2);
    expect(editsOf(html).settings.note).toBe("</script><b>x</b>");
  });

  it("counts each thing changed, and reopens the page only for a setting or an added part", () => {
    const kept = noEdits();
    const draft: AppEdits = { ...kept, queries: { q: { limit: 2 } }, charts: { p: { query: "q", shown: { ...SHOWN }, viz: {} } } };
    expect(changesBetween(kept, draft)).toBe(2);
    expect(reopenKey(draft)).toBe(reopenKey(kept));
    expect(reopenKey({ ...draft, settings: { top_n: 2 } })).not.toBe(reopenKey(kept));
    expect(isEmptyEdits(kept)).toBe(true);
  });

  it("reads a page with no edits, or unreadable ones, as none", () => {
    expect(editsOf(PAGE)).toEqual(noEdits());
    expect(editsOf(PAGE.replace("<head>", '<head><script type="application/json" id="pramanyx-edits">{nope</script>'))).toEqual(noEdits());
  });
});
