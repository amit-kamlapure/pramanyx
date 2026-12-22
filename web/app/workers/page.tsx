import { redirect } from "next/navigation";

// Preserve existing bookmarks. The main shell resolves workspace and profile access.
export default async function WorkersBookmark({ searchParams }: {
  searchParams: Promise<{ conn?: string }>;
}) {
  const { conn } = await searchParams;
  const params = new URLSearchParams({ tab: "workers" });
  if (typeof conn === "string" && conn) params.set("conn", conn);
  redirect("/?" + params.toString());
}
