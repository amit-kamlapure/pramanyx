"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { askConfirm, askText } from "@/components/ui/confirm";
import { formatTimestamp } from "@/lib/format";
import { cell, message, NotebookError, person, request, type Book, type Draft, type Library } from "./model";
import { Notebook } from "./Notebook";
import s from "./notebooks.module.css";

export function NotebookLibrary({ conn, ws, initial }: { conn: string; ws: string; initial?: string }) {
  const [library, setLibrary] = useState<Library>();
  const [id, select] = useState(initial || "");
  const [error, fail] = useState("");
  const [creating, setCreating] = useState(false);
  const [dirty, mark] = useState(false);
  const generation = useRef(0);
  const refresh = useCallback(async () => {
    const token = ++generation.current;
    try {
      const next = await request<Library>(conn);
      if (token === generation.current) { setLibrary(next); fail(""); }
    } catch (e) {
      if (token === generation.current) {
        if (e instanceof NotebookError && [401, 403, 404].includes(e.status)) setLibrary(undefined);
        fail(message(e));
      }
    }
  }, [conn]);

  useEffect(() => {
    const load = window.setTimeout(() => void refresh(), 0);
    const poll = window.setInterval(() => { if (!document.hidden) void refresh(); }, 12000);
    window.addEventListener("focus", refresh);
    return () => { window.clearTimeout(load); window.clearInterval(poll); window.removeEventListener("focus", refresh); };
  }, [refresh]);

  useEffect(() => {
    if (!dirty) return;
    function warn(e: BeforeUnloadEvent) { e.preventDefault(); e.returnValue = true; }
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  async function canLeave() {
    return !dirty || askConfirm({ title: "Discard unsaved changes?", body: "The saved revision will stay intact.", confirm: "Discard", destructive: true });
  }
  function open(next: string) {
    mark(false);
    select(next);
    window.history.replaceState(null, "", "/notebooks?" + new URLSearchParams({ workspace_id: ws, conn, book: next }));
  }
  function saved(book: Book) {
    generation.current++;
    setLibrary(prev => prev && ({ ...prev, books: [book, ...prev.books.filter(b => b.id !== book.id)] }));
    fail("");
  }
  async function create(copy?: Draft) {
    if (!copy && !await canLeave()) return;
    const title = await askText({ title: copy ? "Save a private copy" : "New notebook", label: "Notebook name",
      required: true, confirm: "Create", placeholder: "Weekly analysis" });
    if (!title) return;
    setCreating(true);
    try {
      const cells = copy?.cells ?? [cell("sql", "SELECT 1 AS value"), cell("python", "print(columns)\nprint(rows[:5])")];
      const book = await request<Book>(conn, "", "POST", { title, cells });
      saved(book);
      open(book.id);
    } catch (e) { fail(message(e)); }
    finally { setCreating(false); }
  }
  const active = library?.books.find(b => b.id === id);
  return <div className={s.layout}>
    <aside className={s.rail}>
      <div className={s.line}>
        <Button disabled={!library?.writable || creating} onClick={() => void create()}><Icon name="plus" />New notebook</Button>
        <Button variant="ghost" size="icon" aria-label="Refresh notebooks" onClick={refresh}><Icon name="refresh" /></Button>
      </div>
      {library && <p className={s.muted}>{person(library.me)} · {library.signed_in ? "Signed in" : "Local operator"}</p>}
      {error && <p className={s.error} role="alert">{error}</p>}
      <nav aria-label="Notebook list" className={s.books}>
        {library?.books.map(book => <Button key={book.id} variant="secondary" className={s.book}
          aria-current={book.id === id ? "page" : undefined} style={{ justifyContent: "flex-start" }}
          disabled={creating} onClick={async () => { if (id !== book.id && await canLeave()) open(book.id); }}>
          <Icon name="playbook" /><span>{book.title}
            <small className={s.muted}>{book.role} · v{book.revision} · {formatTimestamp(book.at, "short")}</small>
          </span>
        </Button>)}
      </nav>
    </aside>
    <div className={s.work}>
      {active && library ? <Notebook key={library.me + ":" + id} conn={conn} summary={active} library={library}
        saved={saved} refresh={refresh} mark={mark} copy={draft => void create(draft)} /> :
        <div className={s.empty}>
          <Icon name="playbook" size={32} />
          <h2 className="aug-fs-h2 font-semibold">{!library ? "Opening notebooks…" : id ? "Notebook unavailable" : "SQL and Python in one notebook"}</h2>
          <p>{id ? "Check the workspace, connection and sharing settings." :
            "Open a notebook or create one to run governed SQL and explore its rows in a private Python worker."}</p>
          {library?.writable && <Button variant="outline" disabled={creating} onClick={() => void create()}>Create notebook</Button>}
        </div>}
    </div>
  </div>;
}
