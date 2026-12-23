import { StrictMode } from "react";
import { cleanup, render, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { InviteArrival } from "./InviteArrival";
import { acceptInvite, PENDING_INVITE_KEY, type Invite } from "@/lib/invites";
import { toast } from "@/components/ui/toast";
import { signedInEmail } from "@/lib/auth";

vi.mock("@/lib/auth", () => ({ signedInEmail: vi.fn() }));
vi.mock("@/lib/invites", () => ({ PENDING_INVITE_KEY: "invite", acceptInvite: vi.fn() }));
vi.mock("@/components/ui/toast", () => ({ toast: { success: vi.fn(), info: vi.fn(), error: vi.fn() } }));

afterEach(() => {
  cleanup();
  sessionStorage.removeItem(PENDING_INVITE_KEY);
  vi.clearAllMocks();
});

it("redeems once across remounts and preserves the next pending invite", async () => {
  vi.mocked(signedInEmail).mockReturnValue("tester@example.invalid");
  const request = Promise.withResolvers<Invite>();
  vi.mocked(acceptInvite).mockReturnValue(request.promise);
  history.replaceState({}, "", "/?invite=first");
  render(<StrictMode><InviteArrival /></StrictMode>).unmount();
  render(<InviteArrival />);
  expect(location.search).toBe("");
  expect(acceptInvite).toHaveBeenCalledTimes(1);
  sessionStorage.setItem(PENDING_INVITE_KEY, "next");
  request.resolve({ role_words: "Editor" } as Invite);
  await waitFor(() => expect(toast.success).toHaveBeenCalledTimes(1));
  expect(sessionStorage.getItem(PENDING_INVITE_KEY)).toBe("next");
});

it("prompts once before sign-in and keeps the code until redemption", () => {
  vi.mocked(signedInEmail).mockReturnValue("");
  history.replaceState({}, "", "/?invite=pending");
  render(<StrictMode><InviteArrival /></StrictMode>);
  expect(toast.info).toHaveBeenCalledTimes(1);
  expect(acceptInvite).not.toHaveBeenCalled();
  expect(sessionStorage.getItem(PENDING_INVITE_KEY)).toBe("pending");
});
