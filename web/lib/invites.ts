/**
 * Invite a colleague — Settings ▸ Access (`GET/POST /access/invites`, `POST /access/invites/accept`;
 * `pramanyx/identity/invites.py`; audit R9, 2026-12-09). Kept out of `lib/api.ts`: one small module for one door.
 */
import { fastApiError } from "@/lib/api";
import { getApiBase } from "@/lib/config";

export interface Invite {
  id: string; role: string; role_words: string; note: string; made_by: string; made_at: string; expires_at: string;
  used_by: string; used_at: string; withdrawn_by: string; withdrawn_at: string;
  /** open · used · withdrawn · expired */
  state: string;
}

export interface Invites { sign_in_on: boolean; said: string; days: number; invites: Invite[] }

async function answer<T>(res: Response, what: string): Promise<T> {
  if (!res.ok) throw new Error(fastApiError(await res.json().catch(() => ({})), `${what} failed (${res.status})`));
  return res.json();
}

const post = (path: string, body: unknown) => fetch(`${getApiBase()}${path}`, {
  method: "POST", headers: { "Content-Type": "application/json" }, credentials: "include", body: JSON.stringify(body),
});

export async function readInvites(): Promise<Invites> {
  return answer(await fetch(`${getApiBase()}/access/invites`, { credentials: "include" }), "Reading the invites");
}

/** A new invite; its `code` comes back this once. */
export async function makeInvite(role: string, note: string): Promise<Invite & { code: string }> {
  return answer(await post("/access/invites", { role, note }), "Making the invite");
}

export async function withdrawInvite(id: string): Promise<Invite> {
  return answer(await post(`/access/invites/${encodeURIComponent(id)}/withdraw`, {}), "Withdrawing the invite");
}

export async function acceptInvite(code: string): Promise<Invite> {
  return answer(await post("/access/invites/accept", { code }), "Accepting the invite");
}

/** The link a person hands their colleague: this app's address with the code (`?invite=`), read on arrival. */
export function inviteLink(code: string, origin = typeof window !== "undefined" ? window.location.origin : ""): string {
  return `${origin}/?invite=${encodeURIComponent(code)}`;
}

/** Where an invite opened before its person signed in waits, in this browser, until they have. */
export const PENDING_INVITE_KEY = "pramanyx_pending_invite";
