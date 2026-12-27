import { Suspense } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, render, screen } from "@/lib/testing";
import WeeklyPage from "@/app/weekly/[id]/page";

vi.mock("@/lib/auth", () => ({ installAuthFetch: vi.fn() }));
vi.mock("@/lib/config", () => ({ getApiBase: () => "http://local" }));
vi.mock("@/components/Chart", () => ({
  Chart: ({rows}: {rows: unknown[]}) => <div>{rows.length} days</div>,
}));

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

async function show(status: number, extra = {}) {
  const data = {start:"2026-12-14", end:"2026-12-20", prior:"2026-12-07", schema:"thelook",
    revision:3, read_at:"2026-12-22 00:00 UTC", insight:"Sunday led the week.", notes:["Period totals"],
    daily:Array.from({length:14}, (_,i) => ["2026-12-"+String(i+7).padStart(2,"0"), 17+i]),
    versions:{revenue:4}, kpis:[{metric:"revenue",label:"Revenue",value:"$189.00",previous:"$140.00",change:"+35%"}]};
  const api = vi.fn(async () => new Response(JSON.stringify({...data, ...extra}), {status}));
  vi.stubGlobal("fetch", api);
  await act(async () => {
    render(<Suspense><WeeklyPage params={Promise.resolve({id:"card"})}
      searchParams={Promise.resolve({revision:"3",workspace:"original"})} /></Suspense>);
  });
  return api;
}

it("displays the server revision, provenance and accessible daily table without recomputing", async () => {
  const api = await show(200);
  expect(await screen.findByText("$189.00")).toBeTruthy();
  expect(screen.getByText("Revenue v4")).toBeTruthy();
  expect(screen.getByText("14 days")).toBeTruthy();
  expect(screen.getByText("$17.00")).toBeTruthy();
  expect(api).toHaveBeenCalledTimes(1);
  expect(api).toHaveBeenCalledWith("http://local/me/weekly/card?revision=3", expect.objectContaining({
    cache:"no-store", headers:{"X-Pramanyx-Workspace":"original"},
  }));
});

it("keeps the filter scope, margin restriction and question source visible", async () => {
  await show(200, {settings:{days:7,channel:"Search",country:"France",compare:"year"},
    notes:["Gross margin withheld."], answer:{revision:2,question:"What changed?",text:"Saved result"}});
  expect(await screen.findByText(/Search.*France/)).toBeTruthy();
  expect(screen.getByText("Gross margin withheld.")).toBeTruthy();
  expect(screen.getByText("Based on revision 2")).toBeTruthy();
});

it.each([403,409])("never displays figures on an inaccessible revision (%i)", async status => {
  await show(status);
  expect(await screen.findByText(status === 409 ? /latest version/ : /Briefing unavailable/)).toBeTruthy();
  expect(screen.queryByText("$189.00")).toBeNull();
});
