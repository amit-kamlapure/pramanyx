"use client";

/**
 * "Why are you reading this?" — the field a read asks for when the organisation has turned on "Ask for a reason before
 * anyone reads a run's details" (Settings; `pramanyx/govern/justifications.py`). The server refuses such a read with a
 * 422 `reason_required` and records the reason, with who gave it, on the governance feed under data access; this is
 * where a person gives it. Until R7b (2026-12-09) nothing in the app could: every trace view said "Failed to fetch
 * trace (422)" and the ledger's Download saved the refusal as the file.
 *
 * It stands in the place of what it guards — inline, never a pop-up — and says where the reason goes. A reason given in
 * this page for a subject is kept for it until the page reloads (`rememberedReason`), so opening the same run again does
 * not ask twice; each read still sends it and is recorded with it.
 */
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

/** The reasons given in this page, by what they were given for (a trace id, "ledger"). */
const given = new Map<string, string>();

/** The reason already given in this page for ``subject``, or "". */
export function rememberedReason(subject: string): string {
  return given.get(subject) ?? "";
}

/** Keep ``reason`` for ``subject`` for the rest of this page's life. */
export function rememberReason(subject: string, reason: string): void {
  if (reason.trim()) given.set(subject, reason.trim());
}

/** Forget every reason — for tests. */
export function forgetReasons(): void {
  given.clear();
}

export function ReasonToRead({ subject, what, onReason, style }: {
  /** What the reason is for, as `rememberedReason` keys it. */
  subject: string;
  /** What is about to be read, in words ("this run's trace"). */
  what: string;
  onReason: (reason: string) => void;
  style?: React.CSSProperties;
}) {
  const [text, setText] = useState("");
  const submit = () => {
    const reason = text.trim();
    if (!reason) return;
    rememberReason(subject, reason);
    onReason(reason);
  };
  return (
    <form data-testid="reason-to-read" aria-label="Why are you reading this?"
      onSubmit={e => { e.preventDefault(); submit(); }}
      style={{ display: "flex", flexDirection: "column", gap: 8, padding: 16, ...style }}>
      <div className="aug-fs-ui" style={{ color: "var(--t1)", fontWeight: 500 }}>Why are you reading this?</div>
      <div className="aug-fs-sm" style={{ color: "var(--t2)" }}>
        Your organisation asks for a reason before anyone reads {what}. It is recorded with your name on the governance
        feed, under data access.
      </div>
      <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
        <Input autoFocus value={text} onChange={e => setText(e.target.value)} maxLength={500}
          aria-label="Your reason" placeholder="e.g. checking why this answer differs from the dashboard"
          style={{ flex: 1, minWidth: 0 }} />
        <Button type="submit" size="sm" variant="outline" disabled={!text.trim()}>Read it</Button>
      </div>
    </form>
  );
}
