"use client";

import { useState } from "react";
import { useEditorState, type Editor, type JSONContent } from "@tiptap/react";
import { Button } from "@/components/ui/button";
import { ink, tones, wash, PageDocument } from "./pageDocument";
import styles from "./PageTools.module.css";

type Tone = (typeof tones)[number];
const hold = (e: React.MouseEvent) => e.preventDefault();

function Swatches({label,apply}:{label:string;apply:(color?:Tone)=>void}) {
  return <div role="group" aria-label={label} className={styles.swatches}>
    <span>{label}</span>
    {tones.map(t => <Button key={t} size="icon-xs" variant="ghost" aria-label={label+" "+t} title={label+" "+t}
      onMouseDown={hold} onClick={()=>apply(t)}>
      <span className={styles.swatch} style={{background:ink(t)}}/>
    </Button>)}
    <Button size="xs" variant="ghost" aria-label={"Clear "+label} onMouseDown={hold} onClick={()=>apply()}>Reset</Button>
  </div>;
}

export function FormatOptions({editor}:{editor:Editor}) {
  const active = useEditorState({editor,selector:({editor:e})=>({
    ...Object.fromEntries(["underline","strike","superscript","subscript","taskList","blockquote"].map(m=>[m,e.isActive(m)])),
    ...Object.fromEntries(["left","center","right","justify"].map(m=>[m,e.isActive({textAlign:m})])),
  })});
  const run = ()=>editor.chain().focus();
  const actions = [
    ["Underline","underline",()=>run().toggleUnderline().run()],
    ["Strikethrough","strike",()=>run().toggleStrike().run()],
    ["Superscript","superscript",()=>run().unsetSubscript().toggleSuperscript().run()],
    ["Subscript","subscript",()=>run().unsetSuperscript().toggleSubscript().run()],
    ["Checklist","taskList",()=>run().toggleTaskList().run()],
    ["Quote","blockquote",()=>run().toggleBlockquote().run()],
  ] as const;
  return <div className={styles.format} onMouseDown={hold}>
    <div className={styles.line}>
      {actions.map(([label,key,act])=><Button key={key} variant="ghost" size="xs" aria-pressed={active[key]} onClick={act}>{label}</Button>)}
      <Button variant="ghost" size="xs" onClick={()=>run().setHorizontalRule().run()}>Divider</Button>
      <Button variant="ghost" size="xs" onClick={()=>run().unsetAllMarks().unsetTextAlign().run()}>Clear formatting</Button>
    </div>
    <div className={styles.line}>
      <span>Align</span>
      {["Left","Center","Right","Justify"].map(m=><Button variant="ghost" size="xs" key={m}
        aria-pressed={active[m.toLowerCase()]} onClick={()=>run().setTextAlign(m.toLowerCase()).run()}>{m}</Button>)}
    </div>
    <div className={styles.line}>
      <Swatches label="Text color" apply={t=>t?run().setColor(ink(t)).run():run().unsetColor().run()}/>
      <Swatches label="Highlight" apply={t=>t?run().setHighlight({color:wash(t)}).run():run().unsetHighlight().run()}/>
    </div>
    <div className={styles.line}>
      <span>Callout</span>
      {(["Information","Success","Warning","Risk"] as const).map((m,i)=>
        <Button variant="ghost" key={m} size="xs" data-tone={tones[i]} onClick={()=>{
          const chain=run();
          if (!editor.isActive("blockquote")) chain.setBlockquote();
          chain.updateAttributes("blockquote",{tone:tones[i]}).run();
        }}>{m}</Button>)}
      <Button variant="ghost" size="xs" onClick={()=>run().unsetBlockquote().run()}>Remove callout</Button>
    </div>
  </div>;
}

export function CellOptions({editor}:{editor:Editor}) {
  return <>
    <Button size="xs" variant="ghost" onClick={()=>editor.chain().focus().toggleHeaderRow().run()}>Header row</Button>
    <Button size="xs" variant="ghost" onClick={()=>editor.chain().focus().toggleHeaderColumn().run()}>Header column</Button>
    <Button size="xs" variant="ghost" disabled={!editor.can().mergeCells()}
      onClick={()=>editor.chain().focus().mergeCells().run()}>Merge cells</Button>
    <Button size="xs" variant="ghost" disabled={!editor.can().splitCell()}
      onClick={()=>editor.chain().focus().splitCell().run()}>Split cell</Button>
    <Swatches label="Cell color" apply={t=>editor.chain().focus().setCellAttribute("tone",t ?? null).run()}/>
  </>;
}

const p = (text=""):JSONContent=>({type:"paragraph",content:text?[{type:"text",text}]:[]});
const heading = (text:string):JSONContent=>({...p(text),type:"heading",attrs:{level:2}});
const panel = (tone:Tone, text:string):JSONContent=>({type:"blockquote",attrs:{tone},content:[p(text)]});
const tasks = (...lines:string[]):JSONContent=>({type:"taskList",content:lines.map(line=>({type:"taskItem",attrs:{checked:false},content:[p(line)]}))});
function matrix(rows:string[][],colors:Tone[][]=[]):JSONContent {
  return {type:"table",content:rows.map((cells,r)=>({type:"tableRow",content:cells.map((value,c)=>({
    type:!r||!c?"tableHeader":"tableCell",attrs:{tone:colors[r-1]?.[c-1]??null},content:[p(value)],
  }))}))};
}
const templates = [
  {id:"priority",name:"Prioritization matrix",summary:"Rank work by impact and effort.", blocks:[
    panel("blue","Start with the outcome. Place each idea where its expected impact meets the work required."),
    heading("Impact and effort"),
    matrix([["Impact","Low effort","Medium effort","High effort"],["High","Do first","Plan next","Assess trade-offs"],
      ["Medium","Quick wins","Schedule","Revisit"],["Low","If time allows","Defer","Avoid"]],
      [["green","green","amber"],["green","amber","red"],["amber","red","red"]]),
    heading("Next steps"),tasks("Choose the first priority","Assign an owner and a review date"),
  ]},
  {id:"decision",name:"Decision record",summary:"Capture evidence, choices and follow-up.",blocks:[
    heading("Decision"),panel("green","Record the agreed outcome."),heading("Options"),
    matrix([["Option","Benefits","Risks"],["A","",""],["B","",""]]),heading("Next steps"),tasks("Assign an owner","Review the result"),
  ]},
  {id:"analysis",name:"Deep analysis brief",summary:"Organize questions, evidence and risks.",blocks:[
    heading("Question"),p(),heading("Evidence"),matrix([["Measure","Baseline","Current"],["","",""]]),
    panel("amber","What might change the interpretation?"),heading("Recommendations"),p(),
  ]},
  {id:"onboarding",name:"Team onboarding",summary:"Share key resources and a plan for the first week.",blocks:[
    heading("Quick links"),panel("blue","Add the team directory, working agreements and help channels."),
    heading("First week"),tasks("Meet the team","Confirm access","Review the first assignment"),
    {type:"horizontalRule"},heading("First month"),p(),
  ]},
];

export function Templates({editor,finish}:{editor:Editor;finish:()=>void}) {
  const [selected,select]=useState(0);
  const current=templates[selected];
  return <div className={styles.templates}>
    <div className={styles.choices}>
    {templates.map((t,i)=><Button size="sm" variant="ghost" key={t.id} aria-pressed={i===selected}
      onClick={()=>select(i)}>{t.name}</Button>)}
    </div>
    <div className={styles.preview} role="region" aria-label="Template preview" key={current.id}>
      <PageDocument doc={{type:"doc",content:current.blocks}} resolve={()=>null}/>
    </div>
    <div className={styles.line}>
      <span>{current.summary}</span>
      <Button size="sm" onMouseDown={hold} onClick={()=>{
        // Preserve all existing work, including the selection.
        const content = [...current.blocks,p()];
        if (editor.isEmpty) editor.chain().setContent({type:"doc",content}).focus("end").run();
        else editor.chain().insertContentAt(editor.state.doc.content.size,content).focus("end").run();
        finish();
      }}>{editor.isEmpty?"Use template":"Append template"}</Button>
    </div>
  </div>;
}
