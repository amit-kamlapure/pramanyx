"use client";

import { useContext, useEffect, useLayoutEffect, useRef, useState } from "react";
import { DiscoverPage } from "@/components/discover/DiscoverPage";
import { DiscoverHost, DiscoverPositionContext, useDiscoverHost } from "@/components/discover/host";
import { itemOpened } from "@/components/ontology/AreaDrill";
import { OpenedPage } from "@/components/ontology/OpenedPages";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { openInApp } from "@/lib/addressOnce";
import { askAbout } from "@/lib/askSubject";
import { askSubjectOf, type DiscoverItem } from "@/lib/discover";
import { useExperience } from "@/lib/profiles";
import { useSearchVisibility } from "@/lib/searchVisibility";
import styles from "./Discovery.module.css";

type Props = {
  conn: string;
  connections: { id: string; name: string }[];
  openId?: string | null;
  onOpenArea?: (id: string | null) => void;
  onName?: (name: string | null) => void;
  onChat?: (agent?: string, connection?: string, question?: string) => void;
};

export function Discovery(props: Props) {
  const access = useSearchVisibility();
  return <Session key={access.key} {...props} />;
}

function Session({ conn, connections, onChat, openId, onOpenArea, onName }: Props) {
  const parent = useDiscoverHost();
  const { allows, workspace } = useExperience();
  const access = useSearchVisibility();
  const position = useContext(DiscoverPositionContext);
  const initial = position?.initial;
  const [query, setQuery] = useState(initial?.query ?? "");
  useEffect(() => { position?.changed({ query }); }, [position, query]);
  const [area, open] = useState<string | null>(openId ?? null);
  const [name, setName] = useState<string | null>(null);
  const [detail, show] = useState<{ item: DiscoverItem; label?: string }>();
  const [expanded, expand] = useState(false);
  const [address, setAddress] = useState(openId);
  if (openId !== address) {
    setAddress(openId);
    open(openId ?? null);
    show(undefined);
    expand(false);
  }
  useEffect(() => { onName?.(name); }, [name, onName]);
  const previous = useRef<HTMLElement | null>(null);
  const surface = useRef<HTMLDivElement>(null);
  const [narrow, setNarrow] = useState(false);
  useLayoutEffect(() => {
    const el = surface.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => setNarrow(entry.contentRect.width <= 790));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  const panel = useRef<HTMLElement>(null);
  const close = () => {
    show(undefined);
    expand(false);
    const trigger = previous.current;
    requestAnimationFrame(() => {
      if (!trigger?.isConnected || !trigger.offsetWidth) return;
      trigger.focus({ preventScroll: true });
      trigger.scrollIntoView({ block: "nearest" });
    });
  };
  const ask = !access.chat ? undefined : onChat
    ? (item: DiscoverItem) => onChat(undefined, item.connection_id || conn, "Explain " + item.name + " and show the evidence.")
    : parent?.ask;
  const doors = { open: parent?.open ?? openInApp, ask, platform: !onChat && !parent };
  const browse = (id: string | null) => {
    close();
    open(id);
    onOpenArea?.(id);
  };
  const selected = detail && access.item(detail.item) ? detail.item : undefined;
  const opened = selected && itemOpened(selected);
  const subject = selected && doors.platform && access.chat ? askSubjectOf(selected) : null;
  if (!allows("discover")) return null;
  return (
    <div ref={surface} className={styles.surface} onKeyDown={e => {
      if (selected && e.key === "Escape" && !e.defaultPrevented) close();
    }}>
      <DiscoverHost.Provider value={{ ...doors, selected, inspect: (item, label) => {
        previous.current = document.activeElement as HTMLElement;
        show({ item, label: label || (item.area === area ? name || undefined : undefined) });
        requestAnimationFrame(() => {
          previous.current?.scrollIntoView({ block: "nearest" });
          panel.current?.focus({ preventScroll: true });
        });
      } }}>
        <div className={styles.results} inert={!!selected && (expanded || narrow)}>
          <DiscoverPage ready
              defaultConnection={onChat ? conn : ""} initialQuery={initial?.query}
              onQuery={position ? setQuery : undefined} openId={area} onOpenArea={browse} onName={setName} onAddress={browse}
              connections={connections} workspaceId={workspace} />
        </div>
        {selected && opened && <aside ref={panel} tabIndex={-1} aria-label="Browse details" data-expanded={expanded}
          className={styles.inspector}>
          <div className={styles.actions}>
            <Button size="xs" variant="ghost" onClick={close}>Back to results</Button>
            {ask && <Button size="xs" variant="ghost" onClick={() => ask(selected)}>Ask Coworker</Button>}
            {subject && <Button size="xs" variant="ghost" onClick={() => askAbout(subject)}>Ask about it</Button>}
            <Button size="icon-xs" variant="ghost" aria-label={expanded ? "Show results" : "Expand details"}
              onClick={() => expand(!expanded)}><Icon name="expand" size={15} /></Button>
          </div>
          <div key={opened.key} className={styles.detail}>
            <OpenedPage o={opened} ctx={{ connections, areas: detail?.label ? [{ id: selected.area, name: detail.label }] : [] }} />
          </div>
        </aside>}
      </DiscoverHost.Provider>
    </div>
  );
}
