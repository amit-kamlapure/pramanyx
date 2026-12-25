import { redirect } from "next/navigation";

// Preserve existing bookmarks. The main shell resolves workspace and profile access.
export default async function WorkersBookmark({ searchParams }: {
  searchParams: Promise<{ conn?: string; id?: string }>;
}) {
  const { conn, id } = await searchParams;
  const params = new URLSearchParams({ tab: "schedules", layer: "checks" });
  if (typeof conn === "string" && conn) params.set("conn", conn);
  if (typeof id === "string" && id) params.set("id", id);
  redirect("/?" + params.toString());
}
