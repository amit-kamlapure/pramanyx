"use client";

/**
 * Disputing a claim asks for words before it is sent (2026-11-30: a review is a new version of the claim in the
 * Record, naming the person). A finding — what a query measured — is disputed with what is true instead, which
 * becomes the claim as it now stands, the wrong version kept; a hypothesis — stated without a query of its own — with
 * why it is false. Shared by the Evidence register and a run's Evidence tab, so both ask the same way.
 */
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import type { ClaimReviewWords } from "@/lib/api";

export function DisputeWords({ hypothesis, saving, onSend, onCancel }: {
  hypothesis: boolean;
  saving: boolean;
  onSend: (words: ClaimReviewWords) => void;
  onCancel: () => void;
}) {
  const [said, setSaid] = useState("");
  const [why, setWhy] = useState("");
  const ready = said.trim().length > 0;
  const send = () => onSend(hypothesis
    ? { note: said.trim() }
    : { corrected: said.trim(), ...(why.trim() ? { note: why.trim() } : {}) });
  return (
    <div data-testid="dispute-words" style={{ display: "flex", flexDirection: "column", gap: 6, marginTop: 6 }}>
      <Textarea rows={2} autoFocus value={said} onChange={e => setSaid(e.target.value)}
        aria-label={hypothesis ? "Why it is false" : "What is true instead"}
        placeholder={hypothesis ? "Why is it false? What shows it?" : "What is true instead? It replaces this claim; the claim is kept as the version it corrects."} />
      {!hypothesis && (
        <Textarea rows={1} value={why} onChange={e => setWhy(e.target.value)} aria-label="Why (optional)"
          placeholder="Why (optional)" />
      )}
      <div style={{ display: "flex", gap: 6 }}>
        <Button size="xs" disabled={!ready || saving} onClick={send}>Send</Button>
        <Button size="xs" variant="ghost" onClick={onCancel}>Cancel</Button>
      </div>
    </div>
  );
}
