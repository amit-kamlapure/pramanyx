"use client";

/**
 * One run's findings, opened on the Evidence page (2026-11-30). A past deep run opened in a panel of its own, whose
 * Evidence tab listed that run's findings to confirm, dispute or mark as needing context; a past run now opens in the
 * one conversation, and its findings open here — the Evidence page held to that run, with a way back to every run's.
 * Kept in memory, never in the address.
 */
import { useSyncExternalStore } from "react";

import { requestTab } from "@/lib/navigate";

let run: { id: string; question: string } | null = null;
const listeners = new Set<() => void>();

function set(next: typeof run): void {
  run = next;
  listeners.forEach(l => l());
}

/** Open the Evidence page on one run's findings. */
export function showRunFindings(id: string, question: string, conn?: string): void {
  set({ id, question });
  requestTab("evidence", conn ? { conn } : undefined);
}

/** Back to every run's findings. */
export function clearRunFindings(): void {
  set(null);
}

export function useRunFindings(): { id: string; question: string } | null {
  return useSyncExternalStore(l => { listeners.add(l); return () => { listeners.delete(l); }; }, () => run, () => null);
}
