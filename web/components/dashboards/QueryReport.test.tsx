// @vitest-environment jsdom
import { it, vi, expect, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@/lib/testing";
import { initialReport } from "@/lib/dashboards/queryReport";
import { QueryReport } from "./QueryReport";

const f = vi.hoisted(()=>({assign:vi.fn(),ask:vi.fn(),can:vi.fn(),draft:vi.fn(),editable:vi.fn()}));
vi.mock("@/lib/profiles",()=>({useExperience:()=>({ready:true,allows:f.can})}));
vi.mock("@/lib/askSubject",()=>({askAbout:f.ask}));
vi.mock("@/lib/api",()=>({
  getGroups:async()=>({groups:[{name:"Trading",kind:"function"}]}),
  getMetricCatalogue:async()=>({metrics:[{name:"sales",label:"Sales",schema:"retail",editable:f.editable(),state:"proposed",sql:"select sum(sales) from retail"}]}),
  materialiseMetric:f.draft, setMetricOwner:f.assign,
}));
vi.mock("@/components/charts/vega/VegaChart",()=>({VegaChart:()=>null}));
const props = {
  title:"Sales",connectionId:"test",schema:"retail",sql:"SELECT day, store, sales FROM retail",
  answer:{columns:["day","store","sales"],rows:[1,2,3,4].map(n=>["2026-01-0"+n,"Main",n]),byColumn:null,unfollowed:[]},
  mapping:{...initialReport,metric:JSON.stringify(["retail","sales"]),label:"day",value:"sales",dimensions:["store"]},
};
beforeEach(()=>{vi.clearAllMocks();f.can.mockReturnValue(true);f.editable.mockReturnValue(true);f.assign.mockResolvedValue({owner:"Trading"});});
it("uses the active drill for Ask, returns to the original and assigns a selected metric only after confirmation",async()=>{
  render(<QueryReport {...props}/>);
  fireEvent.click(screen.getByText("By store"));
  fireEvent.click(screen.getByText("Ask about this"));
  expect(f.ask).toHaveBeenCalledWith(expect.objectContaining({kind:"query",connectionId:"test",sql:props.sql,title:expect.stringContaining("by store")}));
  fireEvent.click(screen.getByText("Back to report"));
  fireEvent.click(screen.getByText("Assign owner"));
  const team=await screen.findByText("Trading");
  expect(f.assign).not.toHaveBeenCalled();
  fireEvent.click(team);
  await waitFor(()=>expect(f.assign).toHaveBeenCalledWith("sales","test","Trading","retail"));
  expect(f.draft).not.toHaveBeenCalled();
  expect(await screen.findByText(/Owner · Trading/)).toBeTruthy();
});
it("withholds the actions for a restricted reader and refuses incomplete aggregates",()=>{
  f.can.mockReturnValue(false);
  const {rerender}=render(<QueryReport {...props}/>);
  expect(screen.queryByText("Assign owner")).toBeNull();
  expect(screen.queryByText("Ask about this")).toBeNull();
  rerender(<QueryReport {...props} answer={{...props.answer,truncated:true}}/>);
  expect(screen.getByRole("status")).toHaveTextContent("row limit");
  expect(screen.queryByText("By store")).toBeNull();
});

it("keeps the proposed metric scoped and retries only the failed owner write",async()=>{
  f.editable.mockReturnValue(false);
  f.assign.mockRejectedValueOnce(new Error("Permission denied"));
  render(<QueryReport {...props}/>);
  fireEvent.click(screen.getByText("Assign owner"));
  const team=await screen.findByText("Trading");
  expect(f.draft).not.toHaveBeenCalled();
  fireEvent.click(team);
  expect(await screen.findByRole("alert")).toHaveTextContent("draft was saved");
  expect(f.draft).toHaveBeenCalledWith("test","sales","retail");
  fireEvent.click(team);
  expect(await screen.findByText(/Owner · Trading/)).toBeTruthy();
  expect(f.draft).toHaveBeenCalledTimes(1);
  expect(f.assign).toHaveBeenCalledTimes(2);
});
