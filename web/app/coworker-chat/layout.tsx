import type { Metadata } from "next";
import type { ReactNode } from "react";
import { coworkerTitle } from "@/lib/tabTitle";

export const metadata: Metadata = { title: { absolute: coworkerTitle } };

export default function CoworkerLayout({ children }: { children: ReactNode }) {
  return children;
}
