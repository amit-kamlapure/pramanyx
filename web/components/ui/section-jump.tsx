"use client";

import { DropdownMenu } from "@radix-ui/themes";
import { useRef, useState } from "react";
import { Button } from "./button";
import { Icon } from "./icon";
import { withUniqueKeys } from "@/lib/listKeys";

/** Use the current headings so workspace overrides and admin-only sections
 * never leave disabled or stale destinations in the navigation. */
function sectionName(target: HTMLElement) {
  return target.getAttribute("aria-label") || target.textContent?.trim() || "";
}

export function SectionJump() {
  const trigger = useRef<HTMLButtonElement>(null);
  const destination = useRef<HTMLElement | null>(null);
  const [sections, setSections] = useState<HTMLElement[]>([]);
  return (
    <DropdownMenu.Root modal={false} onOpenChange={open => {
      if (!open) return;
      const body = trigger.current?.closest("[data-settings-body], .aug-record-body, [data-ops-sections]");
      const selector = body?.hasAttribute("data-ops-sections")
        ? ":scope > section[aria-label], :scope > div > section[aria-label]"
        : "h2, summary[data-jump]";
      const headings = body?.querySelectorAll<HTMLElement>(selector);
      setSections(Array.from(headings ?? []).filter(h => !h.closest("[hidden], details:not([open]) > :not(summary)") && sectionName(h)));
    }}>
      <DropdownMenu.Trigger>
        <Button ref={trigger} variant="outline" size="xs">Jump to section <Icon name="chevd" size={12} /></Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content size="2" align="end" onCloseAutoFocus={event => {
        const target = destination.current;
        destination.current = null;
        if (!target?.isConnected) return;
        event.preventDefault();
        requestAnimationFrame(() => {
          if (target.tagName !== "SUMMARY") target.tabIndex = -1;
          target.focus({ preventScroll: true });
          target.scrollIntoView?.({ block: "start", behavior: "instant" });
        });
      }}>
        {withUniqueKeys(sections, sectionName).map(([key, h]) => (
          <DropdownMenu.Item key={key} onSelect={() => { destination.current = h; }}>{sectionName(h)}</DropdownMenu.Item>
        ))}
      </DropdownMenu.Content>
    </DropdownMenu.Root>
  );
}
