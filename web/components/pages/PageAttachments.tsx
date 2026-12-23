"use client";

import { useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";
import { DiscoverFinder } from "@/components/discover/DiscoverFinder";
import { bodyHref } from "@/lib/definitionBody";
import { formatFileSize } from "@/lib/format";
import { downloadAttachment, type Page, type PageAttachment } from "@/lib/pages";
import { useSearchVisibility } from "@/lib/searchVisibility";
import styles from "./PageEditor.module.css";

const types = ".pdf,.txt,.md,.csv,.tsv,.json,.docx,.xlsx,.pptx,.png,.jpg,.jpeg";
const mb = 1024 * 1024;

function read(file: File): Promise<PageAttachment> {
  return new Promise((resolve, reject) => {
    if (!file.size || file.size > 5 * mb || !types.split(",").some(ext => file.name.toLowerCase().endsWith(ext))) {
      reject(new Error("Choose a non-empty file up to 5 MB. Supported formats include PDF, Office, text, CSV, JSON and images."));
      return;
    }
    const reader = new FileReader();
    reader.onload = () => resolve({name:file.name, size:file.size, content:String(reader.result).split(",")[1]});
    reader.onerror = () => reject(new Error("Could not read " + file.name));
    reader.readAsDataURL(file);
  });
}

export function Attachments({connection, page, files, update, busy, addInternal}: {
  connection:string; page?:Page; files:PageAttachment[];
  update?:(files:PageAttachment[])=>void; busy?:(v:boolean)=>void;
  addInternal?:(id:string,name:string)=>void;
}) {
  const [mode, show] = useState<"external"|"internal">();
  const [name, rename] = useState("");
  const [url, address] = useState("");
  const [loading, load] = useState(false);
  const [error, fail] = useState("");
  const picker = useRef<HTMLInputElement>(null);
  const access = useSearchVisibility();
  const link = bodyHref(url.trim());
  async function add(selected:File[]) {
    if (!update || !selected.length) return;
    fail("");
    const total = [...files,...selected].reduce((n,f)=>n+(f.size || 0),0);
    if (total > 10 * mb || files.length + selected.length > 20) return fail("Up to 20 attachments and 10 MB per page.");
    busy?.(true); load(true);
    try { update([...files, ...await Promise.all(selected.map(read))]); }
    catch (e) { fail((e as Error).message); }
    finally { busy?.(false); load(false); }
  }
  if (!update && !files.length) return null;
  return <section className={styles.attachments} aria-label="Attachments">
    <h2 className="aug-fs-chrome">Attachments</h2>
    {files.map((f,i) => {
      const target = bodyHref(f.url);
      return <div key={f.id || f.name+i} className={styles.entry}>
        <Icon name={target ? "link" : "attach"} size={14}/>
        {target ? <a href={target.href} target="_blank" rel="noopener noreferrer">{f.name}</a>
          : page && f.id ? <Button variant="link" size="xs" onClick={() => {
            fail(""); void downloadAttachment(connection, page, f).catch(e => fail(e.message));
          }}>{f.name}</Button> : <span>{f.name}</span>}
        {!!f.size && <span className={styles.muted}>{formatFileSize(f.size)}</span>}
        {update && <Button variant="ghost" size="icon-xs" disabled={loading} aria-label={"Remove attachment " + f.name}
          onClick={() => update(files.filter((_,j)=>j!==i))}><Icon name="close" size={12}/></Button>}
      </div>;
    })}
    {update && <div className={styles.actions}>
      <input hidden ref={picker} type="file" aria-label="Choose attachments" accept={types} multiple
        onChange={e=>{void add(Array.from(e.target.files ?? []));e.target.value="";}}/>
      <Button data-upload disabled={loading} size="xs" variant="outline" onClick={()=>picker.current?.click()}>
        <Icon name="attach" size={14}/>{loading ? "Reading…" : "Upload files"}</Button>
      <Button disabled={loading} size="xs" variant="outline" aria-expanded={mode==="external"}
        onClick={()=>show(mode==="external"?undefined:"external")}>Web link</Button>
      {access.can("discover") && addInternal && <Button size="xs" variant="outline" aria-expanded={mode==="internal"}
        onClick={()=>show(mode==="internal"?undefined:"internal")}>Workspace file or page</Button>}
    </div>}
    {mode==="external" && update && <div className={styles.actions}>
      <Input autoFocus aria-label="Attachment name" placeholder="File name" maxLength={300} value={name} onChange={e=>rename(e.target.value)}/>
      <Input aria-label="Attachment URL" placeholder="https://…" maxLength={4096} value={url} onChange={e=>address(e.target.value)}/>
      <Button size="xs" disabled={loading || !link || link.inApp || !name.trim() || files.length>=20}
        onClick={()=>{ if (link) update([...files,{name:name.trim(),url:link.href}]); rename("");address("");show(undefined); }}>Attach link</Button>
    </div>}
    {mode==="internal" && addInternal && <DiscoverFinder connectionId={connection} kind="document" label="Find a file or page"
      placeholder="Search published pages and documents" onClose={()=>show(undefined)}
      taken={i=>i.id==="page:"+page?.id || (!!i.connection_id && i.connection_id!==connection)}
      onPick={i=>{addInternal(i.id,i.name);show(undefined);}}/>}
    {error && <span role="alert">{error}</span>}
  </section>;
}
