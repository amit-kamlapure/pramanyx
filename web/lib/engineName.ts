/**
 * The engine a connection's data sits in, as the status strip says it (audit R11, 2026-12-10). The connector
 * declaration's `label` is the card a person picks to ADD data, and for an upload it is an action — the strip read
 * "Workspace · Create or modify table". A connection whose declaration is not an engine (a file upload) or has none (the
 * Sheets mirror, the ops store) is named by the engine its SQL runs on.
 */
import { CONNECTORS } from "@/lib/connectors.gen";

export function engineName(conn: { conn_type: string; dialect?: string | null }): string {
  const decl = CONNECTORS[conn.conn_type];
  if (decl && decl.category !== "file") return decl.label;
  const dialect = conn.dialect || decl?.dialect || "";
  const engine = dialect ? CONNECTORS[dialect] : undefined;
  return engine && engine.category !== "file" ? engine.label : dialect || conn.conn_type;
}
