"use client";

import { Loading } from "@/components/ui/states";
import { useEffect, useRef, useState } from "react";
import { z } from "zod";

import { Chip, Empty, Facts, MUTED, ONE_LINE, ROW, RULE } from "@/components/clarity/kit";
import { Field, Note, Stack, ToolsMenu, plural } from "@/components/settings/parts";
import { Button } from "@/components/ui/button";
import { askConfirm } from "@/components/ui/confirm";
import { FormDialog } from "@/components/ui/dialog";
import { Icon, type IconName } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";
import s from "./ProfilesPanel.module.css";
import { SelectField } from "@/components/ui/select";
import { TabStrip } from "@/components/ui/tab-strip";
import { Textarea } from "@/components/ui/textarea";
import { toast } from "@/components/ui/toast";
import { formatTimestamp } from "@/lib/format";
import { proposeProfile } from "@/lib/profileIntelligence";
import {
  catalog, fixedNavigation, makeProfile, manage, customize, templates, useExperience, ProfileConflict, type AdminData, type Profile,
} from "@/lib/profiles";
import { downloadText } from "@/lib/query/csv";
import { labelFor } from "./Navigation";
import { widgets } from "./ProfileFields";
import ProfileEditor from "./ProfileEditor";

type Row = AdminData["rows"][number];
type Action = "publish" | "retire" | "rollback";
type Review = {
  action: Action;
  value: Profile;
  version?: number;
  impact: NonNullable<Awaited<ReturnType<typeof manage>>["impact"]>;
};

const modes = { locked: "Managed pins", flexible: "Editable pins", personal: "Editable pins" };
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
  briefing_group: z.string().optional(), designation: z.string().optional(), business_scope: z.string().optional(), responsibilities: z.string().optional(), priorities: z.string().optional(), authority: z.string().optional(), escalation: z.string().optional(),
  perspective: z.string(), focus: z.array(z.string()), onboarding: z.string(), subscriptions: z.array(z.string()),
});

function unassigned(value: Profile): Profile {
  return { ...value, id: "", revision: 0, users: [], groups: [], workspace: "", priority: 0, is_default: false };
}

function assignments(value: Profile, groups: AdminData["groups"]) {
  const names = value.groups.map(id => groups.find(group => group.id === id)?.name || id);
  const audience = [value.is_default && "Unassigned members", ...names, ...value.users].filter(Boolean).join(", ");
  const scope = value.workspace === "default" ? "Default workspace" : value.workspace;
  if (audience) return [scope, audience].filter(Boolean).join(" · ");
  return templates.some(t => t.id === value.id) && !scope ? "Starter" : "Unassigned";
}

const icons: Record<string, IconName> = {
  business: "brief", analyst: "chart", operator: "spark", admin: "shield", all: "viewgrid",
};
const starter = (row: Row) => templates.some(t => t.id === row.id);

// The roster covers assigned roles and groups. An external identity can still
// be valid, so never silently strip an assignment or rewrite historical versions.
function outsideRoster(value: Profile, members: string[]) {
  const known = new Set(members);
  return value.users.filter(user => !known.has(user.replace(/^user:/, "")));
}

function Directory({ data, edit, query, retired }: {
  data: AdminData; edit: (value: Profile, row?: Row) => void; query: string; retired: boolean;
}) {
  const { base } = useExperience();
  const term = query.trim().toLowerCase();
  const entries = data.rows.flatMap(row => {
    if (row.retired && !retired && !term) return [];
    const value = row.draft ?? row.published ?? data.history.find(entry => entry.id === row.id && entry.value)?.value
      ?? { ...makeProfile(), id: row.id, name: row.id };
    const current = !row.retired && row.id === base.id;
    const live = row.published && !row.retired ? assignments(row.published, data.groups) : "";
    const next = row.draft && !row.retired ? assignments(row.draft, data.groups) : "";
    const audience = [live, next && next !== live && (live ? `Draft · ${next}` : next)].filter(Boolean).join(" → ");
    const review = !row.retired && [row.published, row.draft].some(p => p && outsideRoster(p, data.members).length);
    const tools = plural(value.sections.flatMap(section => section.items).filter(id => !value.hidden.includes(id)).length, "tool");
    const detail = [review && "Review users", audience === "Starter" ? "" : audience, modes[value.mode],
      row.revision > 0 && `v${row.revision}`].filter(Boolean).join(" · ");
    if (term && ![value.name, row.published?.name, detail, tools, `${detail} · ${tools}`, row.draft && "draft", row.retired && "retired"]
      .some(text => text && text.toLowerCase().includes(term))) return [];
    const group = row.retired ? "Retired" : current ? "In use by you" : starter(row) ? "Starter profiles" : "Team profiles";
    return [{ row, value, current, group, detail, tools }];
  });
  if (!entries.length) return <Empty>{term ? "No matching profiles" : "Create your first profile."}</Empty>;
  return <>{["In use by you", "Team profiles", "Starter profiles", "Retired"].map(group => {
    const items = entries.filter(entry => entry.group === group);
    return items.length > 0 && <section key={group} aria-label={group}>
      <div className={s.group}>
        <h3 className="aug-section-title">{group}</h3>
        {items.length > 1 && <span>{plural(items.length, "profile")}</span>}
      </div>
      <div className={s.list}>{items.map(({ row, value, current, detail, tools }) =>
        <Button variant="ghost" style={{ justifyContent: "flex-start" }} key={row.id} onClick={() => edit(value, row)} className={s.entry}
          aria-current={current || undefined}>
          <span className={s.symbol}><Icon name={starter(row) ? icons[row.id] : "users"} size={16} /></span>
          <span className={s.text}>
            <strong className="aug-fs-chrome" style={ONE_LINE} title={value.name}>{value.name}</strong>
            <span className={s.description} title={detail}>{detail}</span>
          </span>
          {!row.retired && row.draft && <Chip tone="amber">{row.published ? "Draft changes" : "Draft"}</Chip>}
          <span className={s.tools}>{tools}</span>
          <Icon name="chevr" size={15} />
        </Button>)}</div>
    </section>;
  })}</>;
}

function MyPins() {
  const { base, profile, workspace, refresh } = useExperience();
  const [value, setValue] = useState(profile);
  const [busy, setBusy] = useState(false);

  async function save(reset: boolean) {
    if (reset && !await askConfirm({ title: "Reset your pins?", body: `Restore the pins from ${base.name}.`, confirm: "Reset" })) return;
    setBusy(true);
    try {
      await customize(workspace, reset ? base : value, reset);
      if (reset) setValue(base);
      toast.success(reset ? "Pins reset" : "Pins saved");
      refresh();
    } catch (error) {
      toast.error(message(error));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Stack>
      <div className={s.group}>
        <strong className="aug-section-title" style={ONE_LINE}>{base.name}</strong>
        <Chip>{modes[base.mode]}</Chip>
      </div>
      {base.mode === "locked" ? (
        <Empty>Your administrator manages these pins.</Empty>
      ) : (
        <>
          <Note>Your pins apply only to you. Reset to profile restores the shared layout.</Note>
          <div inert={busy}>
            <ProfileEditor personal value={value} onChange={setValue} groups={[]} workspace={workspace} usage={{}} />
          </div>
          <div style={saveBar}>
            <Button variant="outline" disabled={busy} onClick={() => save(true)}>Reset to profile</Button>
            <Button disabled={busy} onClick={() => save(false)}>Save my pins</Button>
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
  const [query, setQuery] = useState("");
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
        hidden: [],
        widgets: Array.from(new Set([...parsed.widgets, "needs"])) }));
    } catch {
      toast.error("Could not import this profile. Choose a valid profile JSON export.");
    }
  }

  return (
    <Stack>
      <div style={ROW}>
        <Input aria-label="Search profiles" placeholder="Find a profile, person or group" value={query}
          leading={<Icon name="search" size={15} />} style={{ flex: "1 1 200px", maxWidth: 360, minWidth: 0 }}
          trailing={query && <Button variant="ghost" size="icon-xs" aria-label="Clear search" onClick={() => setQuery("")}>
            <Icon name="close" size={13} /></Button>}
          onKeyDown={e => { if (e.key === "Escape") setQuery(""); }} onChange={e => setQuery(e.target.value)} />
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
      <Directory data={data} edit={edit} query={query} retired={showRetired} />
      {retired > 0 && !query.trim() && <div><Button variant="ghost" aria-expanded={showRetired} onClick={() => setShowRetired(!showRetired)}>
        <Icon name={showRetired ? "chevu" : "chevd"} size={14} /> {showRetired ? "Hide" : "Show"} retired ({retired})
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

function changes(before: Profile | undefined, next: Profile, impact: Review["impact"]) {
  const rows: [string, string][] = [];
  const compare = (label: string, render: (p: Profile) => string) => {
    const old = before && render(before);
    const now = render(next);
    if (old !== now && (old || now)) rows.push([label, before ? `${old || "None"} → ${now || "None"}` : now]);
  };
  if (before) compare("Name", p => p.name);
  compare("Home pins", p => modes[p.mode]);
  compare("Opens on", p => labelFor(p.landing));
  if (before && before.priority !== next.priority) compare("Priority", p => String(p.priority));
  if (impact.added.length) rows.push(["Added", impact.added.map(id => labelFor(id)).join(", ")]);
  if (impact.removed.length && before) rows.push(["Removed", impact.removed.map(id => labelFor(id)).join(", ")]);
  if (before) {
    compare("Home", p => p.widgets.map(id => widgets[id]).join(", "));
    compare("Briefing team", p => p.briefing_group ?? "");
    compare("Job title", p => p.designation ?? "");
    compare("Business area and markets", p => p.business_scope ?? "");
    compare("Responsibilities", p => p.responsibilities ?? "");
    compare("Strategic priorities", p => p.priorities ?? "");
    compare("Decisions this team owns", p => p.authority ?? "");
    compare("Escalate when and to whom", p => p.escalation ?? "");
    compare("Focus", p => p.focus.join(", "));
    compare("Subscriptions", p => p.subscriptions.join(", "));
    compare("Perspective", p => p.perspective);
    if (before.onboarding !== next.onboarding) rows.push(["Welcome message", next.onboarding ? "Updated" : "Removed"]);
  }
  const key = (pin: Profile["pins"][number]) => JSON.stringify([pin.kind, pin.conn, pin.id]);
  const oldPins = new Map(before?.pins.map(pin => [key(pin), pin.label]));
  const newPins = new Map(next.pins.map(pin => [key(pin), pin.label]));
  const added = next.pins.filter(pin => !oldPins.has(key(pin))).map(pin => pin.label);
  const removed = before?.pins.filter(pin => !newPins.has(key(pin))).map(pin => pin.label) ?? [];
  if (added.length) rows.push(["Pinned", added.join(", ")]);
  if (removed.length) rows.push(["Unpinned", removed.join(", ")]);
  const existing = [...newPins.keys()].filter(id => oldPins.has(id));
  const previous = [...oldPins.keys()].filter(id => newPins.has(id));
  if (existing.some((id, i) => id !== previous[i] || oldPins.get(id) !== newPins.get(id))) {
    rows.push(["New pin order", next.pins.map(pin => pin.label).join(", ")]);
  }
  return rows;
}

function ReviewDialog({ review, row, groups, members, busy, cancel, confirm }: {
  review: Review; row?: Row; members: string[]; groups: AdminData["groups"]; busy: boolean; cancel: () => void; confirm: () => void;
}) {
  const { action, value, version, impact } = review;
  const unknown = outsideRoster(value, members);
  const retiring = action === "retire";
  const title = action === "rollback" ? `Roll back to v${version}` : actions[action];
  const current = row?.published && !row.retired ? assignments(row.published, groups) : "Unassigned";
  const next = retiring ? "Unassigned" : assignments(value, groups);
  return (
    <FormDialog open onOpenChange={open => { if (!open) cancel(); }} busy={busy} width={500}
      title={`${title} · ${value.name}`}
      description={retiring ? "Retiring this profile removes its assignments. Its history will remain available."
        : action === "rollback" ? "This will publish the earlier layout and assignments." : "Review who will be affected before publishing."}>
      <div style={{ overflowWrap: "anywhere" }}>
        <Facts rows={[
          ["Known people in scope", impact.count],
          ["Audience", current === next ? current : `${current} → ${next}`],
          ...(!retiring ? changes(row?.retired ? undefined : row?.published ?? undefined, value, impact) : []),
        ]} />
        {!retiring && unknown.length > 0 && <Note tone="amber">Check direct assignments outside the current role and group roster before publishing · {unknown.join(", ")}</Note>}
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
  const [conflict, setConflict] = useState(false);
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
    setValue(next && { ...fixedNavigation(next), id: target?.id ?? "", revision: target?.revision ?? 0 });
    setDirty(false);
    setConflict(false);
    setHistory(!!target?.retired);
    top.current?.scrollIntoView?.({ block: "start" });
  }

  async function leave() {
    if (!dirty || await askConfirm({ title: "Discard unsaved changes?", confirm: "Discard", destructive: true })) edit();
  }

  const row = data?.rows.find(item => item.id === value?.id);
  const events = data?.history.filter(item => item.id === row?.id).sort((a, b) => b.revision - a.revision) ?? [];

  function reportFailure(error: unknown) {
    if (error instanceof ProfileConflict) {
      setConflict(true);
      top.current?.scrollIntoView?.({ block: "start" });
    } else toast.error(message(error));
  }

  async function reloadLatest() {
    if (!row || busy) return;
    if (dirty && !await askConfirm({
      title: "Discard your edits?",
      body: "Reload the latest version of this profile. Your unsaved changes will be lost.",
      confirm: "Discard and reload", destructive: true,
    })) return;
    setBusy(true);
    try {
      const latest = await manage(workspace, "list");
      const current = latest.rows.find(item => item.id === row.id);
      setData(latest);
      edit(current?.draft ?? current?.published ?? undefined, current);
    } catch (error) {
      toast.error(message(error));
    } finally {
      setBusy(false);
    }
  }

  async function preview(action: Action, candidate: Profile, version?: number) {
    // History entries and published snapshots may both predate the current draft.
    const target = { ...candidate, id: row?.id ?? "", revision: row?.revision ?? 0 };
    const proposed = action === "retire" ? { ...target, users: [], groups: [], workspace: "", is_default: false } : target;
    setBusy(true);
    try {
      const result = await manage(workspace, "preview", proposed);
      const latest = result.rows.find(item => item.id === target.id);
      if (target.id && latest?.revision !== target.revision) throw new ProfileConflict("This profile changed. Reload the list before reviewing it.");
      if (!result.impact) throw new Error("Impact unavailable. Please try again.");
      setReview({ action, value: target, version, impact: result.impact });
    } catch (error) {
      reportFailure(error);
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
      reportFailure(error);
    } finally {
      setBusy(false);
    }
  }

  if (!data) return error ? (
    <div style={ROW}>
      <span role="alert">{error}</span>
      <Button variant="outline" onClick={() => { setError(""); setAttempt(attempt + 1); }}>Retry</Button>
    </div>
  ) : <Loading what="profiles" />;

  if (!value) return <div ref={top}><ProfileList data={data} edit={edit}
    reload={() => { setData(undefined); setAttempt(attempt + 1); }} /></div>;

  const unknown = outsideRoster(value, data.members);
  const retire = row?.published ?? row?.draft;
  const canRetire = row && !row.retired && !templates.some(item => item.id === row.id);
  const invalid = busy || conflict || !value.name.trim();
  const tools = [
    { label: "Duplicate without assignments", disabled: dirty || conflict, onSelect: () => edit(unassigned({ ...value, name: `${value.name} copy` })) },
    { label: "Export JSON without assignments", onSelect: () => {
      const result = layout.safeParse(value);
      if (!result.success) return toast.error("Check the profile destinations before exporting.");
      downloadText(`profile-${value.id || "draft"}.json`, JSON.stringify(result.data, null, 2), "application/json");
    } },
    ...canRetire && retire ? [{ label: "Retire profile", disabled: dirty || conflict, onSelect: () => preview("retire", retire) }] : [],
  ];

  return (
    <div ref={top} aria-busy={busy}>
      <div inert={busy}>
        <Stack>
          <div style={ROW}>
            <Button variant="outline" onClick={leave}><Icon name="chevl" size={12} /> Profiles</Button>
            <span className="aug-fs-sm" style={{ ...ONE_LINE, ...MUTED, flex: "1 1 70px" }}>
              {history ? value.name : row?.revision ? `Version ${row.revision}` : row ? "Starter" : "New draft"}
            </span>
            {row && !row.retired && <Button variant="secondary" aria-pressed={history} onClick={() => setHistory(!history)}>
              <Icon name="history" size={13} /> {history ? "Editor" : "History"}
            </Button>}
            <ToolsMenu tools={tools} />
          </div>
          {conflict && <div role="alert" style={ROW}>
            <Note tone="amber">Another editor changed this profile. Reload before saving.</Note>
            <Button variant="outline" onClick={reloadLatest}>Reload latest</Button>
          </div>}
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
                      <div className="aug-fs-chrome">{{ publish: "Published", rollback: "Rolled back", save: "Draft saved", retire: "Retired" }[event.action] ?? event.action} · {event.actor}</div>
                      <div className="aug-fs-xs" style={MUTED}>{formatTimestamp(event.at)}
                        {snapshot && ` · ${snapshot.name} · ${assignments(snapshot, data.groups)}`}
                      </div>
                    </div>
                    {snapshot && row && ["publish", "rollback"].includes(event.action) && event.revision < row.revision && (
                      <Button variant="outline" disabled={dirty || conflict} onClick={() => preview("rollback", snapshot, event.revision)}>
                        Roll back to v{event.revision}
                      </Button>
                    )}
                  </div>
                );
              })}
            </div>
          ) : (
            <>
              {unknown.length > 0 && <Note tone="amber">
                <div>These users have no current role or group on record. Verify their assignments.</div>
                <div className="flex flex-wrap gap-2 mt-2">{unknown.map(user =>
                  <Button key={user} size="xs" variant="outline" style={{whiteSpace:"normal", overflowWrap:"anywhere", height:"auto"}}
                    onClick={() => {
                      setDirty(true);
                      setValue({ ...value, users: value.users.filter(id => id !== user) });
                    }}>Remove from draft · {user}</Button>)}</div>
              </Note>}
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
      {review && <ReviewDialog members={data.members} review={review} row={row} groups={data.groups} busy={busy}
        cancel={() => setReview(undefined)} confirm={() => commit(review)} />}
    </div>
  );
}

export default function ProfilesPanel() {
  const { ready, canManage, scope, workspace, base, profile } = useExperience();
  const [tab, setTab] = useState<"profiles" | "mine">("profiles");
  if (!ready) return <Loading what="pins" />;
  return (
    <Stack>
      {canManage && <div className={s.title}>
        <h2 className="aug-section-title">Profiles</h2>
        <TabStrip label="Profile settings" value={tab} onChange={setTab} tabs={[
          { id: "profiles", label: "Manage" }, { id: "mine", label: "My pins" },
        ]} />
      </div>}
      {canManage && <div hidden={tab !== "profiles"}><Administration key={JSON.stringify([scope, workspace])} /></div>}
      <div hidden={canManage && tab !== "mine"}>
        <MyPins key={JSON.stringify([scope, workspace, base.id, base.revision, profile])} />
      </div>
    </Stack>
  );
}
