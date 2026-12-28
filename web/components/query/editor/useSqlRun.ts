import { useCallback, useEffect, useRef, useState } from "react";
import { QueryCancelled, runWorkbenchQuery, type TypedQueryPage, type TypedQueryResult } from "@/lib/api";
import { findParams, type StatementRange } from "@/lib/query/parserClient";

export interface SqlRun {
  key: number;
  document: string;
  statements: StatementRange[];
  limit: number;
  startedAt: number;
  results: TypedQueryResult[];
  readAt: string[];
  index: number;
  // A refusal can arrive without a result. Keep it separate from actual rows.
  stopped?: { runId?:string; index: number; message: string; cancelled: boolean };
}

/** A batch belongs to the tab that started it, even if the user moves to
 * another tab during a request. Closing a tab also stops its remaining work. */
export function useSqlRun(connection: string, tab: string, schemaName?: string) {
  const [runs, setRuns] = useState<Record<string, SqlRun>>({});
  const controllers = useRef(new Map<string, AbortController>());
  const sequence = useRef(0);
  const run = runs[tab];

  useEffect(() => {
    setRuns({});
    const pending = controllers.current;
    return () => {
      pending.forEach(controller => controller.abort());
      pending.clear();
    };
  }, [connection]);

  const closeRun = useCallback((id: string) => {
    controllers.current.get(id)?.abort();
    controllers.current.delete(id);
    setRuns(prev => {
      const next = { ...prev };
      delete next[id];
      return next;
    });
  }, []);

  // Ignore late page loads and related rows after a rerun, close or connection switch.
  function update(key: number, change: (current: SqlRun) => SqlRun) {
    setRuns(prev => prev[tab]?.key === key ? { ...prev, [tab]: change(prev[tab]) } : prev);
  }

  async function execute(document: string, statements: StatementRange[], limit: number,
    values: Record<string, unknown>, status: (value: "ok" | "error" | undefined) => void, revision?:number) {
    const pending = controllers.current;
    if (!connection || !tab || !statements.length || pending.has(tab)) return;
    const controller = new AbortController();
    pending.set(tab, controller);
    const key = ++sequence.current;
    const initial: SqlRun = {
      key, document, statements, limit, startedAt: Date.now(), results: [], readAt: [], index: 0,
    };
    setRuns(prev => ({ ...prev, [tab]: initial }));
    let index = 0;
    let failedId:string|undefined;
    try {
      for (const { text } of statements) {
        const params = Object.fromEntries(findParams(text).filter(n => Object.hasOwn(values, n)).map(n => [n, values[n]]));
        const result = revision !== undefined ? await runWorkbenchQuery(connection, text, limit, params, controller.signal, schemaName, revision) : await runWorkbenchQuery(connection, text, limit, params, controller.signal, ...(schemaName ? [schemaName] : []));
        if (controller.signal.aborted) throw new QueryCancelled();
        if (result.error) {failedId=result.run_id??undefined; throw new Error(result.error);}
        const readAt = new Date().toISOString();
        update(key, current => ({
          ...current, results: [...current.results, { ...result, params }],
          readAt: [...current.readAt, readAt], index: current.results.length,
        }));
        index++;
      }
      status("ok");
    } catch (err) {
      if (pending.get(tab) !== controller) return;
      const cancelled = err instanceof QueryCancelled || controller.signal.aborted;
      const reason = err instanceof Error ? err.message : "Query failed";
      const message = cancelled ? `Cancelled after ${index} of ${statements.length} statements.`
        : statements.length > 1 ? `Statement ${index + 1} of ${statements.length} failed: ${reason}` : reason;
      update(key, current => ({ ...current, index: -1, stopped: { index, message, cancelled, runId:failedId } }));
      status(cancelled ? undefined : "error");
    } finally {
      if (pending.get(tab) === controller) {
        pending.delete(tab);
        update(key, current => ({ ...current, startedAt: 0 }));
      }
    }
  }

  function appendRows(index: number, page: TypedQueryPage) {
    update(run.key, current => ({ ...current, results: current.results.map((r, i) => i !== index ? r : {
      ...r, rows: [...r.rows, ...page.rows], row_count: r.row_count + page.row_count,
      truncated: page.truncated, cut_by: page.cut_by ?? null,
      caveats: Array.from(new Set([...(r.caveats ?? []), ...(page.caveats ?? [])])),
    }) }));
  }

  function appendResult(result: TypedQueryResult) {
    const readAt = new Date().toISOString();
    update(run.key, current => ({
      ...current, results: [...current.results, result], index: current.results.length,
      readAt: [...current.readAt, readAt],
    }));
  }

  return {
    run, execute, closeRun, appendResult, appendRows,
    cancel: () => controllers.current.get(tab)?.abort(),
    setResultIdx: (index: number) => update(run.key, current => ({ ...current, index })),
  };
}
