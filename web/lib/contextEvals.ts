/**
 * The context-layer evals' reads and writes (`pramanyx/evals/context_layer.py`; the Atlas plan's §7.9, decision 3):
 * cases drawn from a connection's published Definitions, approved metrics, trusted queries and corrected answers; a run
 * that answers them through the real answer path (model calls — a person's click); each case reached or not, and why.
 */
import { fastApiError } from "@/lib/api";
import { getApiBase } from "@/lib/config";

export type ContextSource = "definition" | "metric" | "trusted_query" | "corrected";

export interface ContextCase {
  id: string; question: string; source: ContextSource; name: string; ref: string;
  result: { passed: boolean; why: string } | null;
}

export interface ContextRun { id: string; status: string; started_at: string; finished_at: string | null;
  summary: { cases?: number; passed?: number; error?: string } | null }

export interface ContextEvals {
  suite: { id: string; name: string } | null;
  cases: ContextCase[];
  by_source: Record<ContextSource, number>;
  run: ContextRun | null;
}

export const CONTEXT_SOURCE_WORDS: Record<ContextSource, string> = {
  definition: "Published Definition", metric: "Approved metric", trusted_query: "Trusted query", corrected: "Corrected answer",
};

async function answer<T>(res: Response, what: string): Promise<T> {
  if (!res.ok) throw new Error(fastApiError(await res.json().catch(() => ({})), `${what} failed (${res.status})`));
  return res.json();
}

export async function readContextEvals(connectionId: string): Promise<ContextEvals> {
  return answer(await fetch(`${getApiBase()}/evals/context?connection_id=${encodeURIComponent(connectionId)}`), "Reading the context evals");
}

export async function drawContextCases(connectionId: string): Promise<{ cases: number; by_source: Record<ContextSource, number>; unread: string[] }> {
  return answer(await fetch(`${getApiBase()}/evals/context/${encodeURIComponent(connectionId)}/cases`, { method: "POST" }), "Drawing the cases");
}

export async function runContextEvals(connectionId: string, limit: number): Promise<{ run_id: string }> {
  return answer(await fetch(`${getApiBase()}/evals/context/${encodeURIComponent(connectionId)}/run`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ limit }),
  }), "Starting the run");
}

/** The metric engine's measurement: the connection's golden metric-by-dimension questions, each answered once through
 *  the answer path and graded on its reference. The engine itself is always on (2026-11-30); nothing here switches it. */
export interface MetricBarRow { id: string; question: string; passed: boolean; why: string }
export interface MetricBarVerdict { connection: string; cases: number; passed: number; at: string; rows: MetricBarRow[] }
export interface MetricBar {
  connection: string; questions: { id: string; question: string }[]; verdict: MetricBarVerdict | null; running: boolean;
}

/** A measurement kept before 2026-11-30 answered each question twice, without the engine and with it: read as the
 *  answers with it, which is what the engine is now. */
type KeptVerdict = Partial<Omit<MetricBarVerdict, "rows">> & {
  with_tool?: number; rows?: (Partial<MetricBarRow> & { with?: { passed: boolean; why: string } })[];
};
function asMeasured(v: KeptVerdict | null | undefined): MetricBarVerdict | null {
  if (!v) return null;
  const rows = (v.rows ?? []).map((r) => ({ id: String(r.id ?? ""), question: String(r.question ?? ""),
    passed: !!(r.passed ?? r.with?.passed), why: String(r.why ?? r.with?.why ?? "") }));
  return { connection: String(v.connection ?? ""), cases: Number(v.cases ?? rows.length),
    passed: Number(v.passed ?? v.with_tool ?? rows.filter((r) => r.passed).length), at: String(v.at ?? ""), rows };
}

export async function readMetricBar(connectionId: string): Promise<MetricBar> {
  const bar: Partial<MetricBar> & { verdict?: KeptVerdict | null } = await answer(await fetch(`${getApiBase()}/evals/metric-bar?connection_id=${encodeURIComponent(connectionId)}`), "Reading the metric engine's measurement");
  return { connection: connectionId, running: !!bar.running, questions: bar.questions ?? [], verdict: asMeasured(bar.verdict) };
}

export async function runMetricBar(connectionId: string, limit = 30): Promise<{ started: boolean; questions: number }> {
  return answer(await fetch(`${getApiBase()}/evals/metric-bar/${encodeURIComponent(connectionId)}/run`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ limit }),
  }), "Starting the measurement");
}

