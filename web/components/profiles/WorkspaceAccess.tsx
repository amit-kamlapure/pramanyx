"use client";

import { AuthControl } from "@/components/AuthControl";
import { CoworkerMark, CoworkerName, PramanyxLogo } from "@/components/ui/brand";
import { Button } from "@/components/ui/button";

export const NEED_WORKSPACE = "Ask an organization administrator to give you access to a workspace.";

/** A signed reader has no workspace or lost access during a session. */
export function WorkspaceAccess({ coworker = false, retry, message = NEED_WORKSPACE }: {
  coworker?: boolean;
  retry: () => void;
  message?: string;
}) {
  return (
    <main className="grid min-h-dvh place-items-center p-6" aria-labelledby="workspace-access-title">
      <section className="flex max-w-sm flex-col items-center gap-4 text-center">
        {coworker ? <span className="inline-flex items-center gap-2">
          <CoworkerMark size={27} /><CoworkerName height={22} />
        </span> : <PramanyxLogo height={22} />}
        <h1 id="workspace-access-title" className="aug-fs-lg mt-3 font-semibold">Workspace access needed</h1>
        <p className="aug-fs-sm max-w-xs leading-relaxed" style={{ color: "var(--t2)" }} role="status">
          {message}
        </p>
        <div className="flex flex-wrap items-center justify-center gap-3 pt-2">
          <Button onClick={retry}>Retry</Button>
          <AuthControl />
        </div>
      </section>
    </main>
  );
}
