"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import type { Chat } from "@ai-sdk/react";
import type { PramanyxUIMessage } from "./chatTurn";
import { knowledgeIntent } from "./knowledgeIntent";
import { getActiveWorkspace, WORKSPACE_EVENT } from "./workspace";
import { AUTH_EXPIRED_EVENT } from "./auth";

type Send = Chat<PramanyxUIMessage>["sendMessage"];

export type Lookup = {
  id: string; session: string; connection: string; workspace: string; canvas: string; agent: string; query: string;
};

// Only a locally created display pair may mount the reader. Nothing received over the wire can request a lookup.
const local = Symbol("local knowledge lookup");
type DisplayMessage = PramanyxUIMessage & { [local]?: { request: Lookup; dismiss: () => void } };
export const lookupOf = (message?: DisplayMessage) => message?.[local];

export function useKnowledgeLookup(send: Send, messages: PramanyxUIMessage[], session: string,
  connection: string, canvas: string) {
  const [request, setRequest] = useState<Lookup | null>(null);
  const dismiss = useCallback(() => setRequest(null), []);
  useEffect(() => {
    window.addEventListener(WORKSPACE_EVENT, dismiss);
    window.addEventListener(AUTH_EXPIRED_EVENT, dismiss);
    window.addEventListener("pagehide", dismiss);
    return () => {
      window.removeEventListener(WORKSPACE_EVENT, dismiss);
      window.removeEventListener(AUTH_EXPIRED_EVENT, dismiss);
      window.removeEventListener("pagehide", dismiss);
    };
  }, [dismiss]);
  useEffect(() => { dismiss(); }, [session, connection, canvas, dismiss]);

  const sendMessage = useCallback<Send>(async (message, options) => {
    const text = message && "text" in message ? message.text : message?.parts?.map(p => p.type === "text" ? p.text : "").join("");
    const query = knowledgeIntent(text ?? "");
    if (query === null) {
      dismiss();
      return send(message, options);
    }
    // Do not call the SDK, even on failure. In particular, a private edit must never replace a filed turn.
    setRequest({ id: crypto.randomUUID(), query, session, connection, canvas, workspace: getActiveWorkspace(),
      agent: String((options?.body as { agent_id?: string } | undefined)?.agent_id ?? "") });
  }, [send, session, connection, canvas, dismiss]);

  const shown = useMemo(() => {
    if (!request || request.session !== session || request.connection !== connection || request.canvas !== canvas)
      return messages;
    // The SDK's history, debug parts, title, composer suggestions and later requests never see the words or results.
    const user: DisplayMessage = { id: request.id, role: "user", parts: [] };
    const answer: DisplayMessage = { id: request.id + "-lookup", role: "assistant", parts: [], [local]: { request, dismiss } };
    return [...messages, user, answer];
  }, [request, session, connection, canvas, messages, dismiss]);
  return { messages: shown, sendMessage };
}
