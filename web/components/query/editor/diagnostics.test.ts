import { expect, it, vi } from "vitest";
import { sqlDiagnostics } from "./diagnostics";

const validate = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api", () => ({ validateQuery: validate }));
vi.mock("@/lib/query/parserClient", () => ({ validateSql: async () => [], isMetadataStatement: () => false }));
vi.mock("@codemirror/lint", () => ({ linter: (source: unknown) => source }));

it("discards a slow verdict from the old connection and rechecks identical SQL after clearing", async () => {
  let conn = "a";
  let sql = "SELECT 1";
  const view = { dom: { isConnected: true }, state: { doc: { toString: () => sql } }, dispatch: vi.fn() };
  const onVerdict = vi.fn();
  const lint = sqlDiagnostics({ getConn: () => conn, getDialect: () => "duckdb", onVerdict }) as unknown as (editor: typeof view) => Promise<unknown[]>;
  let finish!: (value: object) => void;
  validate.mockReturnValueOnce(new Promise(resolve => { finish = resolve; })).mockResolvedValue({});
  const slow = lint(view);
  await vi.waitFor(() => expect(validate).toHaveBeenCalledTimes(1));
  conn = "b";
  await lint(view);
  finish({ mutation_blockers: [{ name: "old", reason: "stale" }] });
  expect(await slow).toEqual([]);
  expect(onVerdict.mock.calls).toEqual([[{}]]);
  await lint(view);
  expect(validate).toHaveBeenCalledTimes(2);
  sql = "";
  await lint(view);
  expect(onVerdict).toHaveBeenLastCalledWith(null);
  sql = "SELECT 1";
  await lint(view);
  expect(validate).toHaveBeenCalledTimes(3);
});
