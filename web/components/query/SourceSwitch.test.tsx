import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, render, screen } from "@/lib/testing";
import { useRichSchema } from "@/lib/schema-context";
import { SavedQueryBar } from "./SavedQueryBar";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("discards the prior saved list even when the transport ignores cancellation", async () => {
  let late!: (value: Response) => void;
  const pending = new Promise<Response>(resolve => { late = resolve; });
  const fetcher = vi.fn()
    .mockReturnValueOnce(pending)
    .mockResolvedValueOnce(Response.json([{ connection_id: "west", name: "West" }]));
  vi.stubGlobal("fetch", fetcher);
  const list = vi.fn();
  const menu = (key: string) => <SavedQueryBar key={key} connId={key} onList={list}
    mode="sql" binding={null} savable={false} />;
  const { rerender } = render(menu("east"));
  rerender(menu("west"));
  expect(fetcher.mock.calls[0][1].signal.aborted).toBe(true);
  await act(async () => { late(Response.json([{ connection_id: "east", name: "East" }])); });
  expect(list).toHaveBeenLastCalledWith([{ connection_id: "west", name: "West" }]);
  expect(list.mock.calls.flat(2)).not.toContainEqual(expect.objectContaining({ name: "East" }));
});

it("cancels metadata only when the last reader leaves its source", async () => {
  const fetcher = vi.fn()
    .mockReturnValueOnce(new Promise<Response>(() => {}))
    .mockResolvedValueOnce(Response.json({ tables: [{ name: "West" }] }));
  vi.stubGlobal("fetch", fetcher);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  function Tables({ source }: { source: string }) {
    return <span>{useRichSchema(source).schema?.tables[0]?.name}</span>;
  }
  const view = (first: string, second: string) => <QueryClientProvider client={client}>
    <Tables source={first}/><Tables source={second}/>
  </QueryClientProvider>;
  const { rerender } = render(view("east", "east"));
  expect(fetcher).toHaveBeenCalledTimes(1);
  const signal = fetcher.mock.calls[0][1].signal;
  rerender(view("west", "east"));
  expect(signal.aborted).toBe(false);
  rerender(view("west", "west"));
  expect(signal.aborted).toBe(true);
  expect(await screen.findAllByText("West")).toHaveLength(2);
  expect(fetcher).toHaveBeenCalledTimes(2);
  client.clear();
});
