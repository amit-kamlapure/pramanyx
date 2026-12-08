"use client";

/**
 * Under a Slack bot: what its Slack app was GRANTED against what the manifest Pramanyx renders for it asks for.
 *
 * Measured 2026-12-08: an app created from an older manifest ran 4 permissions short for weeks — no asker names, its
 * channel reading refused — and nothing here said so. Slack names an app's permissions on `auth.test`; the events it
 * is subscribed to cannot be read with a bot token, which this says, with the list, instead of implying they are fine.
 * The fix is always the same act: paste the manifest into the app at api.slack.com and reinstall it — so the manifest
 * is here to copy.
 */
import { useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { checkSlackBotPermissions, getSlackBotManifest, type SlackBotSummary, type SlackManifest } from "@/lib/api";
import { formatDateTime } from "@/lib/format";

const s = (n: number) => (n === 1 ? "" : "s");

/** The one line the row leads with. */
export function permissionsSaid(bot: SlackBotSummary): { text: string; amber: boolean } {
  const p = bot.permissions;
  if (!p || p.state === "unchecked") {
    return { text: "This Slack app's permissions have not been checked against the manifest yet.", amber: false };
  }
  if (p.state === "missing") {
    const n = p.missing.length;
    const costs = [...new Set(p.missing.map(m => m.why).filter(Boolean))];
    return {
      text: `This Slack app is missing ${n} permission${s(n)} (${p.missing.map(m => m.scope).join(", ")})`
        + (costs.length ? ` — ${costs.join("; ")}` : "")
        + ". Update it from the manifest, then reinstall it in Slack.",
      amber: true,
    };
  }
  return {
    text: `This Slack app has all ${p.expected_scopes.length} permissions the manifest asks for · checked ${formatDateTime(p.checked_at)}`,
    amber: false,
  };
}

export function SlackPermissionsRow({ bot, onChecked }: { bot: SlackBotSummary; onChecked: () => void | Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [open, setOpen] = useState(false);
  const [manifest, setManifest] = useState<SlackManifest | null>(null);
  const [copied, setCopied] = useState(false);
  const preRef = useRef<HTMLPreElement | null>(null);
  const p = bot.permissions;
  const said = permissionsSaid(bot);
  const json = manifest ? JSON.stringify(manifest.manifest, null, 2) : "";

  const check = async () => {
    setBusy(true); setErr("");
    try { await checkSlackBotPermissions(bot.id); await onChecked(); }
    catch (e) { setErr(e instanceof Error ? e.message : "The check failed"); }
    finally { setBusy(false); }
  };

  const toggle = async () => {
    const opening = !open;
    setOpen(opening);
    if (opening && !manifest) {
      try { setManifest(await getSlackBotManifest({ botId: bot.id })); }
      catch (e) { setErr(e instanceof Error ? e.message : "The manifest could not be rendered"); }
    }
  };

  const copy = () => {
    // The clipboard is refused in an unfocused tab or on a non-secure origin: then the JSON is selected for ⌘C.
    const selectIt = () => {
      const el = preRef.current;
      if (!el) return;
      const range = document.createRange();
      range.selectNodeContents(el);
      const sel = window.getSelection();
      sel?.removeAllRanges();
      sel?.addRange(range);
      setErr("Clipboard blocked by the browser — the JSON is selected, press ⌘C.");
    };
    if (!navigator.clipboard) { selectIt(); return; }
    navigator.clipboard.writeText(json).then(() => {
      setErr(""); setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    }).catch(selectIt);
  };

  return (
    <div data-testid="slack-permissions" style={{ marginTop: 6, paddingLeft: 38 }}>
      <div className="aug-fs-sm" style={{ display: "flex", gap: 8, alignItems: "center" }}>
        <span data-testid="slack-permissions-said" style={{ flex: 1, minWidth: 0, color: err || said.amber ? "var(--amb4)" : "var(--t2)" }}>
          {err || said.text}
        </span>
        <Button variant="outline" size="xs" aria-expanded={open} onClick={() => void toggle()}
          title="The manifest Pramanyx renders for this bot: every permission and event it needs">
          {open ? "Hide manifest" : "Show manifest"}
        </Button>
        <Button variant="outline" size="xs" disabled={busy} onClick={() => void check()}
          title="Ask Slack what this app is granted now. Nothing is posted.">
          {busy ? "Checking…" : !p || p.state === "unchecked" ? "Check now" : "Check again"}
        </Button>
      </div>
      {open && (
        <div data-testid="slack-permissions-manifest" style={{ marginTop: 8, display: "flex", flexDirection: "column", gap: 6 }}>
          {p && (
            <div className="aug-fs-sm" style={{ color: "var(--t2)" }}>
              {`Events the manifest sets (${p.events.length}): ${p.events.join(", ")}. ${p.events_note}`}
            </div>
          )}
          {manifest && (
            <>
              <ol className="aug-fs-sm" style={{ color: "var(--t2)", margin: 0, paddingLeft: 18, display: "flex", flexDirection: "column", gap: 3 }}>
                {manifest.instructions.map((line, i) => <li key={i}>{line.replace(/\*\*/g, "")}</li>)}
              </ol>
              <div style={{ display: "flex", justifyContent: "flex-end" }}>
                <Button variant="outline" size="xs" onClick={copy}>
                  <Icon name={copied ? "check" : "copy"} size={12} />
                  {copied ? "Copied" : "Copy JSON"}
                </Button>
              </div>
              <pre ref={preRef} data-testid="slack-permissions-json" className="aug-fs-xs nowheel" style={{
                margin: 0, maxHeight: 260, overflow: "auto", padding: 10, border: "1px solid var(--b1)",
                borderRadius: "var(--r3)", color: "var(--t2)", fontFamily: "var(--font-mono)", whiteSpace: "pre",
              }}>{json}</pre>
            </>
          )}
        </div>
      )}
    </div>
  );
}
