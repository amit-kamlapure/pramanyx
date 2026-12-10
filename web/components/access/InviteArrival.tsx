"use client";

/**
 * An invite link opened (`/?invite=CODE`, Settings ▸ Access ▸ Invite a colleague; audit R9). Signed in, the code is
 * redeemed for the person at once and they are told the role they now hold. Not signed in yet, the code waits in this
 * browser and the person is told to sign in (top right); after the sign-in reloads the page, it is redeemed. The code
 * leaves the address bar either way. A refused code says why. Draws nothing.
 */
import { useEffect } from "react";

import { toast } from "@/components/ui/toast";
import { signedInEmail } from "@/lib/auth";
import { PENDING_INVITE_KEY, acceptInvite } from "@/lib/invites";

export function InviteArrival() {
  useEffect(() => {
    const url = new URL(window.location.href);
    const fresh = url.searchParams.get("invite");
    if (fresh) {
      try { sessionStorage.setItem(PENDING_INVITE_KEY, fresh); } catch { /* redeemed now, or opened again */ }
      url.searchParams.delete("invite");
      window.history.replaceState(window.history.state, "", url);
    }
    let code = fresh;
    try { code = code || sessionStorage.getItem(PENDING_INVITE_KEY); } catch { /* none kept */ }
    if (!code) return;
    if (!signedInEmail()) {
      toast.info("You opened an invite", { description: "Sign in (top right) to accept it — the role is given to the person signed in." });
      return;
    }
    acceptInvite(code)
      .then(inv => toast.success(`You joined as ${inv.role_words}`, { description: "Your invite was accepted." }))
      .catch(e => toast.error("The invite was not accepted", { description: e instanceof Error ? e.message : String(e) }))
      .finally(() => { try { sessionStorage.removeItem(PENDING_INVITE_KEY); } catch { /* gone */ } });
  }, []);
  return null;
}
