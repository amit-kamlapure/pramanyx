"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Loading, ReadFailed } from "@/components/ui/states";
import { useLibrary } from "./PagesHome";
import { PageEditor, PageReader, type PageSeed } from "./PageEditor";
import type { Page } from "@/lib/pages";

export function PanelPage({connection, domain, seed, parentId, id, onCancel}: {
  connection: string; domain?: string; seed?: PageSeed; parentId?: string; id?: string; onCancel?: () => void;
}) {
  const {library, error, retry} = useLibrary(connection);
  const [editing, edit] = useState(!id);
  const [saved, remember] = useState<Page>();
  if (error) return <ReadFailed what="pages" error={error} onRetry={retry}/>;
  if (!library) return <Loading what="pages"/>;
  const existing = library.pages.find(p => p.id === (saved?.id || id));
  const page = saved && (!existing || existing.revision < saved.revision) ? saved : existing;
  if (id && !page) return <p role="status">Page unavailable.</p>;
  const editable = library.can_write && page?.can_edit !== false;
  if (editing && editable) return <PageEditor connectionId={connection} pages={library.pages} me={library.me}
    page={page} seed={seed} parentId={parentId} domain={domain} onSaved={next => { remember(next); edit(false); }}
    onCancel={() => page ? edit(false) : onCancel?.()} />;
  if (!page) return <p role="status">You need permission to write pages.</p>;
  return <>
    <div style={{display:"flex",justifyContent:"flex-end",gap:8,alignItems:"center"}}>
      {saved?.state === "draft" && <span role="status" className="aug-fs-sm">Draft saved</span>}
      {editable && <Button variant="outline" size="sm" onClick={() => edit(true)}>Edit page</Button>}
      {onCancel && <Button size="sm" onClick={onCancel}>Done</Button>}
    </div>
    <PageReader connectionId={connection} page={page}/>
  </>;
}
