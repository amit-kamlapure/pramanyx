"use client";

/**
 * Settings ▸ Access, redone to `pramanyx-v2/CLARITY.md` (2026-10-12): four figures first — who you are here, the role
 * assignments, the function groups, how much of the call ledger carries a person — then what needs one (calls nobody
 * is attributed to, a function group with no members), then the roles beside the groups and the assignments beside the
 * measured users. Each role's permissions sit behind its *Details*; the built-in groups fold into one line.
 */
import { Fragment, useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import {
  getAdminUsers, getMyAccess, getRoleCatalogue, getRoleAssignments, assignRole, revokeRole,
  getGroups, saveGroup, deleteGroup, getGroupMembers, addGroupMember, removeGroupMember,
  getLevelGrants, addLevelGrant, removeLevelGrant, getActionTriggers,
  type AdminUsers, type MyAccess, type RoleInfo, type RoleAssignment,
  type GroupsCatalogue, type LevelGrant, type ActionTrigger,
} from "@/lib/api";
import { Card, Chip, Empty, Figure, MUTED, NUM, ONE_LINE, ROW, RULE } from "@/components/clarity/kit";
import { Button } from "@/components/ui/button";
import { FormDialog } from "@/components/ui/dialog";
import { Icon } from "@/components/ui/icon";
import { Loading, ReadFailed } from "@/components/ui/states";
import { SelectField } from "@/components/ui/select";
import { Input } from "@/components/ui/input";
import { formatCount, pct } from "@/lib/format";

import { Handover } from "./access/Handover";
import { PeopleDirectoryCard } from "./PeopleDirectoryCard";
import { AdminRecovery } from "./AdminRecovery";
import { askConfirm } from "./ui/confirm";
import { AccessJump, AccessRow, focusSection, Permissions } from "./access/AccessControls";
import styles from "./access/Access.module.css";
import { Field, Pair, Stack, Status, goTo, plural } from "./settings/parts";

/** The catalogue carries each role's display name (`label`) beside its id; the client type predates it. */
type Role = RoleInfo & { label?: string };

/** An id, a permission, a principal — set in mono, as a chip. */
function Code({ children, title }: { children: string; title?: string }) {
  return <Chip title={title}><span style={{ fontFamily: "var(--font-mono)" }}>{children}</span></Chip>;
}

/** The server's own reason for a refused write (`api.ts` `refused`) — never a guessed one. */
function refusal(e: unknown): string {
  return e instanceof Error ? e.message : "The change was refused";
}

/** A refused write's reason, in the card whose write it was. */
function Refused({ text }: { text: string | null }) {
  if (!text) return null;
  return <div role="alert" className="aug-fs-sm" style={{ color: "var(--red4)", margin: "4px 0 8px" }}>{text}</div>;
}

const LIST_ROW = { ...ROW, gap: 10, padding: "7px 0", ...RULE, flexWrap: "nowrap" as const };

/** Below this share of recorded calls carrying a person, attribution is something to set up — the one rule the "Needs
 *  you" list reads too (`waiting_pages/install.py`, `ATTRIBUTED_ENOUGH`). It asked for exactly 0%, so 0.2% read as
 *  "every call carries a person" (audit R11). */
export const ATTRIBUTED_ENOUGH = 0.5;

/** The real counts, in a plain sentence, when most recorded calls carry no person — else null. */
export function attributionSaid(au: { total_calls: number; unattributed_calls?: number; coverage: number; oidc_configured?: boolean }):
  { title: string; detail: string } | null {
  if (!(au.total_calls > 0) || au.coverage >= ATTRIBUTED_ENOUGH) return null;
  const none = au.unattributed_calls ?? au.total_calls;
  const title = none >= au.total_calls
    ? `No user identified for ${plural(au.total_calls, "call")}`
    : `No user identified for ${formatCount(none)} of ${plural(au.total_calls, "call")}`;
  const why = au.oidc_configured ? "Callers need to sign in to identify their calls."
    : "Enable sign-in (OIDC) and have callers send a token with each request.";
  const known = au.total_calls - none;
  return { title, detail: known ? `${formatCount(known)} attributed. ${why}` : why };
}

export function RolesPanel({ invite }: { invite?: ReactNode }) {
  const [me, setMe] = useState<MyAccess | null>(null);
  const [roles, setRoles] = useState<Role[]>([]);
  const [assignments, setAssignments] = useState<RoleAssignment[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [newUser, setNewUser] = useState("");
  const [newRole, setNewRole] = useState("viewer");
  // VA-10 — the measured view: who the ledger and the role table know, with usage.
  const [adminUsers, setAdminUsers] = useState<AdminUsers | null>(null);
  // HB-1 — groups, members and grants-by-securable (the routing half).
  const [catalogue, setCatalogue] = useState<GroupsCatalogue | null>(null);
  const [triggers, setTriggers] = useState<ActionTrigger[]>([]);
  const [openGroup, setOpenGroup] = useState<string | null>(null);
  const [members, setMembers] = useState<string[] | null>(null);
  const [grants, setGrants] = useState<LevelGrant[] | null>(null);
  // How many members each function group has — read for the figures and what to set up; null where the reader may not
  // see them (members are visible to role administrators only).
  const [memberCounts, setMemberCounts] = useState<Record<string, number | null>>({});
  const [newGroupId, setNewGroupId] = useState("");
  const [newGroupChannel, setNewGroupChannel] = useState("");
  const [newMember, setNewMember] = useState("");
  const [newSecurable, setNewSecurable] = useState("");
  const [newLevel, setNewLevel] = useState("subscribe");
  const [busy, setBusy] = useState(false);
  // A new group and a new member are written in a dialog over the page, opened only by their own button (the user,
  // 2026-11-07: "a pop-up overlay where I enter the details — at the moment everything is adjusted on the same plane").
  // These dialogs can have multiple launchers, outside the dialog tree.
  const launcher = useRef<HTMLButtonElement | null>(null);
  const launch = (start: () => void) => (event: React.MouseEvent<HTMLButtonElement>) => {
    launcher.current = event.currentTarget;
    start();
  };
  const returnToLauncher = (event: Event) => {
    event.preventDefault();
    const button = launcher.current;
    launcher.current = null;
    if (button?.isConnected && !button.disabled) button.focus();
    // A write can disable the launcher or remove the empty-group shortcut.
    else focusSection(button?.closest("section[id]")?.id || "access-groups");
  };
  const [creatingGroup, setCreatingGroup] = useState(false);
  const [addingMember, setAddingMember] = useState(false);
  // A role assignment and a group's grant likewise (the same request).
  const [assigning, setAssigning] = useState(false);
  const [addingGrant, setAddingGrant] = useState(false);
  // One reason for the last refused write, shown where the write was made from — a card, or the dialog it came from.
  const [err, setErr] = useState<{
    at: "groups" | "roster" | "group-new" | "member-new" | "grant-new" | "assign-new"; text: string;
  } | null>(null);

  const canManage = !!me?.permissions.includes("admin.manage_roles");

  const countMembers = useCallback(async (gc: GroupsCatalogue | null) => {
    if (!gc?.groups.length) { setMemberCounts({}); return; }
    const counts = await Promise.all(gc.groups.map(g => getGroupMembers(g.id).then(m => m === null ? null : m.length)
      .catch(() => null)));
    setMemberCounts(Object.fromEntries(gc.groups.map((g, i) => [g.id, counts[i]])));
  }, []);

  // A failed read of who you are, the roles or the groups used to come back empty: the panel
  // then drew its read-only view — as if you lacked the permission — with no roles and no groups.
  const [loadFailed, setLoadFailed] = useState<string | null>(null);
  const load = useCallback(async () => {
    setLoadFailed(null);
    try {
      const [m, cat, au, gc, trg] = await Promise.all([
        getMyAccess(), getRoleCatalogue(), getAdminUsers(), getGroups(), getActionTriggers(),
      ]);
      setMe(m);
      setRoles(cat);
      setAdminUsers(au);
      setCatalogue(gc);
      setTriggers(trg);
      setAssignments(m?.permissions.includes("admin.manage_roles") ? await getRoleAssignments() : null);
      void countMembers(gc);
    } catch (e) {
      setLoadFailed(refusal(e));
    }
    setLoading(false);
  }, [countMembers]);

  useEffect(() => { load(); }, [load]);

  const refreshGroups = useCallback(async () => {
    try {
      const gc = await getGroups();
      setCatalogue(gc);
      void countMembers(gc);
    } catch (e) { setErr({ at: "groups", text: refusal(e) }); }
  }, [countMembers]);

  const request = useRef(0);
  const [readingGroup, setReadingGroup] = useState(false);
  const [groupError, setGroupError] = useState<string | null>(null);
  const openGroupDetails = useCallback(async (groupId: string) => {
    const id = ++request.current;
    setOpenGroup(groupId);
    setReadingGroup(true);
    setGroupError(null);
    setMembers(null);
    setGrants(null);
    try {
      const [m, g] = await Promise.all([
        getGroupMembers(groupId), getLevelGrants({ principal: `group:${groupId}` }),
      ]);
      if (request.current !== id) return;
      setMembers(m);
      setMemberCounts(c => ({ ...c, [groupId]: m?.length ?? null }));
      setGrants(g);
    } catch (e) {
      if (request.current === id) setGroupError(refusal(e));
    } finally {
      if (request.current === id) setReadingGroup(false);
    }
  }, []);

  const onCreateGroup = async () => {
    const id = newGroupId.trim().toLowerCase();
    if (!id || busy) return;
    setBusy(true); setErr(null);
    try {
      await saveGroup({ id, channel_trigger_id: newGroupChannel });
      setNewGroupId(""); setNewGroupChannel(""); setCreatingGroup(false); await refreshGroups();
    } catch (e) { setErr({ at: "group-new", text: refusal(e) }); }
    setBusy(false);
  };

  const cancelCreateGroup = () => {
    setCreatingGroup(false); setNewGroupId(""); setNewGroupChannel("");
    setErr(e => (e?.at === "group-new" ? null : e));
  };

  const onAddMember = async () => {
    if (!openGroup || readingGroup || busy) return;
    const p = newMember.trim();
    if (!p) return;
    setBusy(true); setErr(null);
    try {
      const next = await addGroupMember(openGroup, p);
      setMembers(next);
      setMemberCounts(c => ({ ...c, [openGroup]: next.length }));
      setNewMember(""); setAddingMember(false);
    } catch (e) { setErr({ at: "member-new", text: refusal(e) }); }
    setBusy(false);
  };

  const cancelAddMember = () => {
    setAddingMember(false); setNewMember("");
    setErr(e => (e?.at === "member-new" ? null : e));
  };

  const onAddGrant = async () => {
    if (!openGroup) return;
    const s = newSecurable.trim();
    if (!s || busy) return;
    setBusy(true); setErr(null);
    try {
      await addLevelGrant(`group:${openGroup}`, s, newLevel);
    } catch (e) { setErr({ at: "grant-new", text: refusal(e) }); setBusy(false); return; }
    // The grant is written: the dialog closes, and a failed re-read is said on the card, not in a dialog now gone.
    setNewSecurable(""); setNewLevel("subscribe"); setAddingGrant(false);
    try { setGrants(await getLevelGrants({ principal: `group:${openGroup}` })); }
    catch (e) { setErr({ at: "groups", text: refusal(e) }); }
    setBusy(false);
  };

  const cancelAddGrant = () => {
    setAddingGrant(false); setNewSecurable(""); setNewLevel("subscribe");
    setErr(e => (e?.at === "grant-new" ? null : e));
  };

  const refreshRoster = useCallback(async () => {
    try { setAssignments(await getRoleAssignments()); } catch (e) { setErr({ at: "roster", text: refusal(e) }); }
  }, []);

  const onAssign = async () => {
    const u = newUser.trim();
    if (!u || busy || !roles.some(r => r.name === newRole)) return;
    setBusy(true); setErr(null);
    try {
      await assignRole(u, newRole);
    } catch (e) { setErr({ at: "assign-new", text: refusal(e) }); setBusy(false); return; }
    // Assigned: the dialog closes, and the roster's re-read reports on the card (`refreshRoster`).
    setNewUser(""); setNewRole("viewer"); setAssigning(false);
    await refreshRoster();
    setBusy(false);
  };

  const cancelAssign = () => {
    setAssigning(false); setNewUser(""); setNewRole("viewer");
    setErr(e => (e?.at === "assign-new" ? null : e));
  };

  const onRevoke = async (userId: string, role: string) => {
    if (!await askConfirm({
      title: `Revoke ${roleName(role)} from ${userId}?`,
      body: "This removes the role assignment. Other roles and group memberships stay in place.",
      confirm: "Revoke role", destructive: true,
    })) return;
    setBusy(true); setErr(null);
    // A refused revoke used to read as done: the roster re-read, and the role stayed.
    try { await revokeRole(userId, role); } catch (e) { setErr({ at: "roster", text: refusal(e) }); }
    await refreshRoster();
    setBusy(false);
  };

  const onDeleteGroup = async (groupId: string, name: string) => {
    if (!await askConfirm({
      title: `Delete “${name}”?`, body: "This removes the group, its memberships and its grants.",
      confirm: "Delete group", destructive: true,
    })) return;
    setBusy(true); setErr(null);
    try { await deleteGroup(groupId); if (openGroup === groupId) setOpenGroup(null); }
    catch (e) { setErr({ at: "groups", text: refusal(e) }); }
    await refreshGroups();
    setBusy(false);
  };

  const onRemoveMember = async (groupId: string, m: string) => {
    setBusy(true); setErr(null);
    try { await removeGroupMember(groupId, m); } catch (e) { setErr({ at: "groups", text: refusal(e) }); }
    try {
      const next = await getGroupMembers(groupId);
      setMembers(next);
      setMemberCounts(c => ({ ...c, [groupId]: next === null ? null : next.length }));
    } catch (e) { setGroupError(refusal(e)); }
    finally { setBusy(false); }
  };

  const onRevokeGrant = async (groupId: string, gr: LevelGrant) => {
    setBusy(true); setErr(null);
    try { await removeLevelGrant(gr.principal, gr.securable, gr.level); } catch (e) { setErr({ at: "groups", text: refusal(e) }); }
    try { setGrants(await getLevelGrants({ principal: `group:${groupId}` })); }
    catch (e) { setGroupError(refusal(e)); }
    finally { setBusy(false); }
  };

  // Keep the invitation form mounted independently of roster reads and retries.
  const invitation = invite && <Fragment key="invite">{invite}</Fragment>;
  if (loading || loadFailed !== null) return (
    <Stack testId="access-panel">
      {loading ? <Loading what="roles" /> : <ReadFailed what="the roles and groups" error={loadFailed!} onRetry={load} />}
      {invitation}
    </Stack>
  );

  // ── The figures and what needs a person ───────────────────────────────────────────────────────────────────────
  const roleName = (id: string) => roles.find(r => r.name === id)?.label
    ?? catalogue?.builtin_groups.find(g => g.id === id)?.name ?? id;
  const selectedRole = roles.find(r => r.name === newRole);
  const startAssignment = (role = roles.some(r => r.name === "viewer") ? "viewer" : "") => {
    setNewRole(role);
    setAssigning(true);
  };
  const groups = catalogue?.groups ?? [];
  const empty = groups.filter(g => memberCounts[g.id] === 0);
  const triggerName = (id: string) => triggers.find(t => t.id === id)?.name ?? id;
  const au = adminUsers;
  const attribution = au ? attributionSaid(au) : null;
  const issues = [
    empty.length > 0 && plural(empty.length, "empty group"),
    attribution && au && `${plural(au.unattributed_calls ?? au.total_calls, "call")} without a user`,
  ].filter(Boolean);
  const recovery = me?.org_id === "default" && me.permissions.includes("admin.manage_org");
  const byRole = assignments
    ? Object.entries(assignments.reduce<Record<string, number>>((n, a) => ({ ...n, [a.role]: (n[a.role] ?? 0) + 1 }), {}))
    : [];

  const openFromNeeds = (groupId: string) => {
    void openGroupDetails(groupId);
    goTo("access-groups");
    // A manager came here to add someone: the dialog opens on the group, the group open behind it.
    if (canManage) setAddingMember(true);
  };
  const openGroupName = groups.find(g => g.id === openGroup)?.name ?? openGroup ?? "";

  return (
    <Stack testId="access-panel">
      <Card label="Access overview" right={<AccessJump invite={!!invite} activity={!!au} recovery={recovery} />}>
        <Status testId="access-figures">
          <Figure label="Your role" testId="fig-you" onOpen={() => focusSection("access-roles")}
            value={(me?.roles ?? []).map(roleName).join(" · ") || "No role"}
            sub={<span title={`Recorded as ${me?.actor ?? "—"} · org ${me?.org_id ?? "—"}`}>
              {me?.user_id ?? me?.actor ?? "— (local)"}{me && !me.signed_in ? " · not signed in" : ""} · org&nbsp;{me?.org_id}
            </span>} />
          <Figure label="Role assignments" testId="fig-assignments" onOpen={() => focusSection("access-assignments")}
            value={assignments ? formatCount(assignments.length) : "—"}
            sub={!assignments ? "visible to role administrators"
              : byRole.length ? byRole.map(([r, n]) => `${n} ${roleName(r)}`).join(" · ") : "the first identified user becomes Owner"} />
          <Figure label="Function groups" testId="fig-groups" onOpen={() => focusSection("access-groups")} value={formatCount(groups.length)}
            sub={groups.length && groups.every(g => memberCounts[g.id] != null)
              ? `${formatCount(groups.length - empty.length)} with members`
              : plural(catalogue?.builtin_groups.length ?? 0, "built-in group")} />
          <Figure label="Calls attributed" testId="fig-attributed" onOpen={au ? () => focusSection("access-activity") : undefined}
            value={au && au.total_calls > 0 ? pct(au.coverage) : "—"}
            sub={!au ? "not measured" : au.total_calls > 0 ? `of ${formatCount(au.total_calls)} recorded calls` : "no calls recorded yet"} />
        </Status>
        {me?.signed_in && me.user_id && <div style={ROW}>
          <Handover user={me.user_id} assignments={assignments} canWrite={me.permissions.includes("resource.write")} refresh={() => void load()} />
        </div>}
      </Card>

      {/* The one "Needs you" list counts these (`waiting_pages/install.py`, the same rule) and opens this page;
          here they are with Add members (audit R9). */}
      {issues.length > 0 && (
        <details className={styles.attention} data-testid="access-to-set-up">
          <summary>
            <strong><Icon name="warning" size={16} />Needs attention</strong>
            <span>{issues.join(" · ")}</span>
            <span className={styles.review}>Details <Icon name="chevd" size={13} /></span>
          </summary>
          {attribution && (
            <div data-testid="needs-attribution">
              <strong>{attribution.title}</strong>
              <p>{attribution.detail}</p>
            </div>
          )}
          {empty.length > 0 && (
            <div className={styles.emptyGroups}>
              <strong>{canManage ? `Add members to ${plural(empty.length, "empty group")}`
                : `${plural(empty.length, "group")} without members`}</strong>
              <div className={styles.shortcuts}>
                {empty.map(g => (
                  <Button key={g.id} size="xs" variant="outline" data-testid="needs-empty-group" disabled={busy}
                    aria-haspopup={canManage ? "dialog" : undefined}
                    aria-label={canManage ? `Add members to ${g.name}` : `View ${g.name}`}
                    onClick={canManage ? launch(() => openFromNeeds(g.id)) : () => openFromNeeds(g.id)}>
                    <Icon name={canManage ? "plus" : "chevr"} size={12} />{g.name}
                  </Button>
                ))}
              </div>
            </div>
          )}
        </details>
      )}

      <Pair>
        <Card id="access-roles" label="Roles" testId="access-roles" right={canManage
          ? <Button size="xs" variant="outline" disabled={busy} onClick={launch(() => startAssignment())} aria-haspopup="dialog">
              <Icon name="plus" size={12} />Assign a role
            </Button>
          : undefined}>
          {roles.map(r => {
            const holders = assignments?.filter(a => a.role === r.name);
            return (
              <AccessRow key={r.name}
                name={<>{roleName(r.name)}{me?.roles.includes(r.name) && <> <Chip tone="accent">You</Chip></>}
                  {holders && <span className={styles.count}> · {plural(holders.length, "user")}</span>}</>}
                description={r.description} count={plural(r.permissions.length, "permission")}>
                {holders && canManage && (
                  <div className={styles.holders}>
                    <span>{holders.length ? `Assigned to ${holders.map(a => a.user_id).join(", ")}` : "No users assigned"}</span>
                    <Button variant="outline" size="xs" aria-haspopup="dialog" disabled={busy} onClick={launch(() => startAssignment(r.name))}>
                      Assign {roleName(r.name)}
                    </Button>
                  </div>
                )}
                <Permissions values={r.permissions} />
              </AccessRow>
            );
          })}
          {me && (
            <AccessRow name="Your permissions" count={formatCount(me.permissions.length)} testId="your-permissions">
              <Permissions values={me.permissions} />
            </AccessRow>
          )}
        </Card>

        <Card id="access-groups" label="Groups" right={canManage
          ? <Button size="xs" variant="outline" aria-haspopup="dialog" onClick={launch(() => setCreatingGroup(true))}><Icon name="plus" size={12} />Create group</Button>
          : undefined}>
          <Refused text={err?.at === "groups" ? err.text : null} />
          {groups.map(g => (
            <AccessRow key={g.id} name={g.name}
              description={g.channel_trigger_id ? triggerName(g.channel_trigger_id) : undefined}
              count={memberCounts[g.id] != null ? plural(memberCounts[g.id]!, "member") : undefined}
              expanded={openGroup === g.id}
              onToggle={() => {
                if (busy) return;
                if (openGroup === g.id) setOpenGroup(null);
                else void openGroupDetails(g.id);
              }}>
              <div className={styles.groupMeta}>
                <span>group:{g.id}{!g.channel_trigger_id && " · No channel"}</span>
                {canManage && (
                  <Button variant="outline" size="xs" disabled={busy} onClick={() => void onDeleteGroup(g.id, g.name)}
                    aria-label={`Delete group ${g.name}`} aria-haspopup="dialog">Delete group</Button>
                )}
              </div>
              {readingGroup ? <Loading what="members and grants" /> : groupError ? (
                <ReadFailed what="members and grants" error={groupError} onRetry={() => void openGroupDetails(g.id)} />
              ) : (
                <>
                  {/* Members */}
                  <div style={{ ...ROW, gap: 6 }}>
                    <span className={styles.field}>Members</span>
                    {members === null
                      ? <span className={styles.secondary}>visible to role administrators</span>
                      : members.length === 0
                        ? <span className={styles.secondary}>None</span>
                        : members.map(m => (
                          <span key={m} style={{ display: "inline-flex", alignItems: "center", gap: 2 }}>
                            <Code>{m}</Code>
                            {canManage && (
                              <Button variant="plain" size="xs" disabled={busy} onClick={() => void onRemoveMember(g.id, m)}
                                title="Remove from the group" aria-label={`Remove ${m}`}>×</Button>
                            )}
                          </span>
                        ))}
                    {canManage && (
                      <Button variant="outline" size="xs" style={{ marginLeft: "auto" }} disabled={busy} aria-haspopup="dialog" onClick={launch(() => setAddingMember(true))}>
                        <Icon name="plus" size={12} />Add member
                      </Button>
                    )}
                  </div>

                  {/* Grants by securable */}
                  <div style={{ ...ROW, gap: 6 }}>
                    <span className={styles.field}>Grants</span>
                    {grants === null
                      ? <span className={styles.secondary}>visible to role administrators</span>
                      : grants.length === 0
                        ? <span className={styles.secondary}>None</span>
                        : grants.map(gr => (
                          <span key={`${gr.securable}:${gr.level}`} style={{ display: "inline-flex", alignItems: "center", gap: 2 }}>
                            <Code>{`${gr.level} · ${gr.securable}`}</Code>
                            {canManage && (
                              <Button variant="plain" size="xs" disabled={busy} onClick={() => void onRevokeGrant(g.id, gr)}
                                title="Revoke this grant" aria-label={`Revoke ${gr.level} on ${gr.securable}`}>×</Button>
                            )}
                          </span>
                        ))}
                    {canManage && (
                      <Button variant="outline" size="xs" style={{ marginLeft: "auto" }} disabled={busy} onClick={launch(() => setAddingGrant(true))} aria-haspopup="dialog">
                        <Icon name="plus" size={12} />Add a grant
                      </Button>
                    )}
                  </div>
                </>
              )}
            </AccessRow>
          ))}
          {!groups.length && <Empty>No function groups yet.</Empty>}
          {catalogue && catalogue.builtin_groups.length > 0 && (
            <AccessRow name="Built-in groups" count={formatCount(catalogue.builtin_groups.length)}>
              <span style={MUTED}>Default access to all resources</span>
              <dl className={styles.defaults}>
                {catalogue.builtin_groups.map(g => (
                  <Fragment key={g.id}>
                    <dt title={g.description}>{g.name}</dt><dd>{g.levels?.["*"] ?? "—"}</dd>
                  </Fragment>
                ))}
              </dl>
            </AccessRow>
          )}
        </Card>
      </Pair>

      {/* Create a function group */}
      <FormDialog onCloseAutoFocus={returnToLauncher} open={creatingGroup} onOpenChange={o => { if (!o) cancelCreateGroup(); }} busy={busy} title="New function group"
        description="Choose a group ID and an optional channel. You can add members and grants after creation." testId="group-new" width={560}>
        <Refused text={err?.at === "group-new" ? err.text : null} />
        <div className={styles.form}>
          <Field label="Group ID" htmlFor="access-group-id">
            <Input id="access-group-id" placeholder="supply-chain" aria-label="Group id" autoFocus
              value={newGroupId} onChange={e => setNewGroupId(e.target.value)}
              onKeyDown={e => { if (e.key === "Enter") void onCreateGroup(); }} />
          </Field>
          <Field label="Channel (optional)" htmlFor="access-group-channel">
            <SelectField id="access-group-channel" value={newGroupChannel} onChange={e => setNewGroupChannel(e.target.value)}>
              <option value="">No channel</option>
              {triggers.map(t => <option key={t.id} value={t.id}>{t.name}</option>)}
            </SelectField>
          </Field>
        </div>
        <div className={styles.actions}>
          <Button variant="ghost" size="sm" disabled={busy} onClick={cancelCreateGroup}>Cancel</Button>
          <Button variant="default" size="sm" onClick={onCreateGroup} disabled={busy || !newGroupId.trim()}>Create group</Button>
        </div>
      </FormDialog>

      {/* Add a member to the open group */}
      <FormDialog onCloseAutoFocus={returnToLauncher} open={addingMember && !!openGroup} onOpenChange={o => { if (!o) cancelAddMember(); }} busy={busy}
        title={`New member of ${openGroupName}`} testId="group-member-new" width={560}>
        <Refused text={err?.at === "member-new" ? err.text : null} />
        <Field label="User or agent" htmlFor="access-member">
          <Input id="access-member" placeholder="user:alice@acme.com or agent:ua_…" aria-label={`User or agent to add to ${openGroupName}`} autoFocus
            value={newMember} onChange={e => setNewMember(e.target.value)}
            onKeyDown={e => { if (e.key === "Enter") void onAddMember(); }} />
        </Field>
        <div className={styles.actions}>
          <Button variant="ghost" size="sm" disabled={busy} onClick={cancelAddMember}>Cancel</Button>
          <Button variant="default" size="sm" onClick={onAddMember} disabled={busy || readingGroup || !newMember.trim()}>Add member</Button>
        </div>
      </FormDialog>

      {/* Grant the open group a level on a securable — in a dialog over the page, opened only by its button (the user,
          2026-11-07: "a pop-up overlay where I enter the details — at the moment everything is adjusted on the same plane"). */}
      <FormDialog onCloseAutoFocus={returnToLauncher} open={addingGrant && !!openGroup} onOpenChange={o => { if (!o) cancelAddGrant(); }} busy={busy}
        title={`New grant for ${openGroupName}`} testId="group-grant-new" width={640}>
        <Refused text={err?.at === "grant-new" ? err.text : null} />
        <div className={styles.form}>
          <Field label="Resource" htmlFor="access-grant">
            <Input id="access-grant" placeholder="domain:supply-chain or promise:dispatch-24h" aria-label="Resource (securable)" autoFocus
              value={newSecurable} onChange={e => setNewSecurable(e.target.value)}
              onKeyDown={e => { if (e.key === "Enter") void onAddGrant(); }} />
          </Field>
          <Field label="Access level" htmlFor="access-level">
            <SelectField id="access-level" aria-label="Access level" value={newLevel} onChange={e => setNewLevel(e.target.value)}>
              {(catalogue?.ladder ?? []).map(l => <option key={l} value={l}>{l}</option>)}
            </SelectField>
          </Field>
        </div>
        <div className={styles.actions}>
          <Button variant="ghost" size="sm" onClick={cancelAddGrant} disabled={busy}>Cancel</Button>
          <Button variant="default" size="sm" onClick={onAddGrant} disabled={busy || !newSecurable.trim()}>Grant</Button>
        </div>
      </FormDialog>

      {/* Assign a role — in a dialog over the page, opened only by its button (the user, 2026-11-07: "a pop-up overlay
          where I enter the details — at the moment everything is adjusted on the same plane"). */}
      <FormDialog onCloseAutoFocus={returnToLauncher} open={assigning} onOpenChange={o => { if (!o) cancelAssign(); }} busy={busy} title="Assign a role"
        testId="role-assign" width={560}>
        <Refused text={err?.at === "assign-new" ? err.text : null} />
        <div className={styles.form}>
          <Field label="User ID" htmlFor="access-user">
            <Input id="access-user" placeholder="alice@acme.com" aria-label="User id" autoFocus
              value={newUser} onChange={e => setNewUser(e.target.value)}
              onKeyDown={e => { if (e.key === "Enter") void onAssign(); }} />
          </Field>
          <Field label="Role" htmlFor="access-role">
            <SelectField id="access-role" aria-label="Role" value={newRole} onChange={e => setNewRole(e.target.value)}>
              {!newRole && <option value="" disabled>Choose a role</option>}
              {roles.map(r => <option key={r.name} value={r.name}>{roleName(r.name)}</option>)}
            </SelectField>
          </Field>
          {selectedRole && <div>
            <p aria-live="polite">{selectedRole.description}</p>
            <details>
              <summary>{plural(selectedRole.permissions.length, "permission")}</summary>
              <Permissions values={selectedRole.permissions} />
            </details>
          </div>}
          <div className={styles.actions}>
            <Button variant="ghost" size="sm" onClick={cancelAssign} disabled={busy}>Cancel</Button>
            <Button variant="default" size="sm" onClick={onAssign} disabled={busy || !newUser.trim() || !selectedRole}>Assign</Button>
          </div>
        </div>
      </FormDialog>

      <Pair>
        {/* Roster management (only when the caller can manage roles) */}
        <Card id="access-assignments" label="Role assignments" right={assignments && plural(assignments.length, "assignment")}>
          {!canManage ? (
            <Empty>
              Managing roles needs the <Code>admin.manage_roles</Code> permission — ask an Owner to grant it.
            </Empty>
          ) : (
            <>
              <Refused text={err?.at === "roster" ? err.text : null} />
              {/* Roster */}
              {(assignments && assignments.length > 0) ? (
                assignments.map(a => (
                  <div key={`${a.user_id}:${a.role}`} style={LIST_ROW}>
                    <span className="aug-fs-chrome" style={{ flex: 1, color: "var(--t1)", ...ONE_LINE }} title={a.user_id}>{a.user_id}</span>
                    <Chip>{roleName(a.role)}</Chip>
                    <Button variant="ghost" size="xs" onClick={() => onRevoke(a.user_id, a.role)} disabled={busy}
                      aria-haspopup="dialog" aria-label={`Revoke ${roleName(a.role)} from ${a.user_id}`} title="Revoke this role">Revoke</Button>
                  </div>
                ))
              ) : (
                <Empty>No assignments yet. The first identified user becomes Owner automatically.</Empty>
              )}
            </>
          )}
        </Card>

        {/* VA-10 — users, measured. Metadata only by design (§6.4): counts and costs
            answer "is this deployment healthy"; reading anyone's prompts stays behind
            the audited break-glass and has no door here. */}
        {au && (
          <Card id="access-activity" label="User activity" right={plural(au.users.length, "user")}>
            {au.users.length === 0 ? (
              <Empty>No activity linked to a user yet.</Empty>
            ) : (
              au.users.map(u => (
                <div key={u.user_id} style={LIST_ROW}>
                  <span className="aug-fs-chrome" style={{ flex: 1, color: "var(--t1)", ...ONE_LINE }} title={u.user_id}>{u.user_id}</span>
                  {u.roles.map(r => <Chip key={r}>{roleName(r)}</Chip>)}
                  <span className="aug-fs-xs" style={{ color: "var(--t2)", ...NUM, whiteSpace: "nowrap" }}>
                    {plural(u.calls, "call")}{u.cost_usd > 0 && <> · ${u.cost_usd.toFixed(2)}{!u.cost_is_complete && "+"}</>}
                  </span>
                </div>
              ))
            )}
            {au.total_calls > 0 && au.coverage > 0 && (
              <div className="aug-fs-xs" style={{ ...MUTED, marginTop: 6 }}>
                {Math.round(au.coverage * 100)}% of {formatCount(au.total_calls)} calls attributed
                {au.unattributed_calls > 0 && <> · {formatCount(au.unattributed_calls)} without a user excluded</>}
              </div>
            )}
          </Card>
        )}
      </Pair>

      {invitation}

      {/* People (2026-11-15) — the directory; an import fills the function groups above. */}
      <PeopleDirectoryCard canManage={canManage} onImported={() => void refreshGroups()} />

      {recovery && <AdminRecovery />}
    </Stack>
  );
}
