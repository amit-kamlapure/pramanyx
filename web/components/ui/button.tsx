import type * as React from "react"
import { Button as ThemesButton, IconButton as ThemesIconButton } from "@radix-ui/themes"

import { IconsBeside } from "@/components/ui/icon"
import { cn } from "@/lib/utils"

/**
 * The one button system, on Radix Themes (ROADMAP §6 item 44).
 *
 * The call sites keep the names they have always used; each maps to a Themes variant and colour,
 * so the Theme's accent, grey, radius and scaling move every button at once.
 *
 *   default      solid, accent        the one Primary per view
 *   secondary    outline, grey        a secondary; the CHOSEN one of a set — one that says so, `aria-pressed`,
 *                                     `aria-expanded`, `aria-selected` or `aria-current` — is filled (`.aug-btn-on`)
 *   soft         outline, grey        (and `outline`, `minimal` and `ghost`, older names for the same look) — an outline
 *                                     on the one surface, never a grey slab (the user, 2026-12-04, beside a peer
 *                                     product: "There are no boxes with grey background… DBX has a very clean outlook").
 *                                     It was a soft fill from 2026-11-20 ("Borders are the exception"), an outline before.
 *   destructive  soft, red
 *   link         ghost, accent        the "show source" affordance
 *   plain        ghost, grey          no chrome: a whole row, a bare icon, a name that opens what it names,
 *                                     or a button drawing its own edge. Never an action. Counted by lint:elements.
 *
 * An action looks like a button before the pointer reaches it (the user, 2026-11-03: "only when a user hovers do they
 * realise it's something clickable"). So `ghost`, which drew nothing until hover on 1,012 call sites, draws an edge. An
 * icon alone keeps none: a glyph already reads as a control. Nor does a ROW — a ghost button laid out as one, its content
 * at the start (`justifyContent: "flex-start"`): a list's line, drawn bare as the peer product draws its lists, filled on
 * hover, and filled when it is the one chosen (`secondary`).
 *
 * Themes has three heights (24, 32, 40). Ours were 26 and 22; both become 24 — its size 1
 * (the user chose Radix's own density, 2026-10-06).
 *
 * One thing is ours still: the one Primary per view scales to 0.96 while pressed (.aug-press;
 * decided 2026-09-14 — a single main action is worth feeling). `static` opts a Primary out.
 */
type Variant = "default" | "secondary" | "soft" | "outline" | "minimal" | "ghost" | "destructive" | "link" | "plain"
type Size = "default" | "lg" | "sm" | "xs" | "icon" | "icon-lg" | "icon-sm" | "icon-xs"

type Look = { variant: "solid" | "surface" | "soft" | "outline" | "ghost"; color?: "gray" | "red"; highContrast?: boolean }
const EDGE: Look = { variant: "outline", color: "gray", highContrast: true }
const LOOK: Record<Variant, Look> = {
  default: { variant: "solid" },
  secondary: EDGE,
  soft: EDGE,
  outline: EDGE,
  minimal: EDGE,
  ghost: EDGE,
  destructive: { variant: "soft", color: "red" },
  link: { variant: "ghost" },
  plain: { variant: "ghost", color: "gray" },
}

/** The layouts that make a quiet button a list's row. */
const ROW_JUSTIFY = new Set(["flex-start", "start", "space-between"])
/** An aria state that is on. */
const said = (v: unknown) => v === true || v === "true"

function Button({
  variant = "default",
  size = "default",
  static: isStatic = false,
  color: _color,
  className,
  children,
  ...props
}: Omit<React.ComponentProps<"button">, "color"> & {
  variant?: Variant | null
  size?: Size | null
  /** A Primary that should not scale on press. */
  static?: boolean
  color?: string
}) {
  const v = variant ?? "default"
  // a row: a quiet button laid out as a list's line draws no edge — the chosen row (`secondary`) its fill
  const row = LOOK[v] === EDGE && ROW_JUSTIFY.has(String((props.style as React.CSSProperties | undefined)?.justifyContent ?? ""))
  const look = row ? LOOK.plain : LOOK[v]
  // the chosen one of a set is filled; a secondary on its own is an outline
  const on = v === "secondary" && (row || said(props["aria-pressed"]) || said(props["aria-expanded"]) || said(props["aria-selected"])
    || (props["aria-current"] !== undefined && props["aria-current"] !== false && props["aria-current"] !== "false"))
  const cls = cn(v === "default" && !isStatic && "aug-press", on && "aug-btn-on", className)
  if (String(size).startsWith("icon")) {
    const iconLook = variant === "ghost" ? LOOK.plain : look
    return <ThemesIconButton data-slot="button" size="1" {...iconLook} className={cls} {...props}>{children}</ThemesIconButton>
  }
  return (
    <ThemesButton data-slot="button" size="1" {...look} className={cls} {...props}>
      <IconsBeside weight="semibold">{children}</IconsBeside>
    </ThemesButton>
  )
}

/** Same quiet, full-width rows as Coworker's account menu. Inline alignment
 * selects the borderless row treatment above, including when nested in a trigger. */
export const menuRowStyle = {
  justifyContent: "flex-start", textAlign: "left", margin: 0, minHeight: 32, width: "100%",
  paddingInline: 10, color: "var(--t1)",
} satisfies React.CSSProperties

export { Button }
