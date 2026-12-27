import { fastApiError } from "@/lib/api";
import { getApiBase } from "@/lib/config";
import { useEffect, useState } from "react";

export async function read<T>(path: string, signal?: AbortSignal, body?: unknown): Promise<T> {
  const res = await fetch(getApiBase() + path, {
    signal,
    cache: "no-store",
    ...(body === undefined
      ? {}
      : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  });
  const data = await res.json().catch(() => null);
  if (!res.ok || data == null)
    throw new Error(data?.detail?.why || fastApiError(data || {}, "Unavailable (" + res.status + ")"));
  return data;
}

export function useRead<T>(path: string) {
  const [result, set] = useState<{ key: string; data?: T; error?: string }>({ key: "" });
  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    read<T>(path, controller.signal)
      .then((data) => set({ key: path, data }))
      .catch((e) => {
        if (!controller.signal.aborted) set({ key: path, error: e.message });
      });
    return () => controller.abort();
  }, [path]);
  return result.key === path ? result : { key: path };
}
export type Ask = (question: string, connection: string) => void;
export type Receipt = {
  id: string;
  surface: string;
  question: string;
  connection: string;
  schema?: string;
  time: string;
  metric?: string;
  version?: number;
  value?: string | null;
  unit?: string;
  sql?: string;
  plan_id?: string;
  plan_verified?: boolean;
  matching_peers?: Receipt["peers"];
  source_version?: string;
  grouped?: boolean;
  reproduction?: string;
  peers?: (Receipt & { verdict: "equal" | "different" | "unverified"; same_plan: boolean })[];
  definition_digest?: string;
  tables?: string[];
  filters?: unknown[];
  cut?: Record<string, unknown>;
  links?: unknown[];
  measure?: string;
};
export type Page = { items: Receipt[]; next: number | null };

export function appliedScope(answer: Receipt): string[] {
  const lines: string[] = [];
  for (const [key, value] of Object.entries(answer.cut || {})) {
    if (key === "filters" && Array.isArray(value)) {
      for (const f of value) {
        lines.push(
          "Filter · " +
            (f?.path && f.op && f.value !== undefined
              ? [f.path, f.op, JSON.stringify(f.value)].join(" ")
              : JSON.stringify(f)),
        );
      }
    } else if (key !== "limit") {
      lines.push(
        (key === "end" ? "End (exclusive)" : key) +
          " · " +
          (typeof value === "string" ? value : JSON.stringify(value)),
      );
    }
  }
  return lines;
}
