/**
 * The answer pairs' reads and writes (`pramanyx/evals/kinds.py`): every kind of question asked at the platform's doors
 * beside a plain model given only the schema, and each quick question's figure followed run to run — held, moved with
 * the data, or moved on its own. A run is many real answers (model calls), so only on a person's click.
 */
import { fastApiError } from "@/lib/api";
import { getApiBase } from "@/lib/config";

export type KindsDoor = "web" | "coworker" | "agent";
export const KINDS_DOORS: KindsDoor[] = ["web", "coworker", "agent"];
export const DOOR_WORDS: Record<string, string> = { web: "Ask panel", coworker: "Coworker", agent: "Agent door", baseline: "Plain model" };
export const KIND_WORDS: Record<string, string> = {
  open: "Open", why: "Why", figure: "Figure", breakdown: "Breakdown", check: "Check", definition: "Definition", follow_up: "Follow-up",
};

export interface KindsAnswer {
  door: string; ran: boolean; error?: string; headline: string; body?: string; duration_ms?: number; skipped?: boolean;
}

export interface KindsQuestion {
  case_id: string; kind: string; question: string;
  answers: Record<string, KindsAnswer>; baseline: KindsAnswer | null;
  follow_up?: { question: string; answers: Record<string, KindsAnswer>; baseline: KindsAnswer | null };
}

export interface KindsRun {
  id: string; status: string; started_at: string; finished_at?: string | null;
  summary?: { cases?: number; error?: string } | null;
}

export type Step = "held" | "with_data" | "moved";

export interface OverTime {
  question: string; kind: string;
  doors: Record<string, { values: { run: string; at: string; value: number }[]; steps: Step[]; held: boolean | null }>;
}

export interface KindsEvals {
  suite: { id: string } | null;
  cases: { id: string; question: string; kind: string; follow_up: string }[];
  running: boolean;
  has_case_set: boolean;
  latest: { run: KindsRun; questions: KindsQuestion[] } | null;
  over_time?: OverTime[];
}

async function answer<T>(res: Response, what: string): Promise<T> {
  if (!res.ok) throw new Error(fastApiError(await res.json().catch(() => ({})), `${what} failed (${res.status})`));
  return res.json();
}

export async function readKindsEvals(connectionId: string): Promise<KindsEvals> {
  return answer(await fetch(`${getApiBase()}/evals/kinds?connection_id=${encodeURIComponent(connectionId)}`), "Reading the answer pairs");
}

export async function writeKindsCases(connectionId: string): Promise<{ cases: number }> {
  return answer(await fetch(`${getApiBase()}/evals/kinds/${encodeURIComponent(connectionId)}/cases`, { method: "POST" }), "Writing the questions");
}

export async function runKindsEvals(connectionId: string, limit: number): Promise<{ run_id: string }> {
  return answer(await fetch(`${getApiBase()}/evals/kinds/${encodeURIComponent(connectionId)}/run`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ limit, doors: KINDS_DOORS, baseline: true }),
  }), "Starting the run");
}

/** A door's figure history in one word: held at every step, moved only with the data, or moved on its own. */
export function heldWord(steps: Step[]): Step | null {
  if (!steps.length) return null;
  if (steps.some((s) => s === "moved")) return "moved";
  return steps.every((s) => s === "held") ? "held" : "with_data";
}

export const STEP_WORDS: Record<Step, string> = { held: "Held", with_data: "Moved with the data", moved: "Moved" };

/** A figure as the page writes it: thousands separated, no trailing zeros. */
export function figureWords(v: number): string {
  return v.toLocaleString("en-US", { maximumFractionDigits: 2 });
}
