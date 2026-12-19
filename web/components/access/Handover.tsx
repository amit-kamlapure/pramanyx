"use client";

import { useState } from "react";
import { createAutomation, fastApiError, type RoleAssignment } from "@/lib/api";
import { getApiBase } from "@/lib/config";
import { Button } from "@/components/ui/button";
import { FormDialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { ROW, RULE } from "@/components/clarity/kit";

type Item = { kind: string; id: string; name: string; state: string };
type Review = { items: Item[]; history: { person: string; successor: string; recorded: string; manager: string; items: Item[] }[] };

function Inventory({ items }: { items: Item[] }) {
  return <div>{items.length ? items.map(i => <div style={{ ...RULE, padding: "7px 0" }} key={i.kind + i.id}>
    {i.kind} · {i.name} · {i.state}
  </div>) : "No matching work."}</div>;
}

async function read(response: Response) {
  const data = await response.json();
  if (!response.ok) throw new Error(fastApiError(data, "Cannot check this handover."));
  return data;
}

export function Handover({ user, assignments, canWrite, refresh }: {
  user: string; assignments: RoleAssignment[] | null; canWrite: boolean; refresh: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [person, setPerson] = useState("");
  const [review, setReview] = useState<Review>();
  const [error, setError] = useState("");
  const [question, setQuestion] = useState("");
  const [confirm, setConfirm] = useState(false);
  const people = Array.from(new Set(assignments?.map(a => a.user_id))).filter(id =>
    id !== user && !assignments?.some(a => a.user_id === id && a.role === "owner"));
  const url = getApiBase() + "/rbac/handover";
  async function load(id: string, action?: () => Promise<unknown>) {
    setBusy(true); setConfirm(false); setError(""); setPerson(id); setReview(undefined);
    try {
      if (action) await action();
      setReview(await read(await fetch(url + "?person=" + encodeURIComponent(id), { credentials: "include" })));
    } catch (e) { setError(e instanceof Error ? e.message : "Cannot read work."); }
    finally { setBusy(false); }
  }
  return <>
    <Button size="xs" variant="outline" onClick={() => { setOpen(true); void load(""); }}>Work ownership</Button>
    <FormDialog open={open} onOpenChange={setOpen} busy={busy} title="Work ownership"
      description="Review workbooks, automations and pending access approvals. Past versions keep their original author.">
      {assignments && <label>Review work for{" "}
        <select aria-label="Review work for" disabled={busy} value={person} onChange={e => void load(e.target.value)}>
          <option value="">Me · {user}</option>
          {people.map(p => <option key={p} value={p}>{p}</option>)}
        </select>
      </label>}
      {error && <div role="alert">{error}</div>}
      {busy && <div role="status">Checking ownership…</div>}
      {review && <>
        <section aria-label="Current responsibilities"><strong>{person || user}</strong><Inventory items={review.items} /></section>
        {!person && canWrite && review.items.filter(i => i.kind === "Workbook").map(i =>
          <details key={i.id}>
            <summary>Schedule a review of {i.name}</summary>
            <p>Weekly on Monday at 09:00 UTC. Saved disabled. Enable it in Automations to run the analysis.</p>
            <div style={ROW}>
              <Input aria-label="Review question" value={question} onChange={e => setQuestion(e.target.value)} />
              <Button size="xs" disabled={!question.trim()} onClick={() => void load("", () => createAutomation({
                name: "Weekly review · " + i.name, conn_id: "sheets", enabled: false,
                conditions: [{ kind: "schedule", config: { cron: "0 9 * * 1" } }],
                effects: [{ kind: "investigate", config: { question: i.name + " · " + question.trim() } }],
              }))}>Save disabled automation</Button>
            </div>
          </details>)}
        {!!person && assignments && <>
          <p>Take responsibility as {user}. This removes {person}’s roles and blocks their sign-in and existing sessions in this organization. Disable active automations first. Other assets and external accounts require separate review.</p>
          <label><input type="checkbox" checked={confirm} onChange={e => setConfirm(e.target.checked)} /> I reviewed the transfer and account suspension</label>
          <Button variant="destructive" disabled={!confirm} onClick={() => void load("", async () => {
            await read(await fetch(url, { method: "POST", credentials: "include", headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ person, successor: user, items: review.items }) }));
            refresh();
          })}>Transfer to me and disable</Button>
        </>}
        {review.history.map(h => <details key={h.person}>
          <summary>Disabled {h.person} · transferred to {h.successor}</summary>
          <p>{h.manager} · {h.recorded}</p><Inventory items={h.items} />
        </details>)}
      </>}
      <Button size="sm" variant="outline" disabled={busy} onClick={() => setOpen(false)}>Done</Button>
    </FormDialog>
  </>;
}
