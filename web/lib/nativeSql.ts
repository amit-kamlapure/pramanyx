import { getApiBase } from "@/lib/config";

export interface NativeSql {
  sql: string;
  dialect: string | null;
  translated: boolean;
  /** Said when the statement could not be put in the engine's dialect and goes as written. */
  note: string;
}

/**
 * A statement written in DuckDB's dialect — the platform's own, which the Query Builder's Visual mode writes — as the
 * connection runs it (`POST /connections/{id}/native-sql`, the same translation every platform read goes through).
 * On BigQuery `FROM "orders"` is a string literal and `DATE_TRUNC('month', x)` is not its spelling; this is what puts
 * the built statement in the engine's own words (audit 2026-12-08, R7a). Nothing runs.
 */
export async function nativeSqlFor(connId: string, sql: string): Promise<NativeSql> {
  const res = await fetch(`${getApiBase()}/connections/${encodeURIComponent(connId)}/native-sql`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ sql }),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}
