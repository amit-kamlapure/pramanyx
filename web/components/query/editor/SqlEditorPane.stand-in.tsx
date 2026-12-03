/**
 * The SQL editor as a test stands it in (2026-12-03, the Data tab written in the SQL editor): a text box with the editor's
 * label, value and handle — `insert` where the person was writing, `cursorToEnd` — so a test types a statement as it
 * types into any box. The editor itself is tested in `components/query/editor`; a test that reads its lines mounts it.
 *
 *   vi.mock("@/components/query/editor/SqlEditorPane", () => import("@/components/query/editor/SqlEditorPane.stand-in"));
 */
import { useEffect, useRef } from "react";

export function SqlEditorPane({ value, onChange, onReady, onRun, ariaLabel, readOnly }: {
  value: string; onChange: (sql: string) => void; ariaLabel?: string; readOnly?: boolean; onRun?: () => void;
  onReady?: (api: { insert: (text: string) => void; focus: () => void; relint: () => void; cursorToEnd: () => void }) => void;
}) {
  const box = useRef<HTMLTextAreaElement>(null);
  const now = useRef(value);
  now.current = value;
  const change = useRef(onChange);
  change.current = onChange;
  useEffect(() => {
    onReady?.({
      insert: text => {
        const el = box.current;
        const at = el ? el.selectionStart : now.current.length;
        const to = el ? el.selectionEnd : at;
        change.current(now.current.slice(0, at) + text + now.current.slice(to));
      },
      focus: () => box.current?.focus(),
      relint: () => {},
      cursorToEnd: () => { const el = box.current; if (el) { el.selectionStart = el.selectionEnd = el.value.length; } },
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once, as the editor hands its handle once
  }, []);
  return <textarea ref={box} aria-label={ariaLabel ?? "SQL"} data-testid="sql-editor" value={value} readOnly={readOnly}
    onChange={e => onChange(e.target.value)} onKeyDown={e => { if ((e.metaKey || e.ctrlKey) && e.key === "Enter") onRun?.(); }} />;
}
