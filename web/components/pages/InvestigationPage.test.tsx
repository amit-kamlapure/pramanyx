// @vitest-environment jsdom
import { expect, it } from "vitest";
import { DEEP_RUN_KIND } from "@/lib/api";
import { analysisSeed } from "./InvestigationPage";

it("seeds a reviewable report without failed, withheld or raw findings", () => {
  const seed = analysisSeed({question:"Count orders?",headline:null,connection_id:"retail",kind:DEEP_RUN_KIND,
    started_at:"",completed_at:"",agent_id:"",status:"complete",id:"a&b"},
    {headline:"Orders", executive_summary:"Review [this](https://example.org)", data_gaps:["Missing dates"],
      withheld:[{from:"sales",text:"Private"}],phases:[
        {status:"complete",phase_name:"Totals",phase_id:"a",findings:[
          {claim:"300 orders",sql:"Private SQL"},{claim:"Private",error:"invalid"}]},
        {status:"failed",phase_name:"Private",phase_id:"b",summary:"Private"}]});
  expect(seed.sources).toEqual(["/?tab=recents&conn=retail&inspect_run=a%26b"]);
  expect(seed.body).toContain("300 orders");
  expect(seed.body).toContain("Missing dates");
  expect(seed.body).not.toContain("Private");
  expect(seed.body).not.toContain("[this](");
});
