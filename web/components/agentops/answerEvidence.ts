import { readStoredRun } from "@/lib/api";

type Grid = {
  finding_id?: string;
  columns?: string[]; rows?: unknown[][]; row_count?: number; truncated?: boolean; error?: string;
};
type Report = Grid & { exhibits?: { finding_id: string }[]; phases?: { findings?: Grid[] }[] };
type Evidence = { tables: string[]; cells: number };

/** Compare the actual stored results. Preserve all labels, units in column names,
 * values, nulls and duplicates. A preview can never prove a match. */
export async function evidence(id: string | null): Promise<Evidence> {
  if (!id) throw new Error("No saved answer");
  const { body, status } = await readStoredRun(id);
  const report = body?.report as Report | undefined;
  if (!report) throw new Error(`Answer unavailable (${status})`);
  const findings = (report.phases ?? []).flatMap(p => p.findings ?? []);
  const cited = new Set((report.exhibits ?? []).map(x => x.finding_id));
  const grids = cited.size ? findings.filter(f => f.finding_id && cited.has(f.finding_id)) : [report, ...findings];
  if (cited.size && new Set(grids.map(g => g.finding_id)).size !== cited.size) throw new Error("Missing cited result");
  const tables: string[] = [];
  let cells = 0;
  for (const g of grids) {
    if (g.truncated || g.error || (g.row_count != null && g.row_count > (g.rows?.length ?? 0))) {
      throw new Error("Incomplete result");
    }
    if (!g.columns?.length || !g.rows?.length) continue;
    const width = g.columns.length;
    if (g.rows.some(row => !Array.isArray(row) || row.length !== width)) throw new Error("Incomplete row");
    tables.push(JSON.stringify([g.columns, g.rows.map(row => JSON.stringify(row)).sort()]));
    cells += width * g.rows.length;
  }
  if (!cells) throw new Error("No result rows");
  return { tables: tables.sort(), cells };
}
