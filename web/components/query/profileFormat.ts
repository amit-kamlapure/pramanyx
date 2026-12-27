import { formatFileSize, formatPreciseNumber } from "@/lib/format";

export type Operator = {
  id: number; parents?: number[]; parent: number | null; name: string; ms: number; scanned: number; rows: number;
  bytes: number; peak: number | null; details: Record<string,string>;
};
export type Profile = {
  native_id?: string | null;
  outside_stages?: number | null;
  engine: string; fetch?: number; driver?: number; cache?: boolean; processed?: number; slots?: number; nodes: Operator[]; latency: number; cpu: number; peak: number;
  spill: number; scanned: number; read: number; written: number; returned: number;
};
export const duration = (n?: number | null) => n == null ? "Unavailable" : n < 0.001 && n > 0 ? "<0.001 ms" :
  formatPreciseNumber(n >= 1000 ? n/1000 : n, {maximumFractionDigits: n < 1 ? 3 : 2}) + (n >= 1000 ? " s" : " ms");
export const bytes = (n?: number | null) => n == null ? "Unavailable" : formatFileSize(n);
