import { describe, it, expect } from "vitest";
import { initialReport, queryReport, reportMapping } from "./queryReport";

const read = {
  title:"Revenue", sql:"select * from revenue", columns:["date","region","channel","amount","prior"],
  rows: [
    ["2026-02-04","South","App",50,12],
    ["2026-02-01","North","Web",10,8],
    ["2026-02-04","North","Web",15,9],
    ["2026-02-02","North","Web",20,9],
    ["2026-02-03","North","App",30,10],
  ],
};
const mapping = reportMapping.parse({...initialReport,label:"date",value:"amount",aggregation:"sum",dimensions:["region","channel"],unit:"EUR"});
describe("reports built from query rows",()=>{
  it("uses the latest date and only prior periods for the sample band",()=>{
    const f = queryReport(read,mapping).figures[0];
    expect(f.current).toBe(65);
    expect(f.current_text).toContain("€");
    expect(f.previous).toBe(30);
    expect(f.usual).toMatchObject({low:10,high:30,mean:20,n:3});
  });
  it("rejects duplicates without a defined rollup, insufficient history and invalid numbers",()=>{
    expect(()=>queryReport(read,{...mapping,aggregation:"unique"})).toThrow(/Several/);
    expect(()=>queryReport({...read,rows:read.rows.slice(0,3)},mapping)).toThrow(/earlier/);
    expect(()=>queryReport(read,{...mapping,value:"channel"})).toThrow(/numeric/);
    expect(()=>queryReport({...read,columns:[...read.columns,"amount"]},mapping)).toThrow(/distinct/);
  });
  it("drills only within the clicked scope without converting an absent period to zero",()=>{
    const r = queryReport(read,mapping,"channel",[{column:"region",value:"North"}]);
    expect(r.source.rows).toEqual([["Web",15,15],["App",null,30]]);
    expect(r.detail).toHaveLength(4);
    const missing = queryReport({...read,rows:read.rows.filter(r=>r[3]!==15)},mapping,"channel",[{column:"region",value:"North"}]);
    expect(missing.source.rows).toEqual([["Web",null,15],["App",null,30]]);
    expect(r.source.sql).toBe(read.sql);
  });
  it("uses the selected group and baselines for the same comparison as the report module",()=>{
    const config = {...mapping,kind:"compare" as const,label:"region",baseline:"prior"};
    const r = queryReport(read,config);
    expect(r.source.rows).toEqual([["South",50,12],["North",75,36]]);
    expect(r.block).toMatchObject({type:"compare",label:"segment",value:"current",compare:"baseline"});
    expect(queryReport(read,config,"channel",[{column:"region",value:"South"}]).source.rows).toEqual([["App",50,12]]);
  });
});
