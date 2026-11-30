/**
 * One size per role in the app and the coworker (the user, 2026-11-30): the values live in `lib/typeRoles.ts`, the app's
 * stylesheet and components read them, and the coworker's brand plugin writes them over its shell.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { COMPOSER_TEXT, RAIL_LABEL, SENT_QUESTION } from "@/lib/typeRoles";

const read = (p: string) => readFileSync(join(__dirname, "..", p), "utf8");

describe("one size per role, app and coworker", () => {
  it("the app's rail is set at the rail's size", () => {
    const rule = read("app/globals.css").match(/\.aug-nav-item\s*\{[^}]*\}/)?.[0] ?? "";
    expect(rule).toContain(`font-size: ${RAIL_LABEL}px`);
  });
  it("the app's sent question and composer read the shared values; the coworker's brand plugin writes the same", () => {
    expect(read("components/ChatMessage.tsx")).toMatch(/fontSize: SENT_QUESTION\.fontSize/);
    expect(read("components/ChatPanel.tsx")).toMatch(/fontSize: COMPOSER_TEXT/);
    const brand = read("../coworker/plugins/brand/src/client.js");
    expect(brand).toContain('from "@/lib/typeRoles"');
    for (const used of ["SENT_QUESTION.fontSize", "SENT_QUESTION.radius", "COMPOSER_TEXT", "RAIL_LABEL"]) expect(brand).toContain(used);
    expect(SENT_QUESTION.fontSize).toBe(COMPOSER_TEXT);                      // what you type is the size it is sent at
  });
});
