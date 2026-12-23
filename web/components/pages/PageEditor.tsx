"use client";

import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import type { Editor as TiptapEditor } from "@tiptap/react";
import { Chip } from "@/components/clarity/kit";
import { DEFINITION_TEXT, DefinitionBody } from "@/components/definitions/DefinitionBody";
import { DiscoverFinder } from "@/components/discover/DiscoverFinder";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";
import { RichText } from "@/components/ui/rich-text";
import { SelectField } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { uploadDashboardImage } from "@/lib/api";
import { readAreas, type BusinessArea } from "@/lib/areas";
import { bodyHref, bodyImagePath } from "@/lib/definitionBody";
import { who } from "@/lib/definitions";
import { KIND_ICON, KIND_WORDS, type DiscoverKind } from "@/lib/discover";
import { fmtDate, formatCount } from "@/lib/format";
import { withUniqueKeys } from "@/lib/listKeys";
import { lineage, savePage, type Page, type PageInput } from "@/lib/pages";
import { useSearchVisibility } from "@/lib/searchVisibility";

import { Attachments } from "./PageAttachments";
import { PageTools } from "./PageTools";
import styles from "./PageEditor.module.css";

import { CitationNames, pageExtensions, PageDocument, readDocument } from "./pageDocument";
import { PageEmoticons, replaceEmoticons } from "./pageEmoticons";

const PAGE_TEXT = { ...DEFINITION_TEXT, codeBlock: true, extensions:[...pageExtensions, PageEmoticons],
  headings: [{level:1 as const,label:"Heading 1"}, {level:2 as const,label:"Heading 2"},
    {level:3 as const,label:"Heading 3"}, {level:4 as const,label:"Heading 4"}],
};
export type PageSeed = Pick<Page,"title"|"description"|"body"|"sources">;
interface PageEditorProps {
  seed?: PageSeed;
  connectionId: string;
  page?: Page;
  parentId?: string;
  domain?: string;
  pages: Page[];
  me: string;
  onSaved: (page: Page) => void;
  onCancel: () => void;
}

type Asset = Page["related"][number];
const assetKey = (asset: Asset) => JSON.stringify([asset.kind, asset.id]);

function useDomains(connectionId: string) {
  const [areas, setAreas] = useState<BusinessArea[]>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!connectionId) return;
    let current = true;
    readAreas(connectionId).then(result => {
      if (current) setAreas(result.areas);
    }).catch(() => { if (current) setFailed(true); });
    return () => { current = false; };
  }, [connectionId]);
  return { areas: areas ?? [], failed, loading: !!connectionId && !areas && !failed };
}

function Property({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className={styles.property}>
      <dt className="aug-fs-chrome">{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

function Remove({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <Button variant="ghost" size="icon-xs" aria-label={`Remove ${label}`} onClick={onClick}>
      <Icon name="close" size={12} />
    </Button>
  );
}

function Synonyms({ values, remove }: { values: string[]; remove?: (index: number) => void }) {
  return withUniqueKeys(values, v => v).map(([key, value], index) => (
    <span key={key} className={`${styles.tag} aug-fs-sm`}>
      {value}
      {remove && <Remove label={`synonym ${value}`} onClick={() => remove(index)} />}
    </span>
  ));
}

function assetNames(page?: Page) {
  const names = new Map<string, string>();
  page?.related.forEach((asset, i) => {
    const name = page.related_names?.[i];
    if (name) names.set(assetKey(asset), name);
  });
  return names;
}

function AssetList({ assets, names, remove, details }: {
  details?: Page["related_details"];
  assets: Asset[];
  names?: Map<string, string>;
  remove?: (index: number) => void;
}) {
  return withUniqueKeys(assets, assetKey).map(([key, asset], index) => {
    const kind = Object.hasOwn(KIND_WORDS, asset.kind) ? asset.kind as DiscoverKind : undefined;
    const label = names?.get(key) || asset.id;
    const detail = details?.[index];
    const href = detail?.href;
    const target = href && href.startsWith("/") && !href.startsWith("//") && !href.includes("\\") ? href : null;
    return (
      <div className={styles.entry} key={key}>
        <Icon name={kind ? KIND_ICON[kind] : "link"} size={14} />
        <div className={styles.asset}>
          {target ? <a href={target}>{label}</a> : <span title={asset.id}>{label}</span>}
          {detail && <div className={styles.muted}>
            {detail.description && <div>{detail.description}</div>}
            {[detail.state,detail.unit,detail.grain && "Key · " + detail.grain,detail.tables].filter(Boolean).join(" · ")}
            {detail.formula && <details><summary>Metric definition</summary><pre>{detail.formula}</pre>
              {detail.dimensions && <span>Dimensions · {detail.dimensions}</span>}</details>}
          </div>}
        </div>
        <span className={`${styles.muted} aug-fs-sm`}>{kind ? KIND_WORDS[kind][0] : asset.kind}</span>
        {remove && <Remove label={`asset ${label}`} onClick={() => remove(index)} />}
      </div>
    );
  });
}

function SourceList({ sources, remove }: { sources: string[]; remove?: (index: number) => void }) {
  return withUniqueKeys(sources, s => s).map(([key, source], index) => {
    const link = bodyHref(source);
    return (
      <div className={styles.entry} key={key}>
        <Icon name="link" size={14} />
        {link ? (
          <a href={link.href} target={link.inApp ? undefined : "_blank"} rel="noopener noreferrer">{source.startsWith("/?tab=recents&conn=") && source.includes("&inspect_run=") ? "View original analysis" : source}</a>
        ) : <span>{source}</span>}
        {remove && <Remove label={`source ${source}`} onClick={() => remove(index)} />}
      </div>
    );
  });
}

function addValues(values: string[], text: string, synonyms = false) {
  const result = [...values];
  for (const word of (synonyms ? text.split(",") : [text])) {
    const value = word.trim();
    if (value && !result.some(v => synonyms ? v.toLowerCase() === value.toLowerCase() : v === value)) result.push(value);
  }
  return result;
}

function AddValue({ label, value, onChange, onAdd }: {
  label: "Synonyms" | "Source";
  value: string;
  onChange: (value: string) => void;
  onAdd: () => void;
}) {
  const synonym = label === "Synonyms";
  function add() {
    onAdd();
    onChange("");
  }
  return (
    <div className={styles.add}>
      <Input aria-label={label} placeholder={synonym ? "Add another name" : "Paste a link or cite a document"}
        maxLength={synonym ? undefined : 4096} value={value} onChange={e => onChange(e.target.value)}
        onKeyDown={e => {
          if ((e.key === "Enter" || (synonym && e.key === ",")) && !e.nativeEvent.isComposing) {
            e.preventDefault();
            add();
          }
        }} />
      <Button size="icon-xs" variant="outline" aria-label={synonym ? "Add synonym" : "Add source"}
        disabled={!value.trim()} onClick={add}><Icon name="plus" size={13} /></Button>
    </div>
  );
}

// A different document gets its own undo history. Refreshing the tree must leave unsaved edits alone.
export function PageEditor(props: PageEditorProps) {
  const key = JSON.stringify([props.connectionId, props.page?.id, props.page ? null : props.parentId]);
  return <Editor key={key} {...props} />;
}

function Editor({ connectionId, seed, page, parentId, domain, pages, me, onSaved, onCancel }: PageEditorProps) {
  const folders = useMemo(() => {
    const index = new Map(pages.filter(p => p.kind === "folder").map(p => [p.id, p]));
    return Array.from(index.values(), folder => ({
      id: folder.id, path: lineage(index, folder.id).map(p => p.title).join(" / "),
    })).sort((a, b) => a.path.localeCompare(b.path));
  }, [pages]);
  const { areas, failed, loading } = useDomains(connectionId);
  const access = useSearchVisibility();
  const [draft, setDraft] = useState<PageInput>(() => page ?? {
    kind: "page", title: "", parent_id: parentId ?? "", domain: domain ?? pages.find(p => p.id === parentId)?.domain ?? "",
    owner: me, synonyms: [], description: "", body: "", related: [], sources: [], state: "draft", ...seed,
  });
  const edited = useRef<TiptapEditor | null>(null);
  const [initialDoc] = useState(() => readDocument(page?.editor_doc));
  const attachments = useRef<HTMLDivElement>(null);
  const [fileBusy, setFileBusy] = useState(false);
  const [synonym, setSynonym] = useState("");
  const [source, setSource] = useState("");
  const [picking, setPicking] = useState(false);
  const [names, setNames] = useState(() => assetNames(page));
  const labels = useMemo(() => {
    const result = new Map<string,string>();
    for (const asset of draft.related) {
      const label = names.get(assetKey(asset));
      if (asset.citation && label) result.set(asset.citation, label);
    }
    return result;
  }, [draft.related,names]);
  const [saving, setSaving] = useState<Page["state"] | null>(null);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState("");
  const change = (fields: Partial<Page>) => setDraft(d => ({ ...d, ...fields }));
  const synonyms = addValues(draft.synonyms, synonym, true);
  const sources = addValues(draft.sources, source);
  const disabled = !draft.title.trim() || !connectionId || !!saving || uploading || fileBusy;
  function addRef(asset: Asset, title: string, inline = false) {
    const key = assetKey(asset);
    const existing = draft.related.find(r => assetKey(r) === key);
    const citation = existing?.citation || (inline ? crypto.randomUUID().replaceAll("-", "") : "");
    const ref = citation ? {...asset, citation} : asset;
    change({ related: existing ? draft.related.map(r => assetKey(r) === key ? ref : r) : [...draft.related, ref] });
    setNames(new Map(names).set(key, title));
    return citation;
  }

  async function save(state: Page["state"]) {
    if (disabled) return;
    setSaving(state);
    setError("");
    let saved: Page;
    try {
      // A draft can carry a separate published snapshot. Only send the fields being edited.
      const text = edited.current?.getMarkdown() ?? draft.body;
      const doc = edited.current ? JSON.stringify(edited.current.getJSON()) : draft.editor_doc;
      saved = await savePage(connectionId, {
        ...(draft.id ? { id: draft.id, revision: draft.revision } : {}),
        ...(doc ? {editor_doc:doc} : {}),
        ...(draft.attachments ? {attachments: draft.attachments} : {}),
        kind: draft.kind, parent_id: draft.parent_id, domain: draft.domain, state,
        title: draft.title.trim(), owner: draft.owner.trim(), description: replaceEmoticons(draft.description.trim()),
        body: text.trim() ? text : "", synonyms, sources, related: draft.related,
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save this page. Try again.");
      return;
    } finally {
      setSaving(null);
    }
    setDraft(saved);
    setSynonym("");
    setSource("");
    onSaved(saved);
  }

  async function keepImage(file: File) {
    setUploading(true);
    try {
      const stamp = await uploadDashboardImage(connectionId, file);
      return { src: bodyImagePath(connectionId, stamp.object), alt: file.name.replace(/\.[^.]+$/, "") };
    } finally {
      setUploading(false);
    }
  }

  return (
    <section className={styles.page} aria-label="Page editor" aria-busy={!!saving}>
      <div className={styles.sheet}>
        <header className={styles.header}>
          <div className={styles.heading}>
            <Input bespoke autoFocus aria-label="Title" placeholder="Page title" className={`${styles.title} aug-fs-h1`}
              maxLength={300} disabled={!!saving} value={draft.title} onChange={e => change({ title: e.target.value })} />
          </div>
          <div className={styles.actions}>
            <Button variant="ghost" disabled={!!saving} onClick={onCancel}>Cancel</Button>
            <Button variant="outline" disabled={disabled} onClick={() => save("draft")}>
              {saving === "draft" ? "Saving…" : "Save as draft"}
            </Button>
            <Button disabled={disabled} onClick={() => save("published")}>
              {saving === "published" ? "Publishing…" : "Publish"}
            </Button>
          </div>
          {error && <div className={styles.error} role="alert">{error}</div>}
        </header>

        <div inert={!!saving}>
          <div className={styles.editor}>
            <CitationNames.Provider value={labels}>
            <RichText initialDoc={initialDoc} kind={PAGE_TEXT} label="Page body"
              pageTools={editor => <PageTools editor={editor} conn={connectionId} cite={(ref,title)=>addRef(ref,title,true)}
                attach={() => {
                  attachments.current?.scrollIntoView({block:"center"});
                  attachments.current?.querySelector<HTMLButtonElement>("[data-upload]")?.focus({preventScroll:true});
                }}/>} value={draft.body} onDocumentChange={editor => { edited.current = editor; }}
              onImage={connectionId ? keepImage : undefined} minHeight={300} />
            </CitationNames.Provider>
          </div>

          <dl className={styles.properties}>
            <Property label="Folder">
              <SelectField aria-label="Folder" className={styles.field} value={draft.parent_id}
                onChange={e => change({ parent_id: e.target.value })}>
                <option value="">All pages</option>
                {draft.parent_id && !folders.some(f => f.id === draft.parent_id) && (
                  <option value={draft.parent_id} disabled>Unavailable folder</option>
                )}
                {folders.map(f => <option key={f.id} value={f.id}>{f.path}</option>)}
              </SelectField>
            </Property>
            <Property label="Domain">
              <SelectField aria-label="Domain" className={styles.field} value={draft.domain} onChange={e => change({ domain: e.target.value })}>
                <option value="">No domain</option>
                {draft.domain && !areas.some(a => a.id === draft.domain) && <option value={draft.domain}>{loading ? "Loading domain…" : draft.domain}</option>}
                {areas.map(a => <option key={a.id} value={a.id}>{a.name}</option>)}
              </SelectField>
              {failed && <span className={styles.muted} role="status">Could not load domains.</span>}
            </Property>
            <Property label="Owner">
              <Input aria-label="Owner" className={styles.field} placeholder="Name or email" maxLength={500} value={draft.owner}
                onChange={e => change({ owner: e.target.value })} />
            </Property>
            <Property label="Synonyms">
              <div className={styles.tags}>
                <Synonyms values={draft.synonyms} remove={i => change({ synonyms: draft.synonyms.filter((_, j) => j !== i) })} />
                <AddValue label="Synonyms" value={synonym} onChange={setSynonym} onAdd={() => change({ synonyms })} />
              </div>
            </Property>
            <Property label="Description">
              <Textarea aria-label="Description" onBlur={e=>change({description:replaceEmoticons(e.target.value)})} rows={2} placeholder="Add a short description" maxLength={10000} value={draft.description}
                onChange={e => {
                  const {value,selectionStart} = e.target;
                  const atEnd = selectionStart === value.length && !(e.nativeEvent as InputEvent).isComposing;
                  change({ description: atEnd ? replaceEmoticons(value) : value });
                }} />
            </Property>
          </dl>

          <div ref={attachments}>
            <Attachments connection={connectionId} page={page} files={draft.attachments ?? []} busy={setFileBusy}
              update={files=>change({attachments:files})} addInternal={(id,title)=>addRef({kind:"document",id},title)}/>
          </div>
          <div className={styles.references}>
            <section>
              <h2 className="aug-fs-chrome">Related assets</h2>
              <AssetList assets={draft.related} names={names} remove={i => change({ related: draft.related.filter((_, j) => i !== j) })} />
              {!connectionId || !access.can("discover") ? <span className={styles.muted}>Asset search is unavailable.</span>
                : picking ? (
                  <DiscoverFinder connectionId={connectionId} label="Find a related asset" placeholder="Search by name or meaning"
                    onClose={() => setPicking(false)}
                    taken={item => (!!item.connection_id && item.connection_id !== connectionId)
                      || draft.related.some(a => a.kind === item.kind && a.id === item.id)}
                    onPick={item => {
                      addRef({kind:item.kind,id:item.id},item.name);
                      setPicking(false);
                    }} />
                ) : (
                  <Button size="xs" variant="outline" onClick={() => setPicking(true)}>
                    <Icon name="plus" size={13} />Add related asset
                  </Button>
                )}
            </section>
            <section>
              <h2 className="aug-fs-chrome">Sources</h2>
              <SourceList sources={draft.sources} remove={i => change({ sources: draft.sources.filter((_, j) => i !== j) })} />
              <AddValue label="Source" value={source} onChange={setSource} onAdd={() => change({ sources })} />
            </section>
          </div>
        </div>
      </div>
    </section>
  );
}

export function PageReader({ connectionId, page }: { connectionId: string; page: Page }) {
  return <Reader key={connectionId} connectionId={connectionId} page={page} />;
}

function Reader({ connectionId, page }: { connectionId: string; page: Page }) {
  const { areas, loading } = useDomains(connectionId);
  const doc = useMemo(() => readDocument(page.editor_doc),[page.editor_doc]);
  const resolve = (token:string) => {
    const index = page.related.findIndex(r => r.citation === token);
    const title = page.related_names?.[index], detail = page.related_details?.[index];
    if (!title || !detail) return <span className={styles.muted}>[Unavailable asset]</span>;
    const link = detail.href;
    return link?.startsWith("/") && !link.startsWith("//") && !link.includes("\\")
      ? <a className={styles.citation} title={detail.description || detail.formula} href={link}>{title}</a>
      : <span>{title}</span>;
  };
  const published = page.state === "published";
  return (
    <article className={styles.page}>
      <div className={styles.sheet}>
        <header className={styles.header}>
          <div className={styles.heading}>
            <h1 className="aug-fs-h1">{page.title}</h1>
          </div>
        </header>
        {(doc || page.body) && <div className={styles.body}>
          {doc ? <PageDocument doc={doc} resolve={resolve}/> : <DefinitionBody text={page.body} citation={resolve}/>}
        </div>}
        <Attachments connection={connectionId} page={page} files={page.attachments ?? []}/>
        {(!!page.related.length || !!page.sources.length) && (
          <div className={styles.references}>
            {!!page.related.length && <section><h2 className="aug-fs-chrome">Related assets</h2><AssetList assets={page.related} names={assetNames(page)} details={page.related_details} /></section>}
            {!!page.sources.length && <section><h2 className="aug-fs-chrome">Sources</h2><SourceList sources={page.sources} /></section>}
          </div>
        )}
            <div className={`${styles.context} aug-fs-sm`}>
              <Chip tone={published ? "up" : "amber"}>{published ? "Published" : "Draft"}</Chip>
              <span>Revision {formatCount(page.revision)}</span>
              {page.updated_at && <time dateTime={page.updated_at}>Updated {fmtDate(page.updated_at, "day")}</time>}
            </div>
        <dl className={styles.properties}>
          <Property label="Domain">{!page.domain ? "No domain" : loading ? "Loading domain…" : areas.find(a => a.id === page.domain)?.name || page.domain}</Property>
          <Property label="Owner">{who(page.owner) || "Unassigned"}</Property>
          {!!page.synonyms.length && (
            <Property label="Synonyms"><div className={styles.tags}><Synonyms values={page.synonyms} /></div></Property>
          )}
          {page.description && <Property label="Description"><span className={styles.description}>{page.description}</span></Property>}
        </dl>
      </div>
    </article>
  );
}
