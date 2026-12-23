"use client";

import { Fragment, createContext, useContext, type CSSProperties, type ReactNode } from "react";
import { Extension, Node, NodeViewWrapper, ReactNodeViewRenderer, type JSONContent, type NodeViewProps } from "@tiptap/react";
import { TaskItem, TaskList } from "@tiptap/extension-list";
import Highlight from "@tiptap/extension-highlight";
import TextAlign from "@tiptap/extension-text-align";
import { TextStyle, Color } from "@tiptap/extension-text-style";
import Superscript from "@tiptap/extension-superscript";
import Subscript from "@tiptap/extension-subscript";
import { bodyHref, keptImagePath } from "@/lib/definitionBody";
import { COMPONENTS } from "@/components/definitions/DefinitionBody";
import styles from "./PageEditor.module.css";

export const CitationNames = createContext<ReadonlyMap<string,string>>(new Map());
function InlineCitation({node}: NodeViewProps) {
  const names = useContext(CitationNames);
  return <NodeViewWrapper as="span" className={styles.citation} contentEditable={false}>
    {names.get(node.attrs.token) || "Unavailable asset"}
  </NodeViewWrapper>;
}

const citationUrl = /^\/\?tab=documents&cite=([a-f0-9]{32})$/;
const Citation = Node.create({
  name:"pageCitation", inline:true, group:"inline", atom:true,
  addAttributes: () => ({token:{default:""}}),
  renderHTML: ({node}) => ["span", {"data-citation":node.attrs.token}, "↗"],
  parseHTML: () => [{tag:"span[data-citation]",getAttrs: el => {
    const token = el.getAttribute("data-citation") ?? "";
    return /^[a-f0-9]{32}$/.test(token) ? {token} : false;
  }}],
  addNodeView: () => ReactNodeViewRenderer(InlineCitation),
  renderMarkdown: node => "[↗](/?tab=documents&cite=" + node.attrs?.token + ")",
  // Migrate old link markers in memory. Never store a resolved name with the revision.
  onCreate() {
    const {state,view} = this.editor;
    const tr = state.tr;
    state.doc.descendants((node, pos) => {
      if (!node.isText) return;
      const token = citationUrl.exec(node.marks.find(m => m.type.name === "link")?.attrs.href ?? "")?.[1];
      if (token) tr.replaceWith(tr.mapping.map(pos),tr.mapping.map(pos + node.nodeSize),this.type.create({token}));
    });
    if (tr.docChanged) view.dispatch(tr.setMeta("preventUpdate",true).setMeta("addToHistory",false));
  },
});

export const tones = ["blue","green","amber","red","purple","gray"] as const;
export const ink = (name:string) => "var(--" + name + "-11)";
export const wash = (name:string) => "var(--" + name + "-a4)";
const tint = (v:unknown) => tones.find(t => t === v);
const safeColor = (v:unknown, palette:(s:string)=>string) => tones.map(palette).find(c => c === v);
const Panels = Extension.create({
  name:"pagePanels",
  addGlobalAttributes() {
    return [{types:["tableHeader","tableCell","blockquote"],attributes:{
      tone: {default:null,parseHTML:(el:HTMLElement)=>tint(el.dataset.tone) ?? null,
        renderHTML:attrs=>tint(attrs.tone) ? {"data-tone":attrs.tone} : {}},
    }}];
  }
});

export const pageExtensions = [
  Panels, Citation, TextStyle, Color, Highlight.configure({multicolor:true}),
  TextAlign.configure({types:["heading","paragraph"]}), Subscript, Superscript,
  TaskList, TaskItem.configure({nested:true}),
];

type Attrs = NonNullable<JSONContent["attrs"]>;
function attributes(type:string, a:Attrs):Attrs {
  switch(type) {
    case "textStyle": return {color:safeColor(a.color,ink)};
    case "highlight": return {color:safeColor(a.color,wash)};
    case "heading": case "paragraph": return {
      ...(type==="heading"? {level: [1,2,3,4].includes(a.level)?a.level:2}:{}),
      textAlign:["left","right","center","justify"].includes(a.textAlign) ? a.textAlign : null,
    };
    case "link": return {href:bodyHref(typeof a.href==="string"?a.href:"")?.href || ""};
    case "image": return {src:keptImagePath(String(a.src)) || "",alt:String(a.alt ?? "")};
    case "codeBlock": return {language:typeof a.language==="string" && /^[a-z0-9+#.-]{1,32}$/i.test(a.language)?a.language:null};
    case "taskItem": return {checked:a.checked===true};
    case "orderedList": return {start:Number.isSafeInteger(a.start)?a.start:1};
    case "pageCitation": return {token:String(a.token)};
    case "blockquote": return {tone:tint(a.tone) ?? null};
    case "tableCell": case "tableHeader": return {
      colspan:a.colspan || 1,rowspan:a.rowspan || 1,tone:tint(a.tone) ?? null,
      colwidth:Array.isArray(a.colwidth) && a.colwidth.length===(a.colspan || 1) &&
        a.colwidth.every((v:unknown)=>typeof v==="number" && v>=0 && v<=4096) ? a.colwidth : null,
    };
    default: return {};
  }
}

// Rebuild from a closed attribute list. No remote images, raw HTML, arbitrary styles or event handlers.
export function readDocument(raw?:string):JSONContent | undefined {
  if (!raw) return;
  const clean = (node:JSONContent):JSONContent => ({
    type:node.type,
    ...(node.text ? {text:node.text}:{}),
    ...(node.attrs ? {attrs:attributes(node.type || "",node.attrs)}:{}),
    ...(node.marks ? {marks:node.marks.map(m=>({type:m.type,attrs:attributes(m.type,m.attrs || {})}))}:{}),
    ...(node.content ? {content:node.content.map(clean)}:{}),
  });
  try { return clean(JSON.parse(raw)); } catch { return; }
}

type Resolve = (token:string)=>ReactNode;
function draw(n:JSONContent, resolve:Resolve):ReactNode {
  const a = n.attrs || {};
  const children = n.content?.map((node,index)=><Fragment key={index}>{draw(node,resolve)}</Fragment>);
  const style:CSSProperties={textAlign:a.textAlign};
  let result:ReactNode = n.text;
  switch(n.type) {
    case "doc": return children;
    case "pageCitation": return resolve(a.token);
    case "paragraph": return <p style={style}>{children || <br/>}</p>;
    case "hardBreak": return <br/>;
    case "heading": {
      const H = a.level===1?"h2":a.level===2?"h3":a.level===3?"h4":"h5";
      return <H style={style}>{children}</H>;
    }
    case "horizontalRule": return <hr/>;
    case "image": return <COMPONENTS.img src={a.src} alt={a.alt}/>;
    case "blockquote": return <blockquote data-tone={a.tone}>{children}</blockquote>;
    case "bulletList": return <ul>{children}</ul>;
    case "orderedList": return <ol start={a.start}>{children}</ol>;
    case "listItem": return <li>{children}</li>;
    case "taskList": return <ul data-type="taskList">{children}</ul>;
    case "taskItem": return <li data-checked={a.checked}><span aria-label={a.checked?"Completed":"Open"}>{a.checked?"☑":"☐"}</span><div>{children}</div></li>;
    case "codeBlock": return <COMPONENTS.pre><code>{children}</code></COMPONENTS.pre>;
    case "table": return <div className={styles.tableWrap}><table><tbody>{children}</tbody></table></div>;
    case "tableRow": return <tr>{children}</tr>;
    case "tableHeader": case "tableCell": {
      const Cell = n.type==="tableHeader"?"th":"td";
      return <Cell rowSpan={a.rowspan} colSpan={a.colspan} data-tone={a.tone} style={{width:a.colwidth?.[0] || undefined}}>{children}</Cell>;
    }
  }
  for (const m of n.marks ?? []) {
    switch(m.type) {
      case "bold":result=<strong>{result}</strong>;break;
      case "italic":result=<em>{result}</em>;break;
      case "underline":result=<u>{result}</u>;break;
      case "strike":result=<s>{result}</s>;break;
      case "subscript":result=<sub>{result}</sub>;break;
      case "superscript":result=<sup>{result}</sup>;break;
      case "code":result=<code>{result}</code>;break;
      case "textStyle":result=<span style={{color:m.attrs?.color}}>{result}</span>;break;
      case "highlight":result=<mark style={{backgroundColor:m.attrs?.color}}>{result}</mark>;break;
      case "link": {
        const token=citationUrl.exec(m.attrs?.href)?.[1];
        result=token ? resolve(token) : <COMPONENTS.a href={m.attrs?.href}>{result}</COMPONENTS.a>;
        break;
      }
    }
  }
  return result;
}
export function PageDocument({doc,resolve}:{doc:JSONContent;resolve:Resolve}) {
  return <div data-testid="page-document" className={styles.document}>{draw(doc,resolve)}</div>;
}
