import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@/lib/testing";
import { StockTransfer } from "./StockTransfer";

afterEach(cleanup);

const common = { sku:"A", unit:"box", eligible:true, promises:[], balance_field:null, currency:"USD", unit_cost:"1.50" };
const a = {...common, kind:"Warehouse", id:"A", balance:21, replenishes:"B"};
const b = {...common, kind:"Store", id:"B", balance:3, replenishes:null};
const item = {stock:[a,b], transfers:[], fields:{}, revision:7, id:"test"};
const transfer = {origin:"A", destination:"B", units:10};
const scenario = {request:transfer, cost:"15.00", currency:"USD",
  origin:{location:a,before:21,after:11,affected:[]},
  destination:{location:b,before:3,after:13,affected:[{id:"C", units:8, short_before:5, short_after:0}]}};
const props = {item, writable:true, send:vi.fn(), request:async <T,>()=>({scenario,revision:7,preview_token:"p"} as T)};

it("previews ten units without writing and pins only a rechecked request", async()=>{
  render(<StockTransfer {...props}/>);
  fireEvent.click(screen.getByText("Preview transfer"));
  expect(await screen.findByText(/short 5 → 0/)).toBeTruthy();
  expect(props.send).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Recheck and pin preview"));
  expect(props.send).toHaveBeenCalledWith("pin_transfer",{transfer,preview_token:"p"});
  fireEvent.change(screen.getByLabelText("Units"),{target:{value:"11"}});
  expect(screen.queryByText(/Transfer cost/)).toBeNull();
});

it("does not offer a pin for a changed review", async()=>{
  render(<StockTransfer {...props} item={{...item,revision:8}}/>);
  fireEvent.click(screen.getByText("Preview transfer"));
  expect(await screen.findByRole("alert")).toBeTruthy();
  expect(screen.queryByText("Recheck and pin preview")).toBeNull();
});

it("exposes only pinned outcomes in the historical view",()=>{
  render(<StockTransfer {...props} writable={false} item={{...item,transfers:[{scenario,revision:7}]}}/>);
  expect(screen.queryByText("Preview transfer")).toBeNull();
  expect(screen.queryByText("Save location")).toBeNull();
  expect(screen.getByText(/Pinned preview #7/)).toBeTruthy();
});
