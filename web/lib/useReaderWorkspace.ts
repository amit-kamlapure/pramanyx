"use client";

import { useEffect, useState } from "react";
import { getActiveWorkspace, WORKSPACE_EVENT } from "@/lib/workspace";
import { AUTH_EXPIRED_EVENT } from "@/lib/auth";

/** A null scope means this tab's reader changed. Discard any private state until remount. */
export function useReaderWorkspace(): string | null {
  const [workspace, setWorkspace] = useState(getActiveWorkspace);
  const [expired, setExpired] = useState(false);
  useEffect(() => {
    const sync = () => setWorkspace(getActiveWorkspace());
    const expire = () => setExpired(true);
    const accountChanged = (event: StorageEvent) => {
      if (!event.key || event.key === "pramanyx_signed_in") expire();
    };
    sync();
    window.addEventListener(WORKSPACE_EVENT, sync);
    window.addEventListener(AUTH_EXPIRED_EVENT, expire);
    window.addEventListener("storage", accountChanged);
    return () => {
      window.removeEventListener(WORKSPACE_EVENT, sync);
      window.removeEventListener(AUTH_EXPIRED_EVENT, expire);
      window.removeEventListener("storage", accountChanged);
    };
  }, []);
  return expired ? null : workspace;
}
