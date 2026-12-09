import { getApiBase } from "@/lib/config";

/**
 * A copy of a stored card as a new card (`GET /cards/{id}`, then `POST /cards`, which gives it its own id); the new id.
 * A duplicated chart piece is given one, so a change to the copy's chart is the copy's alone (audit 2026-12-08, R7a).
 *
 * The copy is titled "… (copy)": a dashboard refuses a second card that is the same as one it shows — same title, query
 * and drawing (`dashboards/cards.same_card_key`) — and an untitled copy was refused as one. A card made from a governed
 * metric is not copied: a dashboard shows a metric once, so its duplicate goes on reading the one card, and
 * `{ shared: true }` says so.
 */
export async function copyStoredCard(cardId: string): Promise<{ id: string; shared: boolean }> {
  const base = getApiBase();
  const read = await fetch(`${base}/cards/${encodeURIComponent(cardId)}`);
  if (!read.ok) throw new Error(read.status === 404 ? "the card it shows is gone" : `HTTP ${read.status}`);
  const card = await read.json();
  if (card?.provenance?.metric) return { id: cardId, shared: true };
  const title = String(card.title || "Chart");
  const made = await fetch(`${base}/cards`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...card, id: "", created_at: "", updated_at: "", title: `${title} (copy)`.slice(0, 200) }),
  });
  if (!made.ok) throw new Error(`HTTP ${made.status}`);
  return { id: (await made.json()).id as string, shared: false };
}
