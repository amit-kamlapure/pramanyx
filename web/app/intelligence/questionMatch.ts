// Match the whole question. A partial match is useful for discovery, never permission
// to discard a qualifier, guess a country or run unreviewed SQL.
function words(s: string) {
  return s
    .trim()
    .replace(/([a-z])([A-Z])/g, "$1 $2")
    .toLowerCase()
    .replace(/[_\s]+/g, " ");
}
const operators: Record<string, string> = {
  is: "=",
  equals: "=",
  "=": "=",
  above: ">",
  over: ">",
  ">": ">",
  below: "<",
  under: "<",
  "<": "<",
  "at least": ">=",
  "at most": "<=",
  ">=": ">=",
  "<=": "<=",
};
export function parseQuestion(question: string, names: string[]) {
  const input = question
    .trim()
    .replace(/^(?:show(?: me)?|what (?:is|was)|give me)\s+(?:the\s+)?/i, "")
    .replace(/\?$/, "");
  const [title, ...parts] = input.split(/\s+(?:where|when|with)\s+/i);
  if (!names.some((n) => words(n) && words(n) === words(title))) return;
  if (!parts.length) return { field: "", op: "", value: "" };
  if (parts.length !== 1) return;
  const match = parts[0]
    .replace(/\bis\s+(?=(?:at least|at most|above|over|below|under)\b)/i, "")
    .match(
      /^([\p{L}\p{N}_. ]+?)\s*(>=|<=|=|>|<|\b(?:at least|at most|above|below|over|under|is|equals)\b)\s*(.+)$/iu,
    );
  if (!match) return;
  const [, field, comparison, raw] = match;
  const op = operators[comparison.toLowerCase()];
  const numeric = /^-?\d+(?:\.\d+)?$/.test(raw);
  if (
    !numeric &&
    (op !== "=" ||
      !/^[\p{L}\p{N} '-]{1,100}$/u.test(raw) ||
      /\b(?:and|or|except|not|by|from|since|last)\b/i.test(raw))
  )
    return;
  return { field: words(field), op, value: raw.trim() };
}
export function resolveFilter(question: string, names: string[], fields: string[]) {
  const parsed = parseQuestion(question, names);
  if (!parsed?.field) return;
  const matches = fields.filter((path) => words(path) === parsed.field);
  if (matches.length === 1) return { ...parsed, field: matches[0] };
}
