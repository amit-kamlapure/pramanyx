import { fastApiError } from "@/lib/api";
import { getApiBase } from "@/lib/config";

export type Cell = { id: string; kind: "sql" | "python" | "note"; source: string };
export type Draft = { title: string; cells: Cell[] };
export type Summary = {
  id: string; title: string; revision: number; owner: string; role: "viewer" | "editor" | "owner";
  at: string; author: string; editable: boolean;
};
export type Library = { me: string; signed_in: boolean; writable: boolean; books: Summary[] };
export type Book = Summary & { viewing: number; document: Draft; grants: Record<string, "viewer" | "editor"> };
export type Revision = { revision: number; changed_at: string; changed_by: string; change_kind: string };

export class NotebookError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

export async function request<T>(conn: string, path = "", method = "GET", body?: unknown, signal?: AbortSignal): Promise<T> {
  const res = await fetch(getApiBase() + "/notebooks/" + encodeURIComponent(conn) + path, {
    method, cache: "no-store", signal,
    ...(body === undefined ? {} : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  });
  if (!res.ok) throw new NotebookError(res.status, fastApiError(await res.json().catch(() => ({})), "Notebook unavailable."));
  return res.json();
}

export const cell = (kind: Cell["kind"], source = ""): Cell => ({
  id: Array.from(crypto.getRandomValues(new Uint32Array(4)), n => n.toString(16).padStart(8, "0")).join(""), kind, source,
});

export const person = (name: string) => name.replace(/^(user|local):/, "");
export const message = (e: unknown) => e instanceof Error ? e.message : "Could not complete this request.";
