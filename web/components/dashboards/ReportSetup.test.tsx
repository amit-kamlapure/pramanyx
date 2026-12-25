// @vitest-environment jsdom
import { fireEvent, render, screen } from "@/lib/testing";
import { expect, it, vi } from "vitest";
import { reportDashboard } from "@/lib/dashboards/start";
import { setProps } from "@/lib/dashboards/edit";
import { checkDashboardSpec } from "@/lib/dashboards/rules";
import type { BriefingEdition } from "@/lib/api";
import { ReportContent, ReportSnapshot } from "./ReportContent";
import { ReportSetup } from "./ReportSetup";

vi.mock("@/lib/profiles", async importOriginal => ({
  ...(await importOriginal<typeof import("@/lib/profiles")>()),
  useExperience: () => ({ ready:true, workspace:"sales", allows:()=>true }),
}));

it("configures a report inside the app and renders the saved spec without the personal store", async () => {
  const set=vi.fn();
  const setup=render(<ReportSetup label="Report" connectionId="orders" set={set} />);
  fireEvent.click(screen.getByRole("button",{name:"Configure report"}));
  const apply=await screen.findByRole("button",{name:"Apply to app"});
  expect(apply).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Report title"),{target:{value:"Order volume"}});
  fireEvent.change(screen.getByLabelText("Story"),{target:{value:"Orders fell this week."}});
  fireEvent.click(apply);
  const spec=reportDashboard("Orders");
  const key=Object.keys(spec.elements).find(k=>spec.elements[k].type==="ReportView")!;
  const saved=setProps(spec,key,set.mock.calls[0][0]);
  expect(checkDashboardSpec(saved).issues).toEqual([]);
  const props=JSON.parse(JSON.stringify(saved.elements[key].props));
  expect(props.element).toBeUndefined();
  setup.unmount();
  const view=render(<ReportContent connectionId="orders" {...props}/>);
  expect(await screen.findByRole("heading",{name:"Order volume"})).toBeTruthy();
  expect(screen.getByText("Orders fell this week.")).toBeTruthy();
  view.rerender(<ReportContent connectionId="other" {...props}/>);
  expect(screen.queryByText("Orders fell this week.")).toBeNull();
});

it("only uses an authorised snapshot for its exact edition and reader", () => {
  const report = {kind:"brief", connection:"orders", workspace:"sales", schema:"main", reader:"sales",
    range:{preset:"last_week"}, item:"lead", stamp:"written", view:"original"} as const;
  const edition = {built:true, generated_at:"written", period:{period:"week"}, blocks:[{id:"lead",type:"lead",text:"Team results"}]} as unknown as BriefingEdition;
  const snapshot = {edition, reports:[report], renderBlocks:vi.fn(()=> <span>Team results</span>)};
  const show = (change:Partial<Record<string,string>>)=><ReportSnapshot.Provider value={snapshot}>
    <ReportContent connectionId="orders" report={{...report,...change}} label="Weekly"/>
  </ReportSnapshot.Provider>;
  const view = render(show({}));
  expect(screen.getByText("Team results")).toBeTruthy();
  for (const change of [{workspace:"elsewhere"},{connection:"other"},{stamp:"newer"},{reader:"finance"},{schema:"external"}]) {
    view.rerender(show(change));
    expect(screen.queryByText("Team results")).toBeNull();
  }
  expect(snapshot.renderBlocks).toHaveBeenCalledTimes(1);
});
