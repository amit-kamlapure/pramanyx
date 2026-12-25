"use client";

import { useState } from "react";
import { askConfirm } from "@/components/ui/confirm";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { MUTED, ROW } from "@/components/clarity/kit";
import { getApiBase } from "@/lib/config";
import { formatDateTime } from "@/lib/format";

type Settings = {
  revision: string; hook_path: string; webhook: boolean; mcp: boolean; tool: string;
  origin: string; account: string; key_once?: string;
  doctype?: string; channel?: string;
  latest?: { kind: string; received: string; count: number };
};

export function IntegrationMirrorChannels({ id, provider, column }: {
  id: string; provider: string; column: string;
}) {
  const stripe = provider === "stripe";
  const frappe = provider === "frappe";
  const [open, setOpen] = useState(false);
  const [settings, setSettings] = useState<Settings>();
  const [secret, setSecret] = useState("");
  const [origin, setOrigin] = useState("");
  const [account, setAccount] = useState(stripe ? "test" : "");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const url = getApiBase() + "/integrations/mirrors/" + encodeURIComponent(id);

  async function request(action?: string) {
    setBusy(true);
    setError("");
    const body = action === "enable_webhook" ? { action, secret, origin, account } : { action };
    setSecret("");
    try {
      const response = await fetch(url, action ? {
        method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...body, revision: settings?.revision }),
      } : { cache: "no-store" });
      if (response.status === 409) {
        setSettings(undefined);
        setError("Channel settings changed. Reload status and review the current settings.");
        return;
      }
      if (!response.ok) throw new Error();
      const next: Settings = await response.json();
      setSettings(next);
      setOrigin(next.origin || origin);
      setAccount(next.account || account);
    } catch {
      setSettings(undefined);
      setError("Settings unavailable. Check administrator access, the installation and the provider settings.");
    } finally {
      setBusy(false);
    }
  }

  return <div className="grid gap-2">
    <div style={ROW}>
      <Button size="sm" variant="secondary" disabled={busy} onClick={() => {
        if (!open) void request();
        else { setSettings(undefined); setSecret(""); setError(""); }
        setOpen(!open);
      }}>{open ? "Close channels" : "MCP and signed webhooks"}</Button>
      {open && <Button size="sm" variant="secondary" disabled={busy} onClick={() => request()}>Reload status</Button>}
    </div>
    {error && <p role="alert">{error}</p>}
    {open && settings && <fieldset disabled={busy} className="grid min-w-0 gap-2 text-xs [overflow-wrap:anywhere]">
      <strong>Read {column} with MCP · {settings.mcp ? "Enabled" : "Off"}</strong>
      <p style={MUTED}>One field on this record from the last Catalog sync. Use a direct Streamable HTTP client with your existing API authentication and workspace.</p>
      {settings.mcp && <p>{url}/mcp · {settings.tool}</p>}
      {settings.key_once && <div role="status">Copy the X-Mirror-Key header value now. It appears once.
        <Input aria-label="One-time MCP key" readOnly value={settings.key_once} onFocus={e => e.target.select()} />
      </div>}
      <div style={ROW}>
        <Button size="sm" onClick={() => request(settings.mcp ? "disable_mcp" : "enable_mcp")}>
          {settings.mcp ? "Disable MCP" : "Enable read-only MCP"}
        </Button>
        {settings.mcp && <Button size="sm" variant="secondary" onClick={async () => {
          if (await askConfirm({ title: "Rotate the MCP key?", confirm: "Rotate key",
            body: "The current key stops working immediately. Update connected clients with the new key shown once here." }))
            void request("rotate_mcp");
        }}>Rotate MCP key</Button>}
      </div>
      <strong>Signed change notices · {settings.webhook ? "Enabled" : "Off"}</strong>
      <p style={MUTED}>Notices record changes. Use Sync now or enable background refresh in Business Fabric to update the mirror.</p>
      {settings.latest && <p>Last notice · {settings.latest.kind} · {formatDateTime(settings.latest.received)} · {settings.latest.count} received</p>}
      {frappe && <div className="grid gap-1">
        <p>In Frappe, create a Webhook for {settings.doctype} on_update. Choose POST and JSON, add a Content-Type header of application/json and turn on Enable Security. Use a unique Webhook Secret of at least 20 characters.</p>
        <p>Paste this JSON request body. Each document version counts once, even after a retry.</p>
        <pre className="whitespace-pre-wrap break-all select-all">{`{
  "channel": "${settings.channel}",
  "doctype": {{ doc.doctype | tojson }},
  "name": {{ doc.name | tojson }},
  "modified": {{ doc.modified | tojson }}
}`}</pre>
      </div>}
      {settings.webhook ? <>
        <p>{settings.origin}{settings.hook_path}</p>
        <div style={ROW}><Button size="sm" variant="secondary" onClick={() => request("disable_webhook")}>Disable webhook</Button></div>
      </> : <>
        <label>Public HTTPS origin
          <Input placeholder="https://api.example.com" value={origin} onChange={e => setOrigin(e.target.value)} />
        </label>
        <p>Register this URL for {stripe ? "Stripe account events" : frappe ? "Frappe signed notices" : "HubSpot v3 signed events"} · {origin.replace(/\/+$/, "")}{settings.hook_path}</p>
        {stripe ? <label>Stripe mode
          <SelectField value={account} onChange={e => setAccount(e.target.value)}>
            <option value="test">Test</option><option value="live">Live</option>
          </SelectField>
        </label> : !frappe && <label>HubSpot portal ID<Input value={account} onChange={e => setAccount(e.target.value)} /></label>}
        <label>{stripe ? "Endpoint signing secret" : frappe ? "Frappe Webhook Secret" : "HubSpot app client secret"}
          <Input type="password" autoComplete="new-password" value={secret} onChange={e => setSecret(e.target.value)} />
        </label>
        <div style={ROW}><Button size="sm" disabled={!origin || (frappe ? secret.length < 20 : !account || !secret)} onClick={() => request("enable_webhook")}>
          Enable signed webhook
        </Button></div>
      </>}
    </fieldset>}
  </div>;
}
