/**
 * A grid's head controls answer the pointer on THAT head only (the user, 2026-11-30: "Why are table headers dancing with
 * filter dropdowns? We had solved this problem earlier"). The 2026-11-16 fix floated each head's sort and ▾ over its
 * right edge on `group-hover`, and Tailwind's bare `group-hover` fires for ANY ancestor marked `group`: an answer in the
 * conversation is one (`ChatMessage`), so is a dashboard tile — pointing anywhere in the answer drew every head's
 * controls at once, over the column names. A grid keys them to its own named group, `group/head`.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

const GRIDS = ["components/AugTable.tsx", "components/query/ResultsGrid.tsx"];

describe("a grid's head controls answer their own head", () => {
  for (const g of GRIDS) {
    it(`${g} reveals them on its own head's group, never an ancestor's`, () => {
      const text = readFileSync(join(__dirname, "..", g), "utf8");
      expect(text).toMatch(/group-hover\/head:/);
      expect(text.match(/group-(hover|focus-within):/g) ?? []).toEqual([]);
    });
  }
});
