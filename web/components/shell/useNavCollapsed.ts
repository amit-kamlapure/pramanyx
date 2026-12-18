import { useCallback, useEffect, useSyncExternalStore } from "react";

import { isNavCollapsed, setNavCollapsed } from "@/lib/navCollapse";

// Phones use a temporary drawer. Never overwrite the user's desktop rail preference.
const narrow = () => window.matchMedia?.("(max-width: 760px)");
function folded() {
  return narrow()?.matches ? !document.documentElement.hasAttribute("data-mobile-nav") : isNavCollapsed();
}

function subscribe(onChange: () => void) {
  const watcher = new MutationObserver(onChange);
  watcher.observe(document.documentElement, { attributes: true, attributeFilter: ["data-nav", "data-mobile-nav"] });
  const media = narrow();
  media?.addEventListener("change", onChange);
  return () => {
    watcher.disconnect();
    media?.removeEventListener("change", onChange);
  };
}

/**
 * The rail's collapsed state (lib/navCollapse.ts) and its toggle. ⌘\ or Ctrl+\ toggles it too —
 * except while focus is in a field or an editor, whose keys it must not take.
 */
export function useNavCollapsed(): [collapsed: boolean, toggle: () => void] {
  const collapsed = useNavCollapsedState();
  const toggle = useCallback(() => {
    if (narrow()?.matches) document.documentElement.toggleAttribute("data-mobile-nav");
    else setNavCollapsed(!isNavCollapsed());
  }, []);
  useEffect(() => {
    const media = narrow();
    const close = () => document.documentElement.removeAttribute("data-mobile-nav");
    const dismiss = (event: Event) => {
      if (!document.documentElement.hasAttribute("data-mobile-nav")) return;
      if (event instanceof KeyboardEvent) {
        if (event.key === "Escape") {
          close();
          document.querySelector<HTMLElement>(".aug-nav-toggle")?.focus();
        }
        return;
      }
      const target = event.target;
      if (!(target instanceof Element) || target.closest(".aug-nav-toggle")) return;
      if (!target.closest(".aug-sidebar") || target.closest(".aug-nav-item")) close();
    };
    media?.addEventListener("change", close);
    document.addEventListener("click", dismiss, true);
    document.addEventListener("keydown", dismiss);
    return () => {
      close();
      media?.removeEventListener("change", close);
      document.removeEventListener("click", dismiss, true);
      document.removeEventListener("keydown", dismiss);
    };
  }, []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey) || e.key !== "\\") return;
      const target = e.target as HTMLElement | null;
      if (target && (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName ?? ""))) return;
      e.preventDefault();
      toggle();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [toggle]);
  return [collapsed, toggle];
}

/** The rail's collapsed state, read only — for the rail itself. The toggle and its ⌘\ live with the one control that
 *  owns them (the top bar's, 2026-11-10): two keyboard listeners would toggle twice and cancel out. */
export function useNavCollapsedState(): boolean {
  return useSyncExternalStore(subscribe, folded, () => false);
}
