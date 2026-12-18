"use client";

import { useCallback, useState } from "react";
import { createPortal } from "react-dom";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import styles from "./CanvasChatDock.module.css";

/** The composer is a sibling of the transcript. Mount one disclosure in its
 * Quick answers header per active Canvas conversation, leaving the landing
 * page and the existing panel's query, filter and answer state intact. */
export function CanvasChatDock() {
  const [header, setHeader] = useState<Element | null>(null);
  const [open, setOpen] = useState(false);
  const connect = useCallback((marker: HTMLSpanElement | null) => {
    if (!marker) return;
    const transcript = marker.closest(".overflow-y-auto");
    if (!transcript || transcript.querySelector("[data-canvas-dock]") !== marker) return;
    const column = transcript.parentElement;
    const composer = column?.lastElementChild?.lastElementChild;
    if (!column || !composer?.querySelector('textarea[aria-label="Your question"]')) return;

    // A scope change can replace the entire Quick answers section. Watch
    // only the composer's immediate children, never the streaming transcript.
    const connectPanel = () => {
      const panel = composer.querySelector(':scope > section[aria-label="Quick answers"]');
      if (panel) column.classList.add(styles.column);
      setHeader(panel?.firstElementChild ?? null);
    };
    connectPanel();
    const observer = new MutationObserver(connectPanel);
    observer.observe(composer, { childList: true });
    return () => {
      observer.disconnect();
      column.classList.remove(styles.column);
    };
  }, []);

  return (
    <>
      <span hidden ref={connect} data-canvas-dock="" />
      {header && createPortal(
        <Button type="button" variant="outline" className={styles.toggle}
          aria-expanded={open} onClick={() => setOpen(value => !value)}>
          <Icon name={open ? "chevu" : "chevd"} /> Quick answers
        </Button>,
        header,
      )}
    </>
  );
}
