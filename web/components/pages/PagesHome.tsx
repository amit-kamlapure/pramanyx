"use client";

import { Loading } from "@/components/ui/states";
import { DeepAnalysisPage } from "@/components/pages/DeepAnalysisPage";
import dynamic from "next/dynamic";
import { useEffect, useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { useFromAddress } from "@/lib/addressOnce";
import { lineage, PAGES_CHANGED, readPages, removePage, savePage, type Library, type Page } from "@/lib/pages";
import { useSearchVisibility } from "@/lib/searchVisibility";
import styles from "./Pages.module.css";

const Files = dynamic(() => import("@/components/documents/DocumentsPage").then(m => m.DocumentsPage), {ssr:false, loading: () => <Loading inline />});
const Editor = dynamic(() => import("./PageEditor").then(m => m.PageEditor), {ssr:false, loading: () => <Loading inline />});
const Reader = dynamic(() => import("./PageEditor").then(m => m.PageReader), {ssr:false, loading: () => <Loading inline />});

export function useLibrary(connection: string) {
  const [library, set] = useState<Library>();
  const [error, fail] = useState("");
  const [version, reload] = useState(0);
  useEffect(() => {
    if (!connection) return;
    let sequence = 0;
    function load() {
      const n = ++sequence;
      readPages(connection).then(data => {
        if (n === sequence) { set(data); fail(""); }
      }, e => { if (n === sequence) fail(String(e.message)); });
    }
    function update(e: Event) { if ((e as CustomEvent).detail === connection) load(); }
    load();
    window.addEventListener(PAGES_CHANGED, update);
    return () => { sequence++; window.removeEventListener(PAGES_CHANGED, update); };
  }, [connection, version]);
  return {library, error, retry: () => reload(v => v + 1)};
}

type Props = {
  connectionId: string;
  connections: {id:string; name:string}[];
  onConnectionChange: (id:string) => void;
  openId: string | null;
  onSelect: (id:string | null) => void;
};
type Mode = "read" | "write" | "folder" | "rename" | "move" | "remove";

export function PagesHome(props: Props) {
  const access = useSearchVisibility();
  return <WorkspacePages key={access.key + props.connectionId} {...props} />;
}

function WorkspacePages(props: Props) {
  const [hidden, hide] = useState(false);
  const [mobileTree, showTree] = useState(false);
  const [files, setFiles] = useState(!props.connectionId);
  const [mode, setMode] = useState<Mode>("read");
  const [doc, focusDoc] = useState("");
  const [previousId, setPreviousId] = useState(props.openId);
  if (previousId !== props.openId) {
    setPreviousId(props.openId);
    showTree(false);
    setMode("read");
    setFiles(false);
  }
  useFromAddress(["page_id"], ({page_id}) => { setMode("read"); setFiles(false); props.onSelect(page_id); });
  useFromAddress(["doc"], ({doc}) => { setFiles(true); focusDoc(doc); });
  return <div className={styles.home}>
    <header className={styles.tabs}>
      {!files && props.connectionId && mode === "read" && <>
        <Button className={styles.desktop} variant="ghost" size="icon-xs" aria-expanded={!hidden}
          title={hidden ? "Show page tree" : "Hide page tree"} aria-label={hidden ? "Show page tree" : "Hide page tree"}
          onClick={() => hide(!hidden)}><Icon name="panel" size={17}/></Button>
        {props.openId && <Button className={styles.mobile} variant="ghost" size="icon-xs"
          aria-expanded={mobileTree} aria-label={mobileTree ? "Hide folders" : "Show folders"}
          onClick={() => showTree(!mobileTree)}><Icon name="panel" size={17}/></Button>}
      </>}
      <Button variant="ghost" aria-pressed={!files} onClick={() => setFiles(false)}>Pages</Button>
      <Button variant="ghost" aria-pressed={files} onClick={() => setFiles(true)}>Uploaded files</Button>
      {!files && <div className={styles.connection}>
        <SelectField aria-label="Connection" value={props.connectionId} disabled={mode !== "read"}
          onChange={e => props.onConnectionChange(e.target.value)}>
          {props.connections.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
        </SelectField>
      </div>}
    </header>
    {files && <Files {...props} key={doc} initialDoc={doc} />}
    <div hidden={files} className={styles.space} data-hidden={hidden} data-folders={mobileTree && mode === "read"}>
      {props.connectionId ? <Tree connection={props.connectionId} id={props.openId ?? ""} select={id => { showTree(false); props.onSelect(id); }} mode={mode} setMode={next => { showTree(false); setMode(next); }} />
        : <p className={styles.empty}>Select a connection to write pages.</p>}
    </div>
  </div>;
}

function Tree({connection, id, select, mode, setMode}: {
  connection:string; id:string; select:Props["onSelect"]; mode:Mode; setMode:(mode:Mode) => void;
}) {
  const {library, error, retry} = useLibrary(connection);
  const [query, search] = useState("");
  const [newPage, setNewPage] = useState(false);
  const [closed, collapse] = useState(new Set<string>());
  const [entry, change] = useState("");
  const [pending, lock] = useState(false);
  const [failure, fail] = useState("");
  const index = useMemo(() => new Map(library?.pages.map(p => [p.id, p])), [library]);
  const [createRequested,requestCreate]=useState(false);
  useFromAddress(["newPage"], ({newPage})=>{ if(newPage==="1" && mode==="read") requestCreate(true); });
  useEffect(()=>{
    if(library && createRequested){
      requestCreate(false);
      if(library.can_write && mode==="read"){setNewPage(true);change("");setMode("write");fail("");}
    }
  },[library,createRequested,mode,setMode]);
  if (error) return <p role="alert">{error} <Button onClick={retry}>Try again</Button></p>;
  if (!library) return <Loading className={styles.empty} what="pages" />;
  const {pages, me, can_write} = library;
  const selected = index.get(id);
  const folder = selected?.kind === "folder";
  const parent = (folder ? id : selected?.parent_id) ?? "";
  const editable = can_write && selected?.can_edit !== false;
  const path = (item:string) => lineage(index, item);
  const trail = path(mode === "write" && newPage ? parent : id);
  const children = new Map<string, Page[]>();
  const ordered = [...pages].sort((a,b) => a.kind.localeCompare(b.kind) || a.title.localeCompare(b.title));
  const matches = new Set<string>();
  const term = query.trim().toLowerCase();
  for (const page of ordered) {
    if (term && [page.title, page.description, ...page.synonyms, page.body].join(" ").toLowerCase().includes(term))
      path(page.id).forEach(p => matches.add(p.id));
    const key = index.has(page.parent_id) ? page.parent_id : "";
    if (!children.has(key)) children.set(key, []);
    children.get(key)!.push(page);
  }
  function go(to: string) {
    select(to || null); setMode("read"); fail("");
    collapse(old => { const next = new Set(old); path(to).forEach(p => next.delete(p.id)); return next; });
  }
  function start(next: Mode, fresh = false) {
    setNewPage(fresh);
    change(next === "rename" ? selected?.title ?? "" : next === "move" ? selected?.parent_id ?? "" : "");
    setMode(next); fail("");
  }
  async function apply() {
    if (!library || pending) return;
    lock(true); fail("");
    try {
      if (mode === "remove" && selected) {
        await removePage(connection, selected);
        go(selected.parent_id);
      } else if (mode === "folder") {
        const saved = await savePage(connection, {kind:"folder", title:entry.trim(), body:"", owner:me, parent_id:parent,
          state:"published", synonyms:[], related:[], sources:[], description:"", domain:""});
        go(saved.id); search("");
      } else if (selected) {
        const saved = await savePage(connection, {...selected, ...(mode === "move" ? {parent_id:entry} : {title:entry.trim()})});
        go(saved.id);
      }
    } catch (e) { fail(e instanceof Error ? e.message : String(e)); }
    finally { lock(false); }
  }
  function rows(key: string, depth: number): React.ReactNode {
    return children.get(key)?.map(p => {
      if (term && !matches.has(p.id)) return null;
      const group = p.kind === "folder";
      const folded = !term && closed.has(p.id);
      return <div key={p.id}>
        <div className={styles.row} data-active={p.id === id} style={{paddingInlineStart:Math.min(depth * 14, 112)}}>
          {group && <Button variant="ghost" size="icon-xs" aria-expanded={!folded} disabled={!!term}
            aria-label={(folded ? "Expand " : "Collapse ") + p.title} onClick={() => {
              const next = new Set(closed);
              if (folded) next.delete(p.id); else next.add(p.id);
              collapse(next);
            }}><Icon name={folded ? "chevr" : "chevd"} size={13}/></Button>}
          <Button variant="link" className={styles.item} type="button" aria-current={p.id === id ? "page" : undefined}
            disabled={pending || mode === "write"} title={p.title} onClick={() => go(p.id)}>
            <Icon name={group ? "folder" : "words"} size={15}/><span>{p.title}</span>
            {!group && p.state === "draft" && <small>Draft</small>}
          </Button>
        </div>
        {group && !folded && rows(p.id, depth + 1)}
      </div>;
    });
  }
  const writing = mode === "write";
  return <div className={styles.library} data-writing={writing} data-detail={!!id || mode !== "read"}>
    <aside className={styles.tree} aria-label="Page tree">
      {can_write && <div className={styles.tools}>
        <Button size="sm" onClick={() => start("write",true)} disabled={pending}><Icon name="plus" size={14}/>New page</Button>
        <Button size="sm" variant="outline" onClick={() => start("folder")} disabled={pending}>New folder</Button>
        <DeepAnalysisPage connection={connection} parentId={parent}/>
      </div>}
      <Input placeholder="Search pages" aria-label="Search pages" value={query} onChange={e => search(e.target.value)}/>
      {term && !matches.size && <p>No matching pages.</p>}
      <div>{rows("",0)}</div>
    </aside>
    <section className={styles.content}>
      <div className={styles.tools}>
        <Button size="xs" variant="ghost" disabled={pending || writing} onClick={() => go("")}>All pages</Button>
        {trail.map(p => <span key={p.id}><Icon name="chevr" size={12}/>
          <Button size="xs" variant="ghost" disabled={pending || writing} onClick={() => go(p.id)}>{p.title}</Button></span>)}
      </div>
      {writing ? <Editor key={id} connectionId={connection} page={folder || newPage ? undefined : selected} parentId={parent}
        pages={pages} me={me} onCancel={() => go(id)} onSaved={p => { search(""); go(p.id); }} />
      : mode !== "read" ? <form className={styles.form} onSubmit={e => {e.preventDefault(); void apply();}}>
        <h2>{{folder:"New folder",rename:"Rename folder",move:"Move to folder",remove:"Delete “"+selected?.title+"”?"}[mode]}</h2>
        {mode === "move" ? <SelectField aria-label="Destination" value={entry} onChange={e => change(e.target.value)}>
          <option value="">All pages</option>
          {ordered.filter(p => p.kind === "folder" && !path(p.id).some(a => a.id === id)).map(p =>
            <option key={p.id} value={p.id}>{path(p.id).map(a => a.title).join(" / ")}</option>)}
        </SelectField> : mode !== "remove" && <Input aria-label="Folder name" placeholder="Folder name" required
          value={entry} onChange={e => change(e.target.value)} />}
        {failure && <p role="alert">{failure}</p>}
        <div className={styles.tools}>
          <Button variant="outline" type="button" disabled={pending} onClick={() => go(id)}>Cancel</Button>
          <Button type="submit" disabled={pending || (["folder","rename"].includes(mode) && !entry.trim())}>
            {{folder:"Create folder",rename:"Save",move:"Move",remove:"Delete"}[mode]}</Button>
        </div>
      </form> : selected ? <>
        <div className={styles.tools}>
          {folder && can_write && <>
            <Button size="sm" onClick={() => start("write")}>New page here</Button>
            <Button size="sm" variant="outline" onClick={() => start("folder")}>New subfolder</Button>
          </>}
          {editable && <>
            <Button variant="outline" size="sm" onClick={() => start(folder ? "rename":"write")}>{folder ? "Rename":"Edit"}</Button>
            <Button variant="ghost" size="sm" onClick={() => start("move")}>Move</Button>
            {!children.has(id) && <Button variant="ghost" size="sm" onClick={() => start("remove")}>Delete</Button>}
          </>}
        </div>
        {folder ? <><h2>{selected.title}</h2>
          {!children.has(id) && <p>This folder is empty.</p>}
          {children.get(id)?.map(p => <Button variant="link" className={styles.item} key={p.id} onClick={() => go(p.id)}>
            <Icon name={p.kind === "folder" ? "folder" : "words"} size={16}/>{p.title}</Button>)}</>
        : <Reader page={selected} connectionId={connection}/>}
      </> : <div className={styles.empty}>
        <h2>{id ? "Page unavailable" : pages.length ? "Browse pages" : "Your first page"}</h2>
        {can_write && <Button onClick={() => start("write")}>Create a page</Button>}
        {ordered.filter(p => !p.parent_id).map(p => <Button variant="link" className={styles.item} key={p.id} onClick={() => go(p.id)}>
          <Icon name={p.kind === "folder" ? "folder":"words"} size={16}/>{p.title}</Button>)}
      </div>}
    </section>
  </div>;
}
