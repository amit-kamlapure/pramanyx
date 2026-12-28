// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Theme } from "@radix-ui/themes";
import { ExperienceContext, templates, useExperience } from "@/lib/profiles";
import { Sidebar } from "./PlatformNavigation";

afterEach(cleanup);

function Navigation({write=true, query=vi.fn()}:{write?:boolean;query?:()=>void}) {
  const defaults=useExperience();
  const profile=templates.find(p=>p.id==="all")!;
  return <ExperienceContext.Provider value={{...defaults,profile,allows:()=>true,
    canWrite:write,canAnalyze:write,canConnect:write}}>
    <Theme><Sidebar tab="home" selectedConn="sales" onNavigate={()=>{}}
      onData={()=>{}} onCanvas={()=>{}} onQuery={query}/></Theme>
  </ExperienceContext.Provider>;
}

it("keeps navigation sections open and places history immediately after SQL",()=>{
  render(<Navigation write={false}/>);
  expect(screen.queryByRole("button",{name:"New"})).toBeNull();
  for (const name of ["Data & SQL","Analytics","Business","AI","Admin"]) {
    expect(screen.getByRole("group",{name}).querySelector("a")).toBeTruthy();
    expect(screen.queryByRole("button",{name})).toBeNull();
  }
  for (const [name,rows] of Object.entries({
    "Data & SQL":["Catalog","SQL Editor","Query History","Saved queries"],
    "Business":["Semantic Layer","Ontology","Decision log"],
    "Analytics":["Data Canvas","Apps","Spreadsheets","Schedules & alerts"],
  })) {
    expect(Array.from(screen.getByRole("group",{name}).querySelectorAll("a"),a=>a.getAttribute("aria-label"))).toEqual(rows);
  }
  const links=screen.getAllByRole("link");
  const index=links.indexOf(screen.getByRole("link",{name:"SQL Editor"}));
  expect(links[index+1]).toBe(screen.getByRole("link",{name:"Query History"}));
});

it("offers the allowed creation actions in a keyboard-accessible flyout",async()=>{
  const query=vi.fn();
  render(<Navigation query={query}/>);
  fireEvent.keyDown(screen.getByRole("button",{name:"New"}),{key:"ArrowDown"});
  await screen.findByRole("menuitem",{name:"Add or upload data"});
  expect(screen.getAllByRole("menuitem").map(item=>item.textContent)).toEqual([
    "Add or upload data","SQL query","Data Canvas","Page","Schedule","Monitor","Agent","Briefing schedule",
  ]);
  expect(screen.queryByText("More")).toBeNull();
  expect(query).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("menuitem",{name:"SQL query"}));
  expect(query).toHaveBeenCalledTimes(1);
});


it("dismisses a pending Catalog hint on navigation and allows a later hover", async () => {
  render(<Navigation/>);
  const catalog = screen.getByRole("link",{name:"Catalog"});
  fireEvent.pointerMove(catalog,{pointerType:"mouse"});
  fireEvent.click(catalog);
  await new Promise(resolve => setTimeout(resolve, 650));
  expect(screen.queryByRole("tooltip")).toBeNull();
  fireEvent.pointerLeave(catalog);
  fireEvent.focus(catalog);
  expect(await screen.findByRole("tooltip")).toBeTruthy();
  fireEvent.click(catalog);
  expect(screen.queryByRole("tooltip")).toBeNull();
});
