// @vitest-environment jsdom
/** Invite a colleague (audit R9): with sign-in off the card says why no invite can be made; on, a role makes a link,
 *  shown once to hand on — the body the page sends is `{role, note}`. */
import { describe, expect, it, vi } from "vitest";

import { InviteColleague } from "@/components/access/InviteColleague";
import { fireEvent, render, screen, waitFor } from "@/lib/testing";

describe("Invite a colleague", () => {
  it("says invites need sign-in turned on, and offers no button that cannot work", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ sign_in_on: false, said: "Invites need sign-in turned on: …", days: 7, invites: [] }))));
    render(<InviteColleague />);
    expect(await screen.findByTestId("invite-needs-sign-in")).toHaveTextContent("Invites need sign-in turned on");
    expect(screen.queryByTestId("invite-create")).toBeNull();
  });

  it("makes an invite for a role and shows its link once", async () => {
    const calls: { url: string; body: unknown }[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url: String(url), body: init?.body ? JSON.parse(String(init.body)) : null });
      if (init?.method === "POST") return new Response(JSON.stringify({ id: "inv_1", role: "viewer", role_words: "Viewer", code: "ABCDEFGHJK", state: "open" }), { status: 201 });
      return new Response(JSON.stringify({ sign_in_on: true, said: "", days: 7, invites: [] }));
    }));
    render(<InviteColleague />);
    fireEvent.change(await screen.findByLabelText("Who it is for"), { target: { value: "Bo in Finance" } });
    fireEvent.click(screen.getByTestId("invite-create"));
    await waitFor(() => expect(screen.getByTestId("invite-made")).toBeInTheDocument());
    expect(calls.find(c => c.url.endsWith("/access/invites") && c.body)?.body).toEqual({ role: "viewer", note: "Bo in Finance" });
    expect((screen.getByLabelText("Invite link") as HTMLInputElement).value).toBe(`${window.location.origin}/?invite=ABCDEFGHJK`);
  });
});
