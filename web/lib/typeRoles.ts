/**
 * One size per role, in the app and the coworker alike (the user, 2026-11-30: "can we finally have a common font size
 * across the platform and coworker? Its such a bad UI to have several font sizes in the logically same screens"). The
 * app reads these where it draws the role; the coworker's brand plugin writes them over the shell's own (its client is
 * bundled with the app's modules, so it reads this very file). The answer itself is drawn by the app's components in both
 * places, in the person's look (`/me/preferences`), so it needs no entry here.
 */

/** A question already sent: a filled, rounded box — no edge (the user, 2026-11-30: "A bit rounded box", Genie's) — its
 *  words at the answer's prose size. The fill is a lift over whatever surface it sits on, so it holds on either theme. */
export const SENT_QUESTION = {
  fontSize: 14,
  lineHeight: 1.5,
  padding: "10px 16px",
  radius: 16,
  fillDark: "rgb(255 255 255 / 7%)",
  fillLight: "rgb(0 0 0 / 5%)",
} as const;

/** What a person types: the size it is sent at. */
export const COMPOSER_TEXT = 14;

/** A page in the left rail (Home, Discover…; the coworker's Discover, Agents…): 13.65px, the user's own choice
 *  (2026-11-11: "a twentieth larger" than 13). `app/globals.css` `.aug-nav-item` sets the same; `typeRoles.test.ts` holds
 *  the two together. */
export const RAIL_LABEL = 13.65;
