// @vitest-environment jsdom
import { expect, it, vi } from "vitest";
import { change, fireEvent, render, screen } from "@/lib/testing";
import { PointAnalysisContext, PointAnalysis, Opinions, selectedRow } from "./PointAnalysis";
import type { Post } from "./ChannelMessages";

const source:Post={id:"saved",at:"2026-12-25",revision:0,ref:"room",text:"Weekly",sender:"agent:A",by:"me",reply_to:"root"};
const grid={columns:["date","revenue"],rows:[["2026-12-19",100],["2026-12-20",200]]};
const agents=["A","B"].map(id=>({id,name:id,handle:id,purpose:id}));
const run=vi.fn(async()=>true);
const button=(name:string)=>screen.getByRole("button",{name});
function mount(team=false) {
  run.mockClear();
  render(<PointAnalysisContext.Provider value={{agents:team?agents:[agents[0]],team,busy:false,run}}>
    <PointAnalysis grid={grid} post={source} selection={1} select={()=>{}}/>
  </PointAnalysisContext.Provider>);
}

it("identifies chart marks and refuses ambiguous group selections",()=>{
  expect(selectedRow(grid,{date:Date.parse("2026-12-20"),revenue:200},"line")).toBe(1);
  expect(selectedRow({columns:["region","sales"],rows:[["US",1],["US",2]]},{region:"US"},"bar")).toBe(-1);
});
it("sends references only and keeps a DM private",()=>{
  mount();
  expect(screen.queryByText("Team note")).toBeNull();
  change(screen.getByLabelText("Compare with"),{target:{value:"0"}});
  fireEvent.click(button("Compare saved values"));
  expect(run).toHaveBeenCalledWith("root",{source:"saved",row:1,column:1,baseline:0},"Compare these saved values.",["A"]);
});
it("pairs a breakdown group with only its selected dollar amount",()=>{
  const data={columns:["Country","2026-12-20","2026-12-19","Change (USD)"],rows:[["China",13483.92,7124.77,6359.15]]};
  render(<PointAnalysisContext.Provider value={{agents,team:false,busy:false,run}}>
    <PointAnalysis grid={data} post={source} selection={0} select={()=>{}}/>
  </PointAnalysisContext.Provider>);
  expect(screen.getByLabelText("Selected point").textContent).toMatch(/China\s*·\s*\$6,359.15/);
  change(screen.getByLabelText("Measure"),{target:{value:"1"}});
  expect(screen.getByLabelText("Selected point").textContent).toMatch(/China\s*·\s*\$13,483.92/);
});
it("offers live breakdowns only for a pair on a private briefing",()=>{
  const post={...source,origin:{source:"Slack briefing",at:"now",question:"Revenue",connection:"c",schema:"s",figures:[]}};
  const tree=(team:boolean)=><PointAnalysisContext.Provider value={{agents,team,busy:false,run}}>
    <PointAnalysis grid={grid} post={post} selection={1} select={()=>{}}/>
  </PointAnalysisContext.Provider>;
  const view=render(tree(false));
  expect(screen.queryByText("By country")).toBeNull();
  change(screen.getByLabelText("Compare with"),{target:{value:"0"}});
  fireEvent.click(button("By country"));
  expect(run).toHaveBeenLastCalledWith("root",{source:"saved",row:1,column:1,baseline:0},
    "Compare revenue by country for these two days.",["A"]);
  view.rerender(tree(true));
  expect(screen.queryByText("By acquisition channel")).toBeNull();
});
it("allows a team to request two opinions or simply post an annotation",()=>{
  mount(true);
  change(screen.getByLabelText("Second opinion"),{target:{value:"B"}});
  change(screen.getByLabelText("Analysis question"),{target:{value:"Why?"}});
  fireEvent.click(button("Ask both analysts"));
  expect(run).toHaveBeenCalledWith("root",expect.anything(),"Why?",["A","B"]);
  fireEvent.click(button("Team note"));
  change(screen.getByLabelText("Point note"),{target:{value:"Check promotions"}});
  fireEvent.click(button("Post note"));
  expect(run).toHaveBeenLastCalledWith("root",expect.anything(),"Check promotions",[]);
});
it("only compares verified replies to the same point in the same thread",()=>{
  const q={...source,id:"q1",text:"Why?",sender:"me",point:{source:"saved",row:1,column:1},
    evidence:{field:"revenue",cells:[],at:"now",scope:"week",warnings:[]}};
  const a:Post={...source,id:"a",agent:"a",answer_to:"q1",method:"analysis",text:"Result A"};
  const b:Post={...a,id:"b",agent:"b",answer_to:"q2",text:"Result B",sender:"agent:B"};
  const other={...q,id:"q2"};
  const posts=[q,a,other,b];
  const view=render(<Opinions posts={posts} answer={b}/>);
  expect(screen.getByText("Result A")).toBeInTheDocument();
  view.rerender(<Opinions posts={[q,{...a,unverified:true},other,b]} answer={b}/>);
  expect(screen.queryByText("Result A")).toBeNull();
  view.rerender(<Opinions posts={[q,a,{...other,reply_to:"another"},b]} answer={b}/>);
  expect(screen.queryByText("Result B")).toBeNull();
});
