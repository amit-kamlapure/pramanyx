import { Button } from "@/components/ui/button";
import { IconSquare } from "@/components/ui/icon-square";
import { Tooltip } from "@/components/ui/tooltip";
import { areaIcon } from "@/lib/areaIcons";
import { areaTone, tint, type Disc } from "@/lib/areaMap";

/** Keep the label inside the disc at every zoom. The tooltip retains the full name and usage. */
export function AreaCircle({ disc, area, note, chosen = false, faded = false, testId, onClick }: {
  disc: Disc; area: { id: string; name: string; icon?: string; question?: string }; note?: string;
  chosen?: boolean; faded?: boolean; testId: string; onClick?: () => void;
}) {
  const d = 2 * disc.r;
  const suggested = !onClick;
  const tone = suggested ? undefined : areaTone(area.id);
  const label = [area.name, note].filter(Boolean).join(" · ");
  const compact = d < 104;
  const iconOnly = d < 72;
  return (
    <Tooltip content={[label, area.question].filter(Boolean).join(" — ")}>
      <Button variant="ghost" data-testid={testId} onClick={onClick}
        aria-label={suggested ? `${area.name}, suggested area` : label}
        aria-disabled={suggested || undefined} aria-pressed={suggested ? undefined : chosen}
        style={{
          position: "absolute", left: disc.x - disc.r, top: disc.y - disc.r, width: d, height: d,
          minWidth: 0, minHeight: 0, boxSizing: "border-box", borderRadius: "50%", overflow: "hidden", padding: 0,
          display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", gap: 4,
          background: tone ? tint(tone, chosen ? 20 : 16) : "transparent", opacity: faded ? 0.65 : 1,
          boxShadow: chosen ? "0 0 0 2px var(--accent)" : "none", color: "var(--t1)",
          borderStyle: suggested ? "dotted" : "none", borderWidth: 2, borderColor: "var(--t2)",
          cursor: suggested ? "default" : "pointer",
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
  );
}
