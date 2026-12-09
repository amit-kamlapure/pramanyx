/**
 * The Data Canvas a past run opens in: the one it was asked in, and no other.
 *
 * A run asked outside any canvas (Home, the Ask panel, the coworker, a schedule) carries no canvas. It used to open
 * inside the first canvas that shared its connection — an unrelated canvas, under that canvas's name and scope (the
 * 2026-12-08 audit). It now opens as its own conversation; null says so.
 */
export function runCanvas<C extends { id: string }>(canvases: C[], canvasId?: string | null): C | null {
  if (!canvasId) return null;
  return canvases.find(c => c.id === canvasId) ?? null;
}
