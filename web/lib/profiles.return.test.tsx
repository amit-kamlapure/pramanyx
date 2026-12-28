import { act, fireEvent, renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { makeProfile, useResolvedExperience, WORKSPACE_UNAVAILABLE } from "./profiles";

const covered = () => document.documentElement.hasAttribute("data-checking-workspace");
const profile = (signedIn = true) => Response.json({
  workspace: "trial", signedIn, base: makeProfile(), profile: makeProfile(),
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("keeps the signed page covered until the latest return check commits", async () => {
  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(false);
  const pending: Array<(r: Response) => void> = [];
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(profile())
    .mockImplementation(() => new Promise<Response>(resolve => pending.push(resolve))));
  const { result } = renderHook(() => useResolvedExperience("trial"));
  await waitFor(() => expect(result.current.ready).toBe(true));
  const change = (value: boolean) => {
    hidden.mockReturnValue(value);
    fireEvent(document, new Event("visibilitychange"));
    expect(covered()).toBe(true);
  };
  change(true);
  change(false);
  change(true);
  change(false);
  await act(async () => pending[0](profile()));
  expect(covered()).toBe(true);
  await act(async () => pending[1](profile()));
  expect(covered()).toBe(false);
  expect(result.current.ready).toBe(true);
  change(true);
  change(false);
  await act(async () => pending[2](Response.json(
    { detail: { code: "workspace_access_required" } }, { status: 403 })));
  expect(result.current.error).toBe(WORKSPACE_UNAVAILABLE);
  expect(result.current.ready).toBe(false);
  expect(covered()).toBe(false);
});

it("leaves unsigned local sessions alone", async () => {
  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(false);
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(profile(false)));
  const { result } = renderHook(() => useResolvedExperience("trial"));
  await waitFor(() => expect(result.current.ready).toBe(true));
  hidden.mockReturnValue(true);
  fireEvent(document, new Event("visibilitychange"));
  expect(covered()).toBe(false);
});
