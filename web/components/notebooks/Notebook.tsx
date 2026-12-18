"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Callout } from "@/components/ui/callout";
import { askConfirm } from "@/components/ui/confirm";
import { Icon } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { formatTimestamp } from "@/lib/format";
import { Cells } from "./Cells";
import { message, NotebookError, person, request, type Book, type Draft, type Library, type Revision, type Summary } from "./model";
import s from "./notebooks.module.css";

export function Notebook({ conn, summary, library, saved, refresh, mark, copy }: {
  conn: string; summary: Summary; library: Library; saved: (book: Book) => void;
  refresh: () => void; mark: (dirty: boolean) => void; copy: (draft: Draft) => void;
}) {
  const [book, setBook] = useState<Book>();
  const [draft, setDraft] = useState<Draft>();
  const [outputSession, resetOutputs] = useState(0);
  const [error, fail] = useState("");
  const [saving, wait] = useState(false);
  const [running, setRunning] = useState(false);
  const [conflict, setConflict] = useState(false);
  const [panel, show] = useState<"history" | "share" | "">("");
  const [versions, history] = useState<Revision[]>([]);
  const [preview, inspect] = useState<Book>();
  const [user, invite] = useState("");
  const [role, grant] = useState("viewer");
  const [link, setLink] = useState("");
  const path = "/" + summary.id;
  const dirty = JSON.stringify(book?.document) !== JSON.stringify(draft);
  const stale = conflict || !!book && summary.revision > book.revision;
  const locked = saving || running;

  useEffect(() => { mark(dirty); }, [dirty, mark]);
  useEffect(() => {
    const controller = new AbortController();
    request<Book>(conn, path, "GET", undefined, controller.signal).then(next => {
      if (!controller.signal.aborted) { setBook(next); setDraft(next.document); }
    }).catch(e => { if (!controller.signal.aborted) fail(message(e)); });
    return () => controller.abort();
  }, [conn, path]);

  async function action(work: () => Promise<void>) {
    wait(true);
    fail("");
    try { await work(); }
    catch (e) {
      if (e instanceof NotebookError && e.status === 409) setConflict(true);
      else fail(message(e));
      if (e instanceof NotebookError && [403, 404, 409].includes(e.status)) refresh();
    } finally { wait(false); }
  }
  function accept(next: Book, localSave = false) {
    // A source-only save keeps the runner's private results. Reloads, permission
    // changes, restores and any server rewrite must discard the entire chain.
    const cells = next.document.cells;
    if (!localSave || !draft || cells.length !== draft.cells.length ||
        cells.some(({ id, kind, source }, i) => id !== draft.cells[i].id ||
          kind !== draft.cells[i].kind || source !== draft.cells[i].source)) {
      resetOutputs(previous => previous + 1);
    }
    setBook(next);
    setDraft(next.document);
    setConflict(false);
    inspect(undefined);
    saved(next);
    show("");
    invite("");
  }
  async function reload() {
    if (dirty && !await askConfirm({ title: "Load the latest revision?", body: "This discards your unsaved draft. Save a private copy first to keep it.", confirm: "Discard and load", destructive: true })) return;
    await action(async () => accept(await request<Book>(conn, path)));
  }
  function save(document: Draft) {
    return action(async () => accept(await request<Book>(conn, path, "PUT", { revision: book?.revision, document }), document === draft));
  }
  function share(id: string, access: string) {
    return action(async () => {
      accept(await request<Book>(conn, path, "PUT", { revision: book?.revision, user: id.trim(), role: access }));
      show("share");
    });
  }
  const errors = error && <Callout role="alert" tone="red">{error}</Callout>;
  if (!book || !draft) return <div className={s.empty}>{errors || "Opening notebook…"}
    {error && <Button onClick={reload} disabled={saving}>Retry</Button>}</div>;
  const editable = book.editable && summary.editable;
  return <article className={s.document}>
    <div className={s.line}>
      <div className={s.title}>
        {editable ? <Input aria-label="Notebook title" value={draft.title} maxLength={140} disabled={locked}
          onChange={e => setDraft({ ...draft, title: e.target.value })} /> : <h2 className="aug-fs-h2">{draft.title}</h2>}
      </div>
      <Button variant="outline" aria-expanded={panel === "history"} disabled={locked}
        onClick={() => {
          if (panel === "history") { show(""); return; }
          void action(async () => {
            history(await request<Revision[]>(conn, path + "/history"));
            inspect(undefined); show("history");
          });
        }}><Icon name="history" />History</Button>
      <Button variant="outline" aria-expanded={panel === "share"} disabled={locked}
        onClick={() => show(panel === "share" ? "" : "share")}><Icon name="share" />Share</Button>
      {editable && <Button disabled={locked || !dirty || stale || !draft.title.trim()} onClick={() => void save(draft)}>
        <Icon name="save" />Save revision</Button>}
    </div>
    <div className={s.line}>
      <strong>v{book.revision}</strong>
      <span className={s.muted}>{book.role} · {person(book.author)} · {formatTimestamp(book.at)}</span>
      <span className={s.push} />
      <span role="status" className={s.muted}>{saving ? "Working…" : dirty ? "Unsaved changes" : editable ? "Saved" : "Read only"}</span>
    </div>
    {errors}
    {stale && <Callout tone="amber" role="status">
      <strong>A newer revision is available.</strong>
      <p>{person(summary.author)} saved v{summary.revision}. {dirty && "Your draft is still here. Save a private copy before reloading to keep both versions."}</p>
      <div className={s.line}>
        <Button variant="outline" disabled={locked} onClick={reload}>Load latest</Button>
        {dirty && library.writable && <Button variant="outline" disabled={locked} onClick={() => copy(draft)}>Save private copy</Button>}
      </div>
    </Callout>}
    {panel === "history" && <section className={s.panel} aria-label="Revision history">
      <div className={s.line}>
        <strong>Recent revisions</strong>
        <SelectField aria-label="View revision" disabled={locked} value={preview?.viewing ?? ""}
          onChange={e => { const v = e.target.value; if (!v) inspect(undefined);
            else void action(async () => inspect(await request<Book>(conn, path + "?revision=" + v))); }}>
          <option value="">Choose revision</option>
          {versions.map(v => <option key={v.revision} value={v.revision}>
            {["v" + v.revision, v.change_kind, person(v.changed_by), formatTimestamp(v.changed_at, "short")].join(" · ")}
          </option>)}
        </SelectField>
      </div>
      {preview && <>
        <strong>{preview.document.title} · v{preview.viewing}</strong>
        <div className={s.preview}>{preview.document.cells.map(c =>
          <div key={c.id}><span className={s.muted}>{c.kind}</span><pre>{c.source}</pre></div>)}</div>
        {editable && preview.viewing !== book.revision && <Button variant="outline" disabled={locked || dirty || stale}
          onClick={async () => {
            if (await askConfirm({ title: "Restore this version as a new revision?", body: "This restores source only. Sharing stays unchanged.", confirm: "Restore" }))
              await save(preview.document);
          }}>Restore as new revision</Button>}
      </>}
    </section>}
    {panel === "share" && <section className={s.panel} aria-label="Notebook access">
      <div className={s.line}>
        <strong>Owner · {person(book.owner)}</strong><span className={s.push} />
        <Button variant="outline" onClick={async () => {
          try { await navigator.clipboard.writeText(window.location.href); setLink("Link copied"); }
          catch { setLink(window.location.href); }
        }}><Icon name="link" />Copy link</Button>
        {link && <span role="status">{link}</span>}
      </div>
      <p className={s.muted}>Access includes source and revision history. A link alone grants no access. Outputs are private to each runner. Keep secrets out of cells.</p>
      {!library.signed_in ? <p>Local mode uses one operator. Sign-in is required to share with other people.</p> :
        book.role !== "owner" ? <p>Ask the owner to change access.</p> : <>
          {(dirty || stale) && <p>Save or reload before changing access.</p>}
          <div className={s.line}>
            <Input aria-label="User ID" placeholder="Exact signed-in user ID" value={user} onChange={e => invite(e.target.value)} />
            <SelectField aria-label="Access" value={role} onChange={e => grant(e.target.value)}>
              <option value="viewer">Viewer</option><option value="editor">Editor</option>
            </SelectField>
            <Button disabled={!editable || locked || dirty || stale || !user.trim()} onClick={() => void share(user, role)}>Grant access</Button>
          </div>
          {Object.entries(book.grants).map(([id, level]) => <div key={id} className={s.line}>
            <strong>{person(id)}</strong><span>{level}</span><span className={s.push} />
            <Button variant="outline" disabled={!editable || locked || dirty || stale}
              onClick={() => void share(person(id), level === "editor" ? "viewer" : "editor")}>
              {level === "editor" ? "Make viewer" : "Make editor"}</Button>
            <Button variant="outline" disabled={!editable || locked || dirty || stale} onClick={() => void share(person(id), "remove")}>Revoke</Button>
          </div>)}
        </>}
    </section>}
    <Cells key={outputSession} book={book} conn={conn} cells={draft.cells} editable={editable}
      disabled={saving || stale} onBusy={setRunning} change={cells => setDraft({ ...draft, cells })} />
  </article>;
}
