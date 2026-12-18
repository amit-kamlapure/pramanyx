"use client";

import { useEffect, useRef, useState } from "react";
import { z } from "zod";

import { Chip, Empty, Facts, MUTED, ONE_LINE, ROW, RULE } from "@/components/clarity/kit";
import { Field, Note, Stack, ToolsMenu, plural } from "@/components/settings/parts";
import { Button } from "@/components/ui/button";
import { askConfirm } from "@/components/ui/confirm";
import { FormDialog } from "@/components/ui/dialog";
import { Icon } from "@/components/ui/icon";
import { SelectField } from "@/components/ui/select";
import { TabStrip } from "@/components/ui/tab-strip";
import { Textarea } from "@/components/ui/textarea";
import { toast } from "@/components/ui/toast";
import { formatTimestamp } from "@/lib/format";
import { proposeProfile } from "@/lib/profileIntelligence";
import {
  catalog, makeProfile, manage, personalize, templates, useExperience, type AdminData, type Profile,
} from "@/lib/profiles";
import { downloadText } from "@/lib/query/csv";
import ProfileEditor from "./ProfileEditor";

type Row = AdminData["rows"][number];
type Action = "publish" | "retire" | "rollback";
type Review = {
  action: Action;
  value: Profile;
  version?: number;
  impact: NonNullable<Awaited<ReturnType<typeof manage>>["impact"]>;
};

const modes = { locked: "Locked", flexible: "Flexible", personal: "Personal" };
const actions = { publish: "Publish", retire: "Retire", rollback: "Roll back" };
const endRow = { ...ROW, justifyContent: "flex-end" };
const saveBar = { ...endRow, ...RULE, position: "sticky" as const, bottom: 0, zIndex: 1,
  background: "var(--bg-0)", padding: "10px 0" };
const message = (error: unknown) => error instanceof Error ? error.message : "Could not update profiles. Please try again.";

// The same allowlist on both sides keeps identity, revision and assignment settings out of files.
const destination = z.string().refine(id => catalog.some(item => item.id === id));
const layout = z.object({
  name: z.string(), mode: z.enum(["locked", "flexible", "personal"]), landing: destination,
  sections: z.array(z.object({ label: z.string(), items: z.array(destination) })),
  labels: z.record(destination, z.string()), required: z.array(destination), hidden: z.array(destination).default([]),
  widgets: z.array(z.enum(["recent", "needs", "pins", "briefing"])),
  pins: z.array(z.object({ kind: z.enum(["canvas", "dashboard", "agent"]), id: z.string(), label: z.string(), conn: z.string() })),
  perspective: z.string(), focus: z.array(z.string()), onboarding: z.string(), subscriptions: z.array(z.string()),
});

function unassigned(value: Profile): Profile {
  return { ...value, id: "", revision: 0, users: [], groups: [], workspace: "", priority: 0, is_default: false };
}

function assignments(value: Profile, groups: AdminData["groups"]) {
  const names = value.groups.map(id => groups.find(group => group.id === id)?.name || id);
  return [value.is_default && "Default", value.workspace && `Workspace · ${value.workspace}`,
    ...names, ...value.users].filter(Boolean).join(" · ") || (templates.some(t => t.id === value.id) ? "Starter" : "Unassigned");
}

function Shortcuts() {
  const { base, profile, workspace, refresh } = useExperience();
  const [value, setValue] = useState(profile);
  const [busy, setBusy] = useState(false);

  async function save(reset: boolean) {
    if (reset && !await askConfirm({ title: "Reset your shortcuts?", body: `Restore the shortcuts from ${base.name}.`, confirm: "Reset" })) return;
    setBusy(true);
    try {
      await personalize(workspace, reset ? base : value, reset);
      if (reset) setValue(base);
      toast.success(reset ? "Shortcuts reset" : "Shortcuts saved");
      refresh();
    } catch (error) {
      toast.error(message(error));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Stack>
      <div style={ROW}>
        <strong className="aug-fs-chrome" style={ONE_LINE}>{base.name}</strong>
        <Chip>{modes[base.mode]}</Chip>
      </div>
      {base.mode === "locked" ? (
        <Empty>Your administrator manages these shortcuts.</Empty>
      ) : (
        <>
          <div inert={busy}>
            <ProfileEditor personal value={value} onChange={setValue} groups={[]} workspace={workspace} usage={{}} />
          </div>
          <div style={saveBar}>
            <Button variant="outline" disabled={busy} onClick={() => save(true)}>Reset to profile</Button>
            <Button disabled={busy} onClick={() => save(false)}>Save my shortcuts</Button>
          </div>
        </>
      )}
    </Stack>
  );
}

function ProfileList({ data, edit, reload }: {
  data: AdminData; edit: (value: Profile, row?: Row) => void; reload: () => void;
}) {
  const [creating, setCreating] = useState(false);
  const [template, setTemplate] = useState("");
  const [prompt, setPrompt] = useState("");
  const [showRetired, setShowRetired] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const retired = data.rows.filter(row => row.retired).length;

  function create() {
    const source = templates.find(item => item.id === template);
    const start = source ? unassigned({ ...source, name: `${source.name} copy` }) : makeProfile();
    try {
      edit(prompt.trim() ? unassigned(proposeProfile(prompt.trim(), start)) : start);
    } catch (error) {
      toast.error(message(error));
    }
  }

  async function importFile(file: File) {
    try {
      const parsed = layout.parse(JSON.parse(await file.text()));
      const required = Array.from(new Set(["home", "inbox", ...parsed.required]));
      edit(unassigned({ ...makeProfile(), ...parsed, required,
        hidden: parsed.hidden.filter(id => !required.includes(id)),
        widgets: Array.from(new Set([...parsed.widgets, "needs"])) }));
    } catch {
      toast.error("Could not import this profile. Choose a valid profile JSON export.");
    }
  }

  return (
    <Stack>
      <div style={ROW}>
        <span className="aug-fs-sm" style={MUTED}>{plural(data.rows.length - retired, "profile")}</span>
        <Button variant="ghost" size="icon-xs" style={{ marginRight: "auto" }} aria-label="Reload profiles" onClick={reload}>
          <Icon name="refresh" size={13} />
        </Button>
        <input hidden type="file" accept=".json,application/json" ref={input} aria-label="Profile JSON file"
          onChange={event => {
            const file = event.target.files?.[0];
            event.target.value = "";
            if (file) void importFile(file);
          }} />
        <Button variant="outline" onClick={() => input.current?.click()} title="Import JSON without assignments">
          <Icon name="upload" size={13} /> Import
        </Button>
        <Button onClick={() => setCreating(true)}><Icon name="plus" size={13} /> New profile</Button>
      </div>
      <div>
        {data.rows.filter(row => showRetired || !row.retired).map(row => {
          const value = row.draft ?? row.published ?? data.history.find(entry => entry.id === row.id && entry.value)?.value;
          const live = row.published && !row.retired ? assignments(row.published, data.groups) : "";
          const draft = row.draft && !row.retired ? assignments(row.draft, data.groups) : "";
          const detail = [live, draft && draft !== live && `Draft · ${draft}`].filter(Boolean).join("  /  ");
          return (
            <div key={row.id} style={RULE}>
              <Button variant="ghost" onClick={() => edit(value ?? { ...makeProfile(), id: row.id, name: row.id }, row)}
                style={{ width: "100%", height: "auto", margin: 0, padding: "10px 4px", justifyContent: "flex-start", textAlign: "left" }}>
                <span style={{ display: "grid", minWidth: 0, flex: 1, gap: 3 }}>
                  <span className="aug-fs-chrome" style={{ ...ONE_LINE, fontWeight: 600 }}>{value?.name || row.id}</span>
                  <span className="aug-fs-xs" style={{ ...ONE_LINE, ...MUTED }} title={detail}>
                    {[value && modes[value.mode], `v${row.revision}`, detail].filter(Boolean).join(" · ")}
                  </span>
                </span>
                {row.retired ? <Chip>Retired</Chip> : <>
                  {row.published && <Chip tone="up">Published</Chip>}
                  {row.draft && <Chip tone="amber">Draft</Chip>}
                </>}
                <Icon name="chevr" size={14} />
              </Button>
            </div>
          );
        })}
        {data.rows.length === retired && !showRetired && <Empty>Create a profile from a template or describe the shortcuts you need.</Empty>}
      </div>
      {retired > 0 && <div><Button variant="outline" aria-expanded={showRetired} onClick={() => setShowRetired(!showRetired)}>
        {showRetired ? "Hide" : "Show"} retired ({retired})
      </Button></div>}
      <FormDialog open={creating} onOpenChange={setCreating} title="New profile" width={460}>
        <Field label="Start with" htmlFor="profile-template">
          <SelectField id="profile-template" value={template} onChange={e => setTemplate(e.target.value)}>
            <option value="">Blank profile</option>
            {templates.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
          </SelectField>
        </Field>
        <Field label="Describe the profile (optional)" htmlFor="profile-prompt">
          <Textarea id="profile-prompt" value={prompt} onChange={e => setPrompt(e.target.value)} rows={3}
            placeholder="Sales managers who start on dashboards and track revenue and churn" />
        </Field>
        <div style={endRow}>
          <Button variant="outline" onClick={() => setCreating(false)}>Cancel</Button>
          <Button onClick={create}>{prompt.trim() ? <><Icon name="spark" size={13} /> Draft from description</> : "Continue"}</Button>
        </div>
      </FormDialog>
    </Stack>
  );
}

function ReviewDialog({ review, row, groups, busy, cancel, confirm }: {
  review: Review; row?: Row; groups: AdminData["groups"]; busy: boolean; cancel: () => void; confirm: () => void;
}) {
  const { action, value, version, impact } = review;
  const retiring = action === "retire";
  const title = action === "rollback" ? `Roll back to v${version}` : actions[action];
  const current = row?.published && !row.retired ? assignments(row.published, groups) : "Unassigned";
  return (
    <FormDialog open onOpenChange={open => { if (!open) cancel(); }} busy={busy} width={500}
      title={`${title} · ${value.name}`}
      description={retiring ? "Retiring this profile removes its assignments. Its history will remain available."
        : action === "rollback" ? "This will publish the earlier layout and assignments." : "Review who will be affected before publishing."}>
      <div style={{ overflowWrap: "anywhere" }}>
        <Facts rows={[
          ["Known people in scope", impact.count],
          ["Current assignments", current],
          ["New assignments", retiring ? "Unassigned" : assignments(value, groups)],
          ...(retiring ? [] : [
            ["Added", impact.added.map(id => value.labels[id] || catalog.find(item => item.id === id)?.label || id).join(", ") || "None"],
            ["Removed", impact.removed.map(id => row?.published?.labels[id] || catalog.find(item => item.id === id)?.label || id).join(", ") || "None"],
          ] as [string, string][]),
        ]} />
        {retiring && row?.published && <Note tone="amber">Members will use their next eligible profile. Check the fallback layout before retiring.</Note>}
        {!retiring && impact.warnings.length > 0 && <Note tone="amber">{impact.warnings.join(" ")}</Note>}
      </div>
      <div style={endRow}>
        <Button variant="outline" disabled={busy} onClick={cancel}>Cancel</Button>
        <Button variant={retiring ? "destructive" : "default"} disabled={busy} onClick={confirm}>{title}</Button>
      </div>
    </FormDialog>
  );
}

function Administration() {
  const { workspace, refresh } = useExperience();
  const [data, setData] = useState<AdminData>();
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [value, setValue] = useState<Profile>();
  const [dirty, setDirty] = useState(false);
  const [history, setHistory] = useState(false);
  const [busy, setBusy] = useState(false);
  const [review, setReview] = useState<Review>();
  const top = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let active = true;
    manage(workspace, "list").then(result => {
      if (active) setData(result);
    }).catch(error => { if (active) setError(message(error)); });
    return () => { active = false; };
  }, [workspace, attempt]);

  function edit(next?: Profile, target?: Row) {
    setValue(next && { ...next, id: target?.id ?? "", revision: target?.revision ?? 0 });
    setDirty(false);
    setHistory(!!target?.retired);
    top.current?.scrollIntoView?.({ block: "start" });
  }

  async function leave() {
    if (!dirty || await askConfirm({ title: "Discard unsaved changes?", confirm: "Discard", destructive: true })) edit();
  }

  const row = data?.rows.find(item => item.id === value?.id);
  const events = data?.history.filter(item => item.id === row?.id).sort((a, b) => b.revision - a.revision) ?? [];

  async function preview(action: Action, candidate: Profile, version?: number) {
    // History entries and published snapshots may both predate the current draft.
    const target = { ...candidate, id: row?.id ?? "", revision: row?.revision ?? 0 };
    const proposed = action === "retire" ? { ...target, users: [], groups: [], workspace: "", is_default: false } : target;
    setBusy(true);
    try {
      const result = await manage(workspace, "preview", proposed);
      const latest = result.rows.find(item => item.id === target.id);
      if (target.id && latest?.revision !== target.revision) throw new Error("This profile changed. Reload the list before reviewing it.");
      if (!result.impact) throw new Error("Impact unavailable. Please try again.");
      setReview({ action, value: target, version, impact: result.impact });
    } catch (error) {
      toast.error(message(error));
    } finally {
      setBusy(false);
    }
  }

  async function commit(change?: Review) {
    const candidate = change?.value ?? value;
    if (!candidate || busy) return;
    const action = change?.action ?? "save";
    const target = { ...candidate, id: row?.id ?? "", revision: row?.revision ?? 0 };
    setBusy(true);
    try {
      const result = await manage(workspace, action, target, change?.version);
      setData(result);
      setReview(undefined);
      const saved = result.rows.find(item => item.id === (result.saved || target.id));
      const next = saved?.draft ?? saved?.published;
      if (action === "save" && saved && next) edit(next, saved);
      else edit();
      toast.success({ save: "Draft saved", publish: "Profile published", retire: "Profile retired", rollback: "Profile rolled back" }[action]);
      if (action !== "save") refresh();
    } catch (error) {
      setReview(undefined);
      toast.error(message(error));
    } finally {
      setBusy(false);
    }
  }

  if (!data) return error ? (
    <div style={ROW}>
      <span role="alert">{error}</span>
      <Button variant="outline" onClick={() => { setError(""); setAttempt(attempt + 1); }}>Retry</Button>
    </div>
  ) : <Empty>Loading profiles…</Empty>;

  if (!value) return <div ref={top}><ProfileList data={data} edit={edit}
    reload={() => { setData(undefined); setAttempt(attempt + 1); }} /></div>;

  const retire = row?.published ?? row?.draft;
  const canRetire = row && !row.retired && !templates.some(item => item.id === row.id);
  const invalid = busy || !value.name.trim();
  const tools = [
    { label: "Duplicate without assignments", disabled: dirty, onSelect: () => edit(unassigned({ ...value, name: `${value.name} copy` })) },
    { label: "Export JSON without assignments", onSelect: () => {
      const result = layout.safeParse(value);
      if (!result.success) return toast.error("Check the profile destinations before exporting.");
      downloadText(`profile-${value.id || "draft"}.json`, JSON.stringify(result.data, null, 2), "application/json");
    } },
    ...canRetire && retire ? [{ label: "Retire profile", disabled: dirty, onSelect: () => preview("retire", retire) }] : [],
  ];

  return (
    <div ref={top} aria-busy={busy}>
      <div inert={busy}>
        <Stack>
          <div style={ROW}>
            <Button variant="outline" onClick={leave}><Icon name="chevl" size={12} /> Profiles</Button>
            <strong className="aug-fs-chrome" style={{ ...ONE_LINE, flex: "1 1 100px" }}>{value.name || "New profile"}</strong>
            {row && <span className="aug-fs-xs" style={MUTED}>v{row.revision}</span>}
            {row && !row.retired && <Button variant="secondary" aria-pressed={history} onClick={() => setHistory(!history)}>
              <Icon name="history" size={13} /> {history ? "Editor" : "History"}
            </Button>}
            <ToolsMenu tools={tools} />
          </div>
          {history ? (
            <div>
              {dirty && <Note tone="amber">Save or discard your edits before rolling back.</Note>}
              {!events.length && <Empty>No history recorded.</Empty>}
              {events.map(event => {
                const snapshot = event.value;
                return (
                  <div key={event.revision} style={{ ...ROW, ...RULE, padding: "10px 0" }}>
                    <Chip>v{event.revision}</Chip>
                    <div style={{ flex: "1 1 180px", minWidth: 0, overflowWrap: "anywhere" }}>
                      <div className="aug-fs-chrome">{event.action} · {event.actor}</div>
                      <div className="aug-fs-xs" style={MUTED}>{formatTimestamp(event.at)}
                        {snapshot && ` · ${snapshot.name} · ${assignments(snapshot, data.groups)}`}
                      </div>
                    </div>
                    {snapshot && row && ["publish", "rollback"].includes(event.action) && event.revision < row.revision && (
                      <Button variant="outline" disabled={dirty} onClick={() => preview("rollback", snapshot, event.revision)}>
                        Roll back to v{event.revision}
                      </Button>
                    )}
                  </div>
                );
              })}
            </div>
          ) : (
            <>
              <ProfileEditor key={value.id} value={value} onChange={next => {
                setDirty(true);
                setValue({ ...next, id: value.id, revision: value.revision });
              }} groups={data.groups} workspace={workspace} usage={data.usage[value.id] ?? {}} />
              <div style={saveBar}>
                <span className="aug-fs-xs" style={{ ...MUTED, marginRight: "auto" }}>
                  {dirty ? "Unsaved changes" : row?.draft ? "Saved draft" : row?.published ? "Published" : "New draft"}
                </span>
                <Button variant="outline" disabled={invalid} onClick={() => commit()}>Save draft</Button>
                <Button disabled={invalid} onClick={() => preview("publish", value)}>Review &amp; publish</Button>
              </div>
            </>
          )}
        </Stack>
      </div>
      {review && <ReviewDialog review={review} row={row} groups={data.groups} busy={busy}
        cancel={() => setReview(undefined)} confirm={() => commit(review)} />}
    </div>
  );
}

export default function ProfilesPanel() {
  const { ready, canManage, scope, workspace, base, profile } = useExperience();
  const [tab, setTab] = useState<"profiles" | "mine">("profiles");
  if (!ready) return <Empty>Loading shortcuts…</Empty>;
  return (
    <Stack>
      {canManage && (
        <TabStrip label="Profile settings" value={tab} onChange={setTab} tabs={[
          { id: "profiles", label: "Manage" }, { id: "mine", label: "My shortcuts" },
        ]} />
      )}
      {canManage && <div hidden={tab !== "profiles"}><Administration key={JSON.stringify([scope, workspace])} /></div>}
      <div hidden={canManage && tab !== "mine"}>
        <Shortcuts key={JSON.stringify([scope, workspace, base.id, base.revision, profile])} />
      </div>
    </Stack>
  );
}
