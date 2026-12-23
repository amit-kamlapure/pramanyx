import { getActiveWorkspace } from "./workspace";
import { fastApiError } from "./api";
import { getApiBase } from "./config";
import { AREA_CHANGED_EVENT, forgetDiscoverReads } from "./discover";

export type PageAttachment = {name: string; id?: string; url?: string; size?: number; content?: string};
export type PageDetail = Record<string, string>;

export interface Page {
  id: string;
  kind: "folder" | "page";
  title: string;
  parent_id: string;
  domain: string;
  owner: string;
  synonyms: string[];
  description: string;
  body: string;
  editor_doc?: string;
  related_names?: string[];
  related: {kind:string; id:string; citation?: string}[];
  related_details?: PageDetail[];
  attachments?: PageAttachment[];
  sources: string[];
  state: "draft" | "published";
  revision: number;
  updated_at: string;
  can_edit?: boolean;
  published?: Page | null;
}
export type Library = {pages: Page[]; me: string; can_write: boolean};
export type PageInput = Omit<Page, "id" | "updated_at" | "revision"> & Partial<Page>;
export const PAGES_CHANGED = "pramanyx:pages-changed";

async function request<T>(connection: string, suffix = "", init?: RequestInit): Promise<T> {
  const ws = getActiveWorkspace();
  if (ws) suffix += (suffix.includes("?") ? "&" : "?") + "workspace_id=" + encodeURIComponent(ws);
  const response = await fetch(getApiBase() + "/pages/" + encodeURIComponent(connection) + suffix,
    { cache: "no-store", ...init });
  const result = await response.json().catch(() => null);
  if (!response.ok) throw new Error(fastApiError(result ?? {}, "Could not access pages (" + response.status + ")"));
  if (init?.method) {
    forgetDiscoverReads();
    window.dispatchEvent(new CustomEvent(PAGES_CHANGED, {detail: connection}));
    window.dispatchEvent(new CustomEvent(AREA_CHANGED_EVENT));
  }
  return result;
}

export const readPages = (connection: string) => request<Library>(connection);
export function savePage(connection: string, input: PageInput) {
  const {id, kind, title, parent_id, domain, owner, synonyms, description, body, related, sources, state, revision} = input;
  return request<Page>(connection, id ? "/" + encodeURIComponent(id) : "", {
    method: id ? "PUT" : "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({editor_doc: input.editor_doc, attachments: input.attachments, kind, title, parent_id, domain, owner, synonyms, description, body, related, sources, state, revision}),
  });
}
export function removePage(connection: string, page: Page) {
  return request<void>(connection, "/" + encodeURIComponent(page.id) + "?revision=" + page.revision, {method:"DELETE"});
}

// Follow only visible parents and terminate safely even with stale or malformed records.
export function lineage(index: Map<string, Page>, id: string): Page[] {
  const path: Page[] = [];
  const seen = new Set<string>();
  let at = index.get(id);
  while (at && !seen.has(at.id)) {
    seen.add(at.id);
    path.unshift(at);
    at = index.get(at.parent_id);
  }
  return path;
}

export async function downloadAttachment(connection: string, page: Page, file: PageAttachment) {
  if (!file.id) return;
  const params = new URLSearchParams({revision: String(page.revision)});
  const workspace = getActiveWorkspace();
  if (workspace) params.set("workspace_id", workspace);
  const path = [connection, page.id, "files", file.id].map(encodeURIComponent).join("/");
  const response = await fetch(getApiBase() + "/pages/" + path + "?" + params, {cache:"no-store"});
  if (!response.ok) throw new Error("File unavailable for this revision. Reopen the page and try again.");
  const link = document.createElement("a");
  link.href = URL.createObjectURL(await response.blob());
  link.download = file.name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 30000);
}
