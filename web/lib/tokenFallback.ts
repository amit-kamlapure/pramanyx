/**
 * The colour tokens script reads, as hexes at the DEFAULT look — blue, slate (both since 2026-11-10; in dark, the
 * reference palette's scale since 2026-11-20) — per skin.
 *
 * Only for where there is no stylesheet to read: the server's render, a headless print, a
 * test. In a browser `lib/tokenColor.ts` reads the live value, so a person's own accent and
 * grey win there. This is a mirror, and mirrors drift; `tokenFallback.test.ts` resolves each
 * name through `pramanyx-v2/theme/tokens-v2.css` into Radix Themes' own stylesheet and fails
 * on any difference. Change a token's step, or the default look, and that test says what to
 * write here.
 */
export const TOKEN_FALLBACK = {
  // 2026-12-04, one surface: a card, a header, a field and code are the page's own ground, parted by a hairline;
  // in light the same, on white.
  dark: {
    "--bg-0": "#11171D", "--bg-1": "#11171D", "--bg-2": "#11171D", "--bg-3": "#11171D", "--bg-4": "#232E36",
    "--bg-hover": "#171E24", "--bg-sel": "#003362",
    "--b0": "#232E36", "--b1": "#2E3D49", "--b2": "#3A4A57",
    "--t1": "#E8ECF0", "--t2": "#92A4B3", "--t3": "#92A4B3", "--t4": "#637584",
    "--blue3": "#4399E0", "--blue4": "#70B8FF",
    "--chart-axis": "#3A4A57", "--chart-grid": "#232E36", "--chart-tick": "#637584",
  },
  light: {
    "--bg-0": "#FFFFFF", "--bg-1": "#FFFFFF", "--bg-2": "#FFFFFF", "--bg-3": "#FFFFFF", "--bg-4": "#E8E8EC",
    "--bg-hover": "#F0F0F3", "--bg-sel": "#D5EFFF",
    "--b0": "#E0E1E6", "--b1": "#D9D9E0", "--b2": "#CDCED6",
    "--t1": "#1C2024", "--t2": "#60646C", "--t3": "#60646C", "--t4": "#8B8D98",
    "--blue3": "#0B63B5", "--blue4": "#0B63B5",
    "--chart-axis": "#CDCED6", "--chart-grid": "#E0E1E6", "--chart-tick": "#8B8D98",
  },
} as const;

export type TokenName = keyof (typeof TOKEN_FALLBACK)["dark"];
