import { createContext, useContext, useEffect } from "react";

// A page with its own picker supplies the connection to Ask, the rail and the status strip.
export const RouteConnection = createContext<((conn: string) => void) | null>(null);

export function useRouteConnection(conn: string) {
  const select = useContext(RouteConnection);
  useEffect(() => { select?.(conn); }, [select, conn]);
}
