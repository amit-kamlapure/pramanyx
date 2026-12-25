"use client";
import { lazy, Suspense, type ComponentProps } from "react";
const Setup=lazy(()=>import("../dashboards/ReportSetup").then(m=>({default:m.ReportSetup})));
export function ReportSetup(props:ComponentProps<typeof Setup>){
  return <Suspense fallback="Loading setup…"><Setup {...props}/></Suspense>;
}
