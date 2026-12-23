import { useLayoutEffect, useRef, type RefObject } from "react";

// Bridge the packed and branched layouts by business ID. Measure only when navigating,
// never during a drag or an animation frame. Interrupted moves start where the disc is.
export function useMapMotion(canvas: RefObject<HTMLElement | null>, picked: string | null) {
  const previous = useRef(new Map<string, DOMRect>());
  useLayoutEffect(() => {
    const old = previous.current;
    previous.current = new Map();
    if (!old.size || !canvas.current || !canAnimate()) return;
    for (const node of canvas.current.querySelectorAll<HTMLElement>("[data-area-id]")) {
      const from = old.get(node.dataset.areaId!);
      if (!from?.width) continue;
      const to = node.getBoundingClientRect();
      if (!to.width) continue;
      const dx = from.x - to.x + (from.width - to.width) / 2;
      const dy = from.y - to.y + (from.height - to.height) / 2;
      node.animate([
        { transform: `translate(${dx}px, ${dy}px) scale(${from.width / to.width})` },
        { transform: "none" },
      ], { duration: 320, easing: "cubic-bezier(.2,.8,.2,1)" });
    }
  }, [canvas, picked]);
  return () => {
    previous.current.clear();
    if (!canvas.current || !canAnimate()) return;
    for (const node of canvas.current.querySelectorAll<HTMLElement>("[data-area-id]")) {
      previous.current.set(node.dataset.areaId!, node.getBoundingClientRect());
    }
  };
}

function canAnimate() {
  return typeof Element.prototype.animate === "function" && !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

export function usePanelMotion(step: string, depth: number, enabled: boolean) {
  const ref = useRef<HTMLDivElement>(null);
  const last = useRef(depth);
  useLayoutEffect(() => {
    const el = ref.current;
    const direction = depth < last.current ? -1 : 1;
    last.current = depth;
    if (!enabled || !el || !canAnimate()) return;
    const animation = el.animate([
      { opacity: 0.45, transform: `translateX(${direction * 20}px)` },
      { opacity: 1, transform: "none" },
    ], { duration: 210, easing: "ease-out" });
    return () => animation.cancel();
  }, [depth, step, enabled]);
  return ref;
}
