/** Shared with the Coworker shell. An incomplete command stays private too. */
export function knowledgeIntent(input: string): string | null {
  const match = /^find\s+knowledge\s+about(?=\s|:|$)\s*:?\s*/i.exec(input.trim());
  return match ? input.trim().slice(match[0].length).trim() : null;
}
