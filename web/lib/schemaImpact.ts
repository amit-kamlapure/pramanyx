import { getApiBase } from "@/lib/config";

export type ImpactConsumer = {
  id: string;
  kind: string;
  name: string;
  level: "verified" | "inferred" | "unknown";
  reason: string;
  owner: "you" | "other" | "unknown";
  can_acknowledge: boolean;
  acknowledged_at: string | null;
};

export type ImpactReport = {
  revision: string;
  present: boolean;
  collision: boolean;
  consumers: ImpactConsumer[];
  warnings: string[];
  acknowledged: boolean;
  unresolved?: boolean;
  warning_log_failed?: boolean;
  can_record_exception?: boolean;
  exception_at?: string | null;
};

type Change = { table: string; field: string; replacement?: string };
type Review =
  | { action: "preview" }
  | { action: "acknowledge"; revision: string; consumer: string }
  | { action: "regenerate" | "exception"; revision: string };

export async function reviewSchema(conn: string, change: Change, decision: Review): Promise<ImpactReport> {
  const { action, ...fields } = decision;
  const url = getApiBase() + "/pipelines/" + encodeURIComponent(conn) + "/schema-impact/" + action;
  const response = await fetch(url, {
    method: "POST",
    cache: "no-store",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...change, ...fields }),
  });
  if (!response.ok) {
    if (response.status === 503 && action === "exception") throw new Error("Couldn’t confirm the exception. Check impact again.");
    if (response.status === 409) throw new Error("The review changed. Check impact again.");
    if (response.status === 403 || response.status === 404) {
      throw new Error("This review or action is unavailable to your account.");
    }
    throw new Error("Could not complete the review. Check the table and field names and try again.");
  }
  return response.json();
}
