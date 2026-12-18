// Match business names and metric ids alike, without matching e.g. "cost" inside "costume".
const words = (s: string) => s.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim();

/** Earlier profile metrics come first. Unmatched rows keep their existing order. */
export function focusRank(focus: string[]) {
  const terms = focus.map(words).filter(Boolean);
  return (...fields: (string | null | undefined)[]) => {
    if (!terms.length) return 0;
    const text = fields.map(field => ` ${words(field ?? "")} `);
    const rank = terms.findIndex(term => text.some(t => t.includes(` ${term} `)));
    return rank < 0 ? focus.length : rank;
  };
}
