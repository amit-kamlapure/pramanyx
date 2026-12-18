"use client";
/**
 * "Continue in coworker" on every answer (audit R10, 2026-12-09: "the web app has no 'continue in coworker'"). The coworker
 * and the app keep one record; this carries a conversation from here to the coworker, where a new conversation begins on
 * the same connection with what was asked and answered here already in its box (`coworker/plugins/home`, `continueHere`).
 * The way in is the nine dots' own (`shell/AppSwitcher`, `coworkerHref`): the coworker's entry page, the person handed over,
 * the way back. Drawn only while a coworker is running — the API forgets one two minutes after it last said where it is —
 * so it never offers a way that leads nowhere.
 */
import { createContext, useContext, useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { coworkerHref } from "@/components/shell/AppSwitcher";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { fetchCoworkerDoor, mintCoworkerDelegation, type CoworkerDoor } from "@/lib/api";
import { useExperience } from "@/lib/profiles";
import { tabHidden } from "@/lib/whenShown";

/** The conversation an answer is drawn in: which one, and on which connection. Given by the conversation's panel. */
export const ConversationOf = createContext<{ sessionId?: string; connectionId?: string }>({});

/** Share a lookup across answers, never across identities or workspaces. */
export function useCoworkerDoor(): CoworkerDoor | null {
  const { ready, allows, scope } = useExperience();
  const enabled = ready && allows("conversations") && !tabHidden();
  const { data } = useQuery({
    queryKey: ["coworker-door", scope],
    queryFn: () => fetchCoworkerDoor().catch(() => null),
    enabled, staleTime: 30_000, gcTime: 30_000,
  });
  return enabled ? data ?? null : null;
}

/** The app's light or dark, as the page wears it now: carried so the coworker opens in it, as the nine dots do. */
function themeNow(): string | undefined {
  if (typeof document === "undefined") return undefined;
  const said = document.documentElement.getAttribute("data-theme");
  return said === "dark" || said === "light" ? said : undefined;
}

export function ContinueInCoworker() {
  const { ready, allows, scope } = useExperience();
  const { sessionId, connectionId } = useContext(ConversationOf);
  // not inside the coworker's own frame of the app (its "In the app" page): there the conversation is carried on with
  // the coworker's own "Continue here"
  const framed = typeof window !== "undefined" && (window.top !== window.self || window.location.pathname === "/coworker");
  if (!ready || !allows("conversations") || !sessionId || framed) return null;
  return <ContinueButton key={JSON.stringify([scope, sessionId, connectionId])} sessionId={sessionId} connectionId={connectionId} />;
}

function ContinueButton({ sessionId, connectionId }: { sessionId: string; connectionId?: string }) {
  const door = useCoworkerDoor();
  const [going, setGoing] = useState(false);
  if (!door?.available || !door.url) return null;
  const go = async (button: HTMLButtonElement) => {
    setGoing(true);
    // the person, handed to the coworker as the nine dots hand them; refused (not signed in), it opens as nobody in particular
    const delegation = await mintCoworkerDelegation().catch(() => null);
    if (!button.isConnected) return;
    window.location.assign(coworkerHref(door.url!, {
      connectionId, theme: themeNow(), back: window.location.href, delegation: delegation ?? undefined, chat: sessionId,
    }));
  };
  return (
    <Button variant="ghost" size="icon-xs" aria-label="Continue in coworker" title="Continue this conversation in the coworker"
      data-testid="answer-continue-in-coworker" disabled={going} onClick={e => { void go(e.currentTarget); }}>
      <Icon name="apps" size={13} />
    </Button>
  );
}
