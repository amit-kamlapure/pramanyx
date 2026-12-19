import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { getApiBase } from "@/lib/config";
import { testConnection, type Connection } from "@/lib/api";

export function SourceHandoff({ source, busy }: {
  source: Connection & { meta?: { source_owner?: string } }; busy: boolean;
}) {
  const [owner, assign] = useState(source.meta?.source_owner ?? "");
  const [contact, edit] = useState("");
  const [password, change] = useState("");
  const [pending, wait] = useState(false);
  const [message, show] = useState("");
  async function check(rotate: boolean) {
    wait(true);
    show("");
    change("");
    try {
      if (!rotate) {
        const result = await testConnection(source.id);
        show(result.ok ? "Saved connection verified." : "Saved connection failed.");
        return;
      }
      const response = await fetch(getApiBase() + "/connections/" + encodeURIComponent(source.id) + "/rotate-password", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password, contact: contact.trim() }),
      });
      if (response.ok) {
        assign((await response.json()).source_owner);
        edit("");
        show("Password verified and owner updated. Reload to review pipelines.");
      } else if (response.status === 400) {
        show("Replacement refused. Password and owner unchanged.");
      } else if (response.status === 403) {
        show("An organization administrator must rotate credentials.");
      } else {
        show("Reload to verify the current connection.");
      }
    } catch {
      show("Connection status unknown. Reload to verify.");
    } finally {
      wait(false);
    }
  }
  return <details>
    <summary className="cursor-pointer">Source owner · {owner || "Unassigned"}</summary>
    <div className="grid gap-3 mt-3">
      <p>Use the new password for the same PostgreSQL account. The owner is a contact and receives no new permissions.
        Pause schedules first. A changed credential creates a separate pipeline history.</p>
      <label>Next source owner<Input maxLength={120} value={contact} disabled={pending} onChange={e => edit(e.target.value)} /></label>
      <label>New database password<Input type="password" autoComplete="new-password" value={password} disabled={pending}
        onChange={e => change(e.target.value)} /></label>
      <div className="flex gap-2">
        <Button disabled={busy || pending || !contact.trim() || !password} onClick={() => check(true)}>Rotate password</Button>
        <Button variant="secondary" disabled={busy || pending} onClick={() => check(false)}>Test saved connection</Button>
      </div>
      {message && <p role="status">{message}</p>}
    </div>
  </details>;
}
