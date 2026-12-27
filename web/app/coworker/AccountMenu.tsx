"use client";

import { Popover } from "@radix-ui/themes";
import { useEffect, useState } from "react";
import { AuthControl } from "@/components/AuthControl";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { SelectField } from "@/components/ui/select";
import { toast } from "@/components/ui/toast";
import { useExperience } from "@/lib/profiles";
import styles from "./Coworker.module.css";

type Choice = { id: string; name: string };

export function AccountMenu({ expanded, spaces, choices, conn, onConnection, onSettings }: {
  expanded: boolean; spaces: Choice[]; choices: Choice[]; conn: string;
  onConnection: (id: string) => void; onSettings: () => void;
}) {
  const { actor, workspace, allows } = useExperience();
  const [open, setOpen] = useState(false);
  // Close the portal when its anchor moves into or out of the mobile drawer.
  useEffect(() => { setOpen(false); }, [expanded]);
  const space = spaces.find(s => s.id === workspace)?.name;
  const connection = choices.find(c => c.id === conn)?.name;
  async function copyIds() {
    try {
      await navigator.clipboard.writeText([`Workspace: ${workspace}`, ...(conn ? [`Connection: ${conn}`] : [])].join("\n"));
      toast.success(conn ? "Workspace and connection IDs copied" : "Workspace ID copied");
    } catch { toast.error("Couldn’t copy IDs. Check clipboard access."); }
  }

  return <footer className={styles.footer}>
    <AuthControl renderAccount={(email, logout) => {
      const name = email || actor || "Local account";
      const context = [space, connection].filter(Boolean).join(" · ") || "Workspace";
      return <Popover.Root open={open} onOpenChange={setOpen}>
        <Popover.Trigger>
          <Button variant="ghost" style={{justifyContent: "flex-start"}} className={styles.identity} aria-label={`Account and workspace, ${name}, ${context}`}
            title={`${name} · ${context}`}>
            <span className="aug-avatar">{name.charAt(0).toUpperCase()}</span>
            {expanded && <span className={styles.who}><span>{name}</span><small>{context}</small></span>}
          </Button>
        </Popover.Trigger>
        <Popover.Content side="top" align="start" size="2" sideOffset={6}
          aria-label="Account and workspace" className={styles.account}>
          <strong>{name}</strong>
          <label>Workspace
            <SelectField aria-label="Workspace" value={workspace} disabled={spaces.length < 2}
              onChange={e => {
                const id = e.target.value;
                if (id && id !== workspace && spaces.some(s => s.id === id)) {
                  window.location.assign("/coworker?" + new URLSearchParams({workspace_id: id}));
                }
              }}>
              {spaces.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}
            </SelectField>
          </label>
          <label>Connection
            <SelectField aria-label="Connection" value={conn} disabled={!choices.length}
              onChange={e => {
                const next = e.target.value;
                if (next && next !== conn) { setOpen(false); onConnection(next); }
              }}>
              {!conn && <option value="">Choose connection</option>}
              {choices.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
            </SelectField>
          </label>
          <div className={styles.actions}>
            {workspace && <Button variant="ghost" style={{justifyContent: "flex-start"}} onClick={copyIds}><Icon name="copy" />Copy IDs</Button>}
            {allows("settings") && conn && <Button variant="ghost" style={{justifyContent: "flex-start"}} onClick={() => { setOpen(false); onSettings(); }}>
              <Icon name="settings" />Customizations
            </Button>}
          </div>
          {logout}
        </Popover.Content>
      </Popover.Root>;
    }} />
  </footer>;
}
