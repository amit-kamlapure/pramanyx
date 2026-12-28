import { createContext } from "react";
import type { DiscoverPosition } from "@/components/discover/host";

// Carry only the requested destination across the fresh workspace and profile
// checks. Connection-bound readers must mount on the far side of those checks.
export type CoworkerSwitch = {
  connection: string; scope: string; destination: string; position?: DiscoverPosition;
  agent?: string; question?: string;
};
export const PendingCoworkerSwitch = createContext<{ current: CoworkerSwitch | null } | null>(null);
