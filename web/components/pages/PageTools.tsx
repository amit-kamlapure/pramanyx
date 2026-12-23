"use client";

import { useCallback, useEffect, useState, type MouseEvent } from "react";
import { useEditorState, type Editor } from "@tiptap/react";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { DiscoverFinder } from "@/components/discover/DiscoverFinder";
import { getOntology, type OntologyGraph } from "@/lib/api";
import { bodyHref } from "@/lib/definitionBody";
import { useSearchVisibility } from "@/lib/searchVisibility";
import { formatCount } from "@/lib/format";
import type { Page } from "@/lib/pages";
import { CellOptions, FormatOptions, Templates } from "./PageFormatting";
import { PageEmoji } from "./PageEmoji";
import styles from "./PageTools.module.css";

type Tool = "Format" | "Templates" | "Link" | "Table" | "Emoji" | "Cite" | "Code";
const languages = ["Plain text", "SQL", "Python", "JavaScript", "TypeScript", "JSON", "YAML", "Bash", "R", "Java", "Markdown"];
function tableSize(cols:number,rows:number) {
  return formatCount(cols) + (cols === 1 ? " column" : " columns") + " × " + formatCount(rows) + (rows === 1 ? " row" : " rows");
}

function afterTable(editor:Editor) {
  const { $from } = editor.state.selection;
  for (let depth = $from.depth; depth; depth--) {
    if ($from.node(depth).type.name !== "table") continue;
    const at = $from.after(depth);
    const chain = editor.chain().focus();
    if (editor.state.doc.nodeAt(at)?.type.name !== "paragraph")
      chain.insertContentAt(at,{type:"paragraph"});
    chain.setTextSelection(at + 1).scrollIntoView().run();
    return;
  }
}

const hold = (event: MouseEvent) => event.preventDefault();
type Ref = Page["related"][number];
export type Cite = (asset: Ref, label: string) => string;

function EntityPicker({conn, select}: {conn: string; select: (ref: Ref, name: string) => void}) {
  const [graph, setGraph] = useState<OntologyGraph>();
  const [error, fail] = useState("");
  const [filter, search] = useState("");
  useEffect(() => {
    let active = true;
    getOntology(conn, undefined, "live").then(g => { if (active) setGraph(g); })
      .catch(() => { if (active) fail("No readable ontology on this connection."); });
    return () => { active = false; };
  }, [conn]);
  if (!graph) return <span role="status">{error || "Reading ontology…"}</span>;
  const rows = Object.entries(graph.entities).filter(([id, e]) =>
    [id, e.display_name, ...e.source_tables].join(" ").toLowerCase().includes(filter.toLowerCase()));
  return <>
    <Input autoFocus aria-label="Find entity" placeholder="Search entities" value={filter} onChange={e => search(e.target.value)} />
    <div className={styles.entities}>
      {rows.map(([id, entity]) => <Button key={id} size="xs" variant="ghost"
        onClick={() => select({kind:"entity", id: graph.schema_name + "/" + id}, entity.display_name || id)}>
        {entity.display_name || id} · {entity.source_tables.join(", ")}
      </Button>)}
      {!rows.length && <span>No matching entities</span>}
    </div>
  </>;
}

export function PageTools({editor, conn, cite, attach}: {
  editor: Editor; conn: string; cite: Cite; attach: () => void;
}) {
  const access = useSearchVisibility();
  const [tool, open] = useState<Tool>();
  const [entities, showEntities] = useState(false);
  const [url, address] = useState("");
  const [label, name] = useState("");
  const [original, remember] = useState("");
  const [size, resize] = useState([3,3]);
  const [language, changeLanguage] = useState("sql");
  const s = useEditorState({editor, selector: ({editor: e}) => ({
    from:e.state.selection.from, to:e.state.selection.to,
    table: e.isActive("table"), header: e.isActive("tableHeader"), link: e.isActive("link"),
    block: e.isActive("codeBlock"), inline: e.isActive("code"), language: e.getAttributes("codeBlock").language,
    undo: e.can().undo(), redo: e.can().redo(),
  })});
  const finish = () => { open(undefined); editor.commands.focus(); };
  const editLink = useCallback(() => {
    const {from, to} = editor.state.selection;
    const text = editor.state.doc.textBetween(from, to, " ");
    name(text); remember(text);
    address(String(editor.getAttributes("link").href ?? ""));
    open("Link");
  }, [editor]);
  useEffect(() => {
    const el = editor.view.dom;
    const key = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k" && !editor.isActive("codeBlock")) {
        e.stopPropagation(); e.preventDefault(); editLink();
      }
    };
    el.addEventListener("keydown", key);
    return () => el.removeEventListener("keydown", key);
  }, [editor, editLink]);
  const safe = bodyHref(url.trim());
  function putLink() {
    if (!safe) return;
    const href = safe.href.replaceAll("(", "%28").replaceAll(")", "%29");
    const chain = editor.chain().focus().extendMarkRange("link");
    if ((original && original === label) || (!original && s.link && !label.trim())) chain.setLink({href}).run();
    else chain.insertContent({type:"text",text:label.trim() || href,marks:[{type:"link",attrs:{href}}]}).run();
    editor.chain().setTextSelection(editor.state.selection.to).unsetMark("link").run();
    finish();
  }
  function select(asset: Ref, title: string) {
    const token = cite(asset, title);
    // The reference resolves for each reader. Its stored marker contains no asset name or key.
    editor.chain().focus().insertContent([
      {type:"pageCitation", attrs:{token}},
      {type:"text",text:" "},
    ]).run();
    finish();
  }
  const toggle = (next: Tool) => {
    if (next === tool) return finish();
    if (next === "Link") return editLink();
    if (next === "Cite") showEntities(!access.can("discover"));
    if (next === "Code" && s.block) changeLanguage(s.language || "");
    open(next);
  };
  const tools: Tool[] = ["Format","Link","Table","Emoji","Code"];
  if (access.can("discover") || access.can("ontology")) tools.push("Cite");
  tools.push("Templates");
  return <>
    {tools.map(t => <Button key={t} variant="ghost" size="xs" aria-label={t}
      title={t === "Link" ? "Link text (⌘/Ctrl + K)" : t === "Cite" ? "Cite a metric, page, asset or ontology entity" : t}
      aria-expanded={tool === t} disabled={(s.block && t !== "Code") || (t === "Table" && s.table)}
      onMouseDown={hold} onClick={() => toggle(t)}>
      {t === "Table" && <Icon name="table" size={14}/>}
      {t === "Link" && <Icon name="link" size={14}/>}
      {t === "Code" && <span aria-hidden>&lt;/&gt;</span>}
      {t}
    </Button>)}
    <Button size="xs" variant="ghost" onClick={() => { open(undefined); attach(); }}><Icon name="attach" size={14}/>Attach</Button>
    <Button variant="ghost" size="icon-xs" aria-label="Undo" title="Undo" disabled={!s.undo} onMouseDown={hold}
      onClick={() => editor.chain().focus().undo().run()}><Icon name="undo" size={14}/></Button>
    <Button variant="ghost" size="icon-xs" aria-label="Redo" title="Redo" disabled={!s.redo} onMouseDown={hold}
      onClick={() => editor.chain().focus().redo().run()}><Icon name="redo" size={14}/></Button>
    {tool && <div className={styles.panel} role="group" aria-label={tool + " options"}
      onKeyDown={e => { if (e.key === "Escape") { e.stopPropagation(); finish(); } }}>
      <Button variant="ghost" size="icon-xs" aria-label="Close options" className={styles.close} onClick={finish}><Icon name="close" size={14}/></Button>
      {tool === "Format" && <FormatOptions editor={editor}/>}
      {tool === "Templates" && <Templates editor={editor} finish={finish}/>}
      {tool === "Table" && <>
        <div className={styles.grid} onMouseDown={hold}>
          {Array.from({length:64}, (_, i) => {
            const rows = Math.floor(i / 8) + 1, cols = i % 8 + 1;
            const description = tableSize(cols,rows);
            return <Button key={i} variant="ghost" size="icon-xs" aria-label={description} data-lit={rows <= size[0] && cols <= size[1]}
              onMouseEnter={() => resize([rows,cols])} onFocus={() => resize([rows,cols])}
              onClick={() => { editor.chain().focus().insertTable({rows,cols,withHeaderRow:true}).run(); finish(); }} />;
          })}
        </div>
        <div><strong>{tableSize(size[1],size[0])}</strong><div>First row is the header</div></div>
      </>}
      {tool === "Link" && <div className={styles.line} onKeyDown={e => {if(e.key === "Enter"){e.preventDefault();putLink();}}}>
        <Input aria-label="Link text" placeholder={s.link ? "Keep current text" : "Text to display"} value={label} onChange={e => name(e.target.value)} />
        <Input autoFocus aria-label="The link's address" placeholder="https://… or /?tab=…" value={url} onChange={e => address(e.target.value)} />
        <Button size="xs" disabled={!safe} onClick={putLink}>{s.link ? "Update link" : "Add link"}</Button>
        {s.link && <Button size="xs" variant="outline" onClick={() => {editor.chain().focus().extendMarkRange("link").unsetLink().run();finish();}}>Unlink</Button>}
        {url && !safe && <span role="alert">Use a web address or a Pramanyx page link.</span>}
      </div>}
      {tool === "Emoji" && <PageEmoji onPick={icon => {
        editor.chain().focus().insertContent({type:"text", text:icon}).run(); finish();
      }}/>}
      {tool === "Code" && <>
        <Button variant="outline" size="xs" disabled={s.block} aria-pressed={s.inline}
          onClick={() => {editor.chain().focus().toggleCode().run();finish();}}>Inline code</Button>
        <SelectField aria-label="Language" value={language} onChange={e => changeLanguage(e.target.value)}>
          {languages.map((l,i) => <option key={l} value={i ? l.toLowerCase() : ""}>{l}</option>)}
        </SelectField>
        <Button size="xs" disabled={s.table} onClick={() => {
          const attrs = {language};
          if (s.block) editor.chain().focus().updateAttributes("codeBlock", attrs).run();
          else if (editor.state.selection.empty && editor.state.selection.$from.parent.content.size)
            editor.chain().focus().insertContent({type:"codeBlock", attrs}).run();
          else editor.chain().focus().setCodeBlock(attrs).run();
          finish();
        }}>{s.block ? "Set language" : "Code block"}</Button>
        {s.block && <Button variant="outline" size="xs" onClick={() => {editor.chain().focus().setParagraph().run();finish();}}>Convert to text</Button>}
      </>}
      {tool === "Cite" && <div className={styles.find}>
        {access.can("discover") && access.can("ontology") && <div>
          <Button variant="ghost" size="xs" aria-pressed={!entities} onClick={() => showEntities(false)}>Metrics & assets</Button>
          <Button variant="ghost" size="xs" aria-pressed={entities} onClick={() => showEntities(true)}>Ontology</Button>
        </div>}
        {entities && access.can("ontology") ? <EntityPicker conn={conn} select={select}/> : <DiscoverFinder connectionId={conn}
          label="Find a citation" placeholder="Search metrics, pages and assets" onClose={finish}
          taken={i => !!i.connection_id && i.connection_id !== conn}
          onPick={i => select({kind:i.kind,id:i.id}, i.name)} />}
      </div>}
    </div>}
    {!tool && s.table && <div role="group" className={styles.context} aria-label="Edit table" onMouseDown={hold}>
      <Button size="xs" variant="ghost" onClick={() => editor.chain().focus().addRowAfter().run()}>+ Row</Button>
      <Button size="xs" variant="ghost" onClick={() => editor.chain().focus().addColumnAfter().run()}>+ Column</Button>
      <CellOptions editor={editor}/>
      <Button size="xs" variant="ghost" disabled={s.header} onClick={() => editor.chain().focus().deleteRow().run()}>Delete row</Button>
      <Button size="xs" variant="ghost" onClick={() => editor.chain().focus().deleteColumn().run()}>Delete column</Button>
      <Button size="xs" variant="ghost" onClick={() => editor.chain().focus().deleteTable().run()}>Delete table</Button>
      <Button size="xs" variant="outline" onClick={() => afterTable(editor)}>Continue below</Button>
    </div>}
    {!tool && s.block && <div className={styles.context}>
      <strong>{s.language || "Plain text"}</strong>
      <Button variant="ghost" size="xs" onClick={() => editor.chain().focus().exitCode().run()}>Continue below</Button>
    </div>}
  </>;
}
