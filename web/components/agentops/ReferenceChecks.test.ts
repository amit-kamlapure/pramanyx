import { expect, it } from "vitest";
import { checkReference } from "./ReferenceChecks";
const data = [JSON.stringify([["month","sum","count"], ['["March","123.45",4]','["April",200,8]']])];
const reference = {label:"Monthly",columns:["month","sum"],rows:[["April",200],["March",123.45]]};
it("matches complete rows by label even if order or numeric encoding varies",()=>{
  expect(checkReference(data,reference)).toBe(true);
  for (const rows of [[["March",200],["April",123.45]],[["April",200]],[["April",200],["April",200]],[["March",123.46],["April",200]]]) {
    expect(checkReference(data,{...reference,rows})).toBe(false);
  }
});
it("rejects empty and malformed reference checks",()=>{
  expect(()=>checkReference(data,{...reference,rows:[]})).toThrow();
  expect(()=>checkReference(data,{...reference,columns:["month","month"]})).toThrow();
  expect(checkReference(data,{...reference,columns:["month","value"]})).toBe(false);
});
