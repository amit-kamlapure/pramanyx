"use client";

/**
 * Invite a colleague — Settings ▸ Access (audit R9, 2026-12-09; the owner: "works when sign-in is on; the platform sends
 * no email"). Pick a role, Create the invite, and copy its link to hand on yourself; the colleague opens it, signs in,
 * and the role is theirs. The open invites are listed with Withdraw; used, withdrawn and expired ones stay listed with
 * who and when. With sign-in off, the card says invites need it turned on, and why — never a button that cannot work.
 */
import { useCallback, useEffect, useState } from "react";

import { Card, Chip, Empty, MUTED, ROW, RULE } from "@/components/clarity/kit";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { toast } from "@/components/ui/toast";
import { formatTimestamp } from "@/lib/format";
import { inviteLink, makeInvite, readInvites, withdrawInvite, type Invites } from "@/lib/invites";

const ROLES = [{ value: "viewer", label: "Viewer — reads answers and analyses" }, { value: "analyst", label: "Editor — runs analyses, manages connections" },
  { value: "owner", label: "Owner — everything, including roles and billing" }];
const STATE_TONE: Record<string, "up" | "amber" | "plain"> = { open: "amber", used: "up" };

export function InviteColleague() {
  const [got, setGot] = useState<Invites | null>(null);
  const [failed, setFailed] = useState("");
  const [role, setRole] = useState("viewer");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [made, setMade] = useState<{ link: string; role: string } | null>(null);
  const read = useCallback(() => {
    readInvites().then(v => { setGot(v); setFailed(""); }).catch(e => setFailed(e instanceof Error ? e.message : String(e)));
  }, []);
  useEffect(() => { read(); }, [read]);

  const create = async () => {
    setBusy(true);
    try {
      const inv = await makeInvite(role, note.trim());
      setMade({ link: inviteLink(inv.code), role: inv.role_words });
      setNote("");
      read();
    } catch (e) { toast.error("No invite was made", { description: e instanceof Error ? e.message : String(e) }); }
    finally { setBusy(false); }
  };
  const copy = async (text: string) => {
    try { await navigator.clipboard.writeText(text); toast.success("Copied the link"); } catch { toast.error("Could not copy — select the link and copy it"); }
  };
  const withdraw = async (id: string) => {
    setBusy(true);
    try { await withdrawInvite(id); read(); } catch (e) { toast.error("Not withdrawn", { description: e instanceof Error ? e.message : String(e) }); }
    finally { setBusy(false); }
  };

  return (
    <Card id="access-invite" label="Invite a colleague" testId="invite-colleague"
      right={got?.sign_in_on ? <span className="aug-fs-chrome">{`Single-use role link · Valid for ${got.days} days · No email sent`}</span> : undefined}>
      {failed && !got && <p className="aug-fs-sm" role="alert" style={{ margin: 0, color: "var(--t2)" }}>{`The invites could not be read: ${failed}`}</p>}
      {got && !got.sign_in_on && (
        <details data-testid="invite-needs-sign-in" className="aug-fs-chrome" style={{ color: "var(--t2)" }}>
          <summary style={{ cursor: "pointer", minHeight: 28 }}>Sign-in required for invitations</summary>
          <p style={{ maxWidth: "76ch", margin: "4px 0" }}>{got.said}</p>
        </details>
      )}
      {got?.sign_in_on && (
        <>
          <div style={{ ...ROW, gap: 8 }}>
            <SelectField aria-label="Role" value={role} onChange={e => setRole(e.target.value)} style={{ width: 320 }}>
              {ROLES.map(r => <option key={r.value} value={r.value}>{r.label}</option>)}
            </SelectField>
            <Input aria-label="Who it is for" placeholder="Who it is for (kept with the invite)" value={note} onChange={e => setNote(e.target.value)} style={{ flex: "1 1 220px" }} />
            <Button size="sm" variant="outline" data-testid="invite-create" disabled={busy} onClick={() => void create()}>Create the invite</Button>
          </div>
          {made && (
            <div data-testid="invite-made" style={{ ...ROW, gap: 8, padding: "10px 0" }}>
              <span className="aug-fs-sm" style={{ color: "var(--t2)" }}>{`Hand this link to your colleague (${made.role}). It is shown once:`}</span>
              <Input aria-label="Invite link" readOnly value={made.link} onFocus={e => e.currentTarget.select()} style={{ flex: "1 1 320px" }} />
              <Button size="xs" variant="outline" onClick={() => void copy(made.link)}>Copy</Button>
            </div>
          )}
          {got.invites.length === 0 ? <Empty>No invite made yet.</Empty> : got.invites.map((i, n) => (
            <div key={i.id} data-testid="invite-row" style={{ ...ROW, gap: 10, padding: "6px 0", ...(n ? RULE : {}) }}>
              <span className="aug-fs-chrome" style={{ color: "var(--t1)" }}>{i.role_words}</span>
              <span className="aug-fs-sm" style={{ ...MUTED, flex: 1, minWidth: 0 }}>
                {[i.note, `made by ${i.made_by.replace(/^user:/, "")} ${formatTimestamp(i.made_at, "short")}`,
                  i.used_by ? `used by ${i.used_by}` : i.state === "open" ? `works until ${formatTimestamp(i.expires_at, "short")}` : ""]
                  .filter(Boolean).join(" · ")}
              </span>
              <Chip tone={STATE_TONE[i.state] ?? "plain"}>{i.state}</Chip>
              {i.state === "open" && <Button size="xs" variant="outline" disabled={busy} onClick={() => void withdraw(i.id)}>Withdraw</Button>}
            </div>
          ))}
        </>
      )}
    </Card>
  );
}
