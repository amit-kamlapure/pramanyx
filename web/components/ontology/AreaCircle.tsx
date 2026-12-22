import { Tooltip as RadixTooltip } from "radix-ui";
import { useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { IconSquare } from "@/components/ui/icon-square";
import { Tooltip } from "@/components/ui/tooltip";
import { areaIcon } from "@/lib/areaIcons";
import { areaTone, tint, type Disc } from "@/lib/areaMap";
import { KINDS, KIND_WORDS, type DiscoverArea } from "@/lib/discover";
import { countNoun } from "@/lib/format";
import styles from "./AreaCircle.module.css";

type CircleArea = Pick<DiscoverArea, "id" | "name"> &
  Partial<Pick<DiscoverArea, "icon" | "question" | "description" | "counts">>;

function DomainDetails({ area, note, suggested }: { area: CircleArea; note?: string; suggested: boolean }) {
  const context = area.question?.trim() || area.description?.trim();
  const kinds = KINDS.flatMap(kind => {
    const count = area.counts?.[kind];
    return count ? [countNoun(count, ...KIND_WORDS[kind])] : [];
  });
  return (
    <span className={styles.body}>
      <span className={styles.heading}>
        {/* The button already announces its name and usage. */}
        <strong aria-hidden="true" className="aug-fs-ui">{area.name}</strong>
        <span className={suggested ? styles.proposed : styles.domain}>
          {suggested ? "Proposed domain" : "Domain"}
        </span>
      </span>
      {context && <span className={styles.context}>{context}</span>}
      {note && <span aria-hidden={!suggested} className={styles.usage}>{note}</span>}
      {kinds.length > 0 && <span className={styles.usage}>
        {kinds.slice(0, 3).join(" · ")}{kinds.length > 3 && " · …"}
      </span>}
      {suggested && <span>
        The dotted outline marks a model suggestion awaiting curator review. A curator checks whether these tables belong together.
      </span>}
      <span className={styles.guide}>
        A <strong>domain</strong> groups assets by business topic. An <strong>asset</strong> is one item, like a table or metric.
        The <strong>ontology</strong> shows how business concepts relate.
      </span>
    </span>
  );
}

// useMapMotion animates the button itself. Its ordinary hover transitions can run while reading.
function moving(button: HTMLButtonElement) {
  return button.getAnimations?.().some(animation =>
    (animation.pending || animation.playState === "running") &&
    (!("transitionProperty" in animation) || animation.transitionProperty === "transform"));
}

// Radix flips within an axis. Prefer a side on short screens if the card fits beside the circle.
function preferredSide(button: HTMLButtonElement) {
  const { top, bottom, left, right } = button.getBoundingClientRect();
  const vertical = Math.max(top, window.innerHeight - bottom);
  const horizontal = Math.max(left, window.innerWidth - right);
  // Allow for the card, caret, gap and viewport inset.
  return vertical < 240 && horizontal >= 320 + 7 + 6 + 12 ? "right" : "top";
}

/** Keep the label inside the disc at every zoom. The tooltip retains the full name and usage. */
export function AreaCircle({ disc, area, note, chosen = false, faded = false, testId, onClick, proposed }: {
  disc: Disc; area: CircleArea; note?: string;
  chosen?: boolean; faded?: boolean; testId: string; proposed?: boolean; onClick?: () => void;
}) {
  const button = useRef<HTMLButtonElement>(null);
  const canOpen = useRef(true);
  const [side, setSide] = useState<"top" | "right" | null>(null);
  const d = 2 * disc.r;
  const suggested = proposed ?? !onClick;
  const tone = suggested ? undefined : areaTone(area.id);
  const label = [area.name, note].filter(Boolean).join(" · ");
  const compact = d < 104;
  const iconOnly = d < 72;
  return (
    <RadixTooltip.Provider delayDuration={280} skipDelayDuration={0}>
      <Tooltip open={side !== null} onOpenChange={next => {
        const anchor = button.current;
        setSide(next && canOpen.current && anchor && !moving(anchor) ? preferredSide(anchor) : null);
      }} side={side ?? "top"} sideOffset={6} collisionPadding={12} arrowPadding={10} hideWhenDetached
        disableHoverableContent className={styles.tooltip}
        content={<DomainDetails area={area} note={note} suggested={suggested} />}>
        <Button ref={button} type="button" variant="ghost" data-testid={testId} data-area-id={area.id} onClick={onClick}
          onPointerEnter={e => { canOpen.current = !e.buttons && !moving(e.currentTarget); }}
          onPointerDown={() => { canOpen.current = false; }}
          onFocus={e => { canOpen.current = e.currentTarget.matches(":focus-visible"); }}
          aria-label={suggested ? `${area.name}, suggested area` : label}
          aria-disabled={!onClick || undefined} aria-pressed={onClick ? chosen : undefined}
          style={{
            position: "absolute", left: disc.x - disc.r, top: disc.y - disc.r, width: d, height: d,
            minWidth: 0, minHeight: 0, boxSizing: "border-box", borderRadius: "50%", overflow: "hidden", padding: 0,
            display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", gap: 4,
            background: tone ? tint(tone, chosen ? 20 : 16) : "transparent", opacity: faded ? 0.65 : 1,
            boxShadow: chosen ? "0 0 0 2px var(--accent)" : "none", color: "var(--t1)",
            borderStyle: suggested ? "dotted" : "none", borderWidth: 2, borderColor: "var(--t2)",
            cursor: onClick ? "pointer" : "default",
          }}>
          {(!compact || iconOnly) && (
            <IconSquare name={areaIcon(area.icon)} size={Math.min(30, Math.max(16, d / 5), d * 0.65)} tone={tone} />
          )}
          {!iconOnly && (
            <span className={d >= 140 ? "aug-fs-ui" : d < 80 ? "aug-fs-xs" : "aug-fs-sm"} style={{
              width: compact ? "92%" : "80%", textAlign: "center", fontWeight: 600, lineHeight: 1.2,
              whiteSpace: "normal", textWrap: "balance", textOverflow: "ellipsis", overflow: "hidden",
              display: "-webkit-box", WebkitBoxOrient: "vertical", WebkitLineClamp: 2,
            }}>{area.name}</span>
          )}
        </Button>
      </Tooltip>
    </RadixTooltip.Provider>
  );
}
