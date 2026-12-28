import { getApiBase } from "@/lib/config";
export type Item = {
  id: string;
  revision: number;
  start: string;
  end: string;
  readable: boolean;
  saved_query?: string;
  dashboard?: { title: string; metric: string; start: string; end: string; as_of: string };
  labels: Record<string, string>;
  units: Record<string, string>;
  definition?: unknown;
  binding?: unknown;
  reviewer?: string;
  meaning: string;
};
export type Run = { columns: string[]; rows: unknown[][]; receipt_id?: string; caveats?: string[] };
export async function send<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch(getApiBase() + path, {
    cache: "no-store",
    ...(body
      ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }
      : {}),
  });
  const data = await response.json();
  if (!response.ok) {
    const detail = data.detail;
    throw new Error(
      typeof detail === "string"
        ? detail
        : Array.isArray(detail)
          ? detail
              .slice(0, 4)
              .map((e) => e.loc.join(".") + " — " + e.msg)
              .join(" · ")
          : "Unable to check the selected connection.",
    );
  }
  return data;
}
