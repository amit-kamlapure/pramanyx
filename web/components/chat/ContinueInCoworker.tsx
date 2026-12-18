"use client";
/**
 * "Continue in coworker" on every answer (audit R10, 2026-12-09: "the web app has no 'continue in coworker'"). The coworker
 * and the app keep one record; this carries a conversation from here to the coworker, where a new conversation begins on
 * the same connection with what was asked and answered here already in its box (`coworker/plugins/home`, `continueHere`).
 * The way in is the nine dots' own (`shell/AppSwitcher`, `coworkerHref`): the coworker's entry page, the person handed over,
 * the way back. Drawn only while a coworker is running — the API forgets one two minutes after it last said where it is —
 * so it never offers a way that leads nowhere.
 */
import { createContext, useContext, useEffect, useState } from "react";

import { coworkerHref } from "@/components/shell/AppSwitcher";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { fetchCoworkerDoor, mintCoworkerDelegation, type CoworkerDoor } from "@/lib/api";
import { tabHidden } from "@/lib/whenShown";

/** The conversation an answer is drawn in: which one, and on which connection. Given by the conversation's panel. */
export const ConversationOf = createContext<{ sessionId?: string; connectionId?: string }>({});

const FRESH_FOR = 30_000;
let known: { at: number; door: CoworkerDoor | null } = { at: 0, door: null };
let asking: Promise<CoworkerDoor | null> | null = null;
const heard = new Set<(door: CoworkerDoor | null) => void>();

/** Where the coworker is, read once for every answer on the page, and again only after half a minute. */
function readDoor(): void {
  if (asking || Date.now() - known.at < FRESH_FOR || tabHidden()) return;
  asking = fetchCoworkerDoor().catch(() => null).then((door) => {
    known = { at: Date.now(), door };
    asking = null;
    heard.forEach((tell) => tell(door));
    return door;
  });
}

export function useCoworkerDoor(): CoworkerDoor | null {
  const [door, setDoor] = useState<CoworkerDoor | null>(known.door);
  useEffect(() => {
    heard.add(setDoor);
    readDoor();
    return () => { heard.delete(setDoor); };
  }, []);
  return door;
}

/** The app's light or dark, as the page wears it now: carried so the coworker opens in it, as the nine dots do. */
function themeNow(): string | undefined {
  if (typeof document === "undefined") return undefined;
  const said = document.documentElement.getAttribute("data-theme");
  return said === "dark" || said === "light" ? said : undefined;
}

export function ContinueInCoworker() {
  const { sessionId, connectionId } = useContext(ConversationOf);
  const door = useCoworkerDoor();
  const [going, setGoing] = useState(false);
  // not inside the coworker's own frame of the app (its "In the app" page): there the conversation is carried on with
  // the coworker's own "Continue here"
  const framed = typeof window !== "undefined" && (window.top !== window.self || window.location.pathname === "/coworker");
  if (!sessionId || framed || !door?.available || !door.url) return null;
  const go = async () => {
    setGoing(true);
    // the person, handed to the coworker as the nine dots hand them; refused (not signed in), it opens as nobody in particular
    const delegation = await mintCoworkerDelegation().catch(() => null);
    window.location.assign(coworkerHref(door.url!, {
      connectionId, theme: themeNow(), back: window.location.href, delegation: delegation ?? undefined, chat: sessionId,
    }));
  };
  return (
    <Button variant="ghost" size="icon-xs" aria-label="Continue in coworker" title="Continue this conversation in the coworker"
      data-testid="answer-continue-in-coworker" disabled={going} onClick={() => { void go(); }}>
      <Icon name="apps" size={13} />
    </Button>
  );
}
