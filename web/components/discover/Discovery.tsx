"use client";

import { useContext, useEffect, useLayoutEffect, useRef, useState } from "react";
import { DiscoverPage } from "@/components/discover/DiscoverPage";
import { DiscoverHost, DiscoverPositionContext, useDiscoverHost } from "@/components/discover/host";
import { AreaMap } from "@/components/ontology/AreaMap";
import { itemOpened } from "@/components/ontology/AreaDrill";
import { OpenedPage } from "@/components/ontology/OpenedPages";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { openInApp } from "@/lib/addressOnce";
import { askAbout } from "@/lib/askSubject";
import { askSubjectOf, type DiscoverItem } from "@/lib/discover";
import { LayerVisibleContext } from "@/lib/useVisiblePoll";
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

// Mount each view on first use. Both keep their scroll position, filters and selection
// until the workspace or profile changes, or the reader explicitly follows a link.
function Session({ conn, connections, onChat, openId, onOpenArea, onName }: Props) {
  const parent = useDiscoverHost();
  const visible = useContext(LayerVisibleContext);
  const { allows, workspace } = useExperience();
  const access = useSearchVisibility();
  const tabs = (["Ontology", "Browse"] as const).filter(t => allows(t === "Ontology" ? "ontology" : "discover"));
  const position = useContext(DiscoverPositionContext);
  const initial = position?.initial;
  const [query, setQuery] = useState(initial?.query ?? "");
  const [current, choose] = useState<typeof tabs[number]>(
    (openId || initial?.tab === "Browse") && allows("discover") ? "Browse" : tabs[0]);
  useEffect(() => { position?.changed({ tab: current, query }); }, [position, current, query]);
  const [visited, visit] = useState([current]);
  const [area, open] = useState<string | null>(openId ?? null);
  const [target, focusArea] = useState<{ id: string }>();
  const [name, setName] = useState<string | null>(null);
  const [detail, show] = useState<{ item: DiscoverItem; label?: string }>();
  const [expanded, expand] = useState(false);
  // Follow the platform's area links, including history navigation. A switch to
  // Ontology clears the URL's id but leaves the reader's last Browse page intact.
  const [address, setAddress] = useState(openId);
  if (openId !== address) {
    setAddress(openId);
    if (openId || current === "Browse") {
      choose("Browse");
      open(openId ?? null);
      show(undefined);
      expand(false);
    }
  }
  useEffect(() => { onName?.(current === "Browse" ? name : null); }, [current, name, onName]);
  const previous = useRef<HTMLElement | null>(null);
  const surface = useRef<HTMLDivElement>(null);
  const [narrow, setNarrow] = useState(false);
  useLayoutEffect(() => {
    const el = surface.current;
    if (current !== "Browse" || !el || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => setNarrow(entry.contentRect.width <= 790));
    observer.observe(el);
    return () => observer.disconnect();
  }, [current]);
  const panel = useRef<HTMLElement>(null);
  const switchTo = (tab: typeof current, id = area) => {
    onOpenArea?.(tab === "Browse" ? id : null);
    if (!visited.includes(tab)) visit([...visited, tab]);
    choose(tab);
  };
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
    switchTo("Browse", id);
  };
  const selected = detail && access.item(detail.item) ? detail.item : undefined;
  const opened = selected && itemOpened(selected);
  const subject = selected && doors.platform && access.chat ? askSubjectOf(selected) : null;
  const onMap = selected?.area || area;
  return <>
    <div className={styles.switcher} role="group" aria-label="Discover">
      {tabs.map(tab => <Button key={tab} variant="ghost" size="sm" aria-pressed={current === tab}
        onClick={() => switchTo(tab)}>{tab}</Button>)}
      {current === "Browse" && onMap && allows("ontology") &&
        <Button size="xs" variant="ghost" onClick={() => { focusArea({ id: onMap }); switchTo("Ontology"); }}>
          View on map
        </Button>}
    </div>
    <DiscoverHost.Provider value={doors}>
      {allows("ontology") && visited.includes("Ontology") && <div hidden={current !== "Ontology"} className={styles.surface}>
        <LayerVisibleContext.Provider value={visible && current === "Ontology"}>
          <AreaMap inlineInspector connectionId={conn} target={target}
            onBrowse={allows("discover") ? browse : undefined}
            ask={access.chat && onChat ? (question, connection) => onChat(undefined, connection, question) : undefined} />
        </LayerVisibleContext.Provider>
      </div>}
    </DiscoverHost.Provider>
    {/* The platform also listens here for global search and editor links. */}
    {allows("discover") && (onOpenArea || visited.includes("Browse")) &&
      <div ref={surface} hidden={current !== "Browse"} className={styles.surface} onKeyDown={e => {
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
            <LayerVisibleContext.Provider value={visible && current === "Browse"}>
              <DiscoverPage ready={visited.includes("Browse") || current === "Browse"}
                defaultConnection={onChat ? conn : ""} initialQuery={initial?.query}
                onQuery={position ? setQuery : undefined} openId={area} onOpenArea={browse} onName={setName} onAddress={browse}
                connections={connections} workspaceId={workspace} />
            </LayerVisibleContext.Provider>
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
      </div>}
  </>;
}
