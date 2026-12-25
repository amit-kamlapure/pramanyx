type Plan = { id: string; label: string; dataset: string; version: number; unit: string };
export type Spec = { plan: string; samples: number; seconds: number; retries: number; request_id: string;
  read_limit?: number; limit_micros?: number };
type Sample = { at: number; attempt: number; value: string };
type Worker = { id: string; seen: number; until: number | null; running: boolean };
export type Command = "pause" | "takeover" | "resume" | "step" | "handoff" | "stop" | "revoke";
type Grant = {
  action: string; recipient: string; evidence: string; reads: number; read_limit: number;
  spent_micros: number; limit_micros: number | null; revoked: boolean;
};
type Transition = { actor?: string | null; at: number; attempt: number; worker: string | null; status: string; message: string };
export type Job = {
  id: string; spec: Spec; status: string; charged: number; created: number; attempt: number;
  due: number | null; deadline: number | null; worker: string | null; heartbeat: number | null;
  revision: number; retried: number; single: boolean; grant: Grant | null;
  samples: Sample[]; events: Transition[]; withheld: boolean;
};
export type Board = {
  local_workers: number | null;
  workers: Worker[]; can_drain: boolean; maintenance_seconds: number;
  unit_micros: number; daily_cents: number; daily_reads: number;
  online: number; shared: boolean; now: number; used: number; hourly: number;
  lease: number; heartbeat: number; interval: number; plans: Plan[]; jobs: Job[];
};

export class WorkerRequestError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

export async function request<T>(url: string, body?: object, signal?: AbortSignal): Promise<T> {
  const response = await fetch(url, {
    cache: "no-store", signal,
    ...(body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  });
  if (!response.ok) {
    if (response.status === 401) throw new WorkerRequestError(401, "Sign in to view metric checks.");
    const detail = (await response.json().catch(() => null))?.detail;
    throw new WorkerRequestError(response.status, typeof detail === "string" ? detail : response.status === 403
      ? "Metric checks require personal read, run and write access."
      : "Could not confirm the request. Refresh to check its status.");
  }
  return response.json();
}
