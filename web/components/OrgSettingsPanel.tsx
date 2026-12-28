"use client";

/**
 * OrgSettingsPanel — the Settings ▸ "Organization & Localization" form.
 *
 * Edits the app-wide OrgSettings singleton (identity + localization), and — when a
 * workspace is active — its per-workspace OVERRIDE (the hybrid scope: a workspace
 * value wins over the app default; a blank field inherits it). A set currency/industry
 * is in turn authoritative over what Pramanyx infers per connection (override-wins),
 * which is why blank = "use the inferred value".
 *
 * Redone to `pramanyx-v2/CLARITY.md` (2026-10-12): four figures first — the industries read, this quarter's
 * priorities, the owners the platform can reach, the Explorer's monthly budget — then what needs a person (an owner
 * nobody can reach), then the form as cards: what the one Save below them writes, then the sections that save
 * themselves (industries, the playbook, the agent policy, the organisation's own keys). The owners' list is its own
 * panel under this one (`OwnersPanel`); a link there is announced, and the figure and "Owners to link" follow it.
 */
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { scheduleRead } from "@/lib/scheduleRead";
import {
  getCapabilities,
  getEffectiveSettings,
  getOrgAllows,
  getOrgSettings,
  getWorkspace,
  listOwners,
  patchOrgSettings,
  updateWorkspace,
  type IndustryChoice,
  type OrgAllowSetting,
  type OrgAllowState,
  type OrgAllows,
  type OrgSettings,
  type OwnerEntry,
} from "@/lib/api";
import { setOrgSettingsCache } from "@/lib/orgSettings";
import { CHART_PALETTE_NAMES, chartPaletteLabel } from "@/lib/chartPalettes";
import { compactNumber, formatCount, utcDayWords } from "@/lib/format";
import { Card, Chip, Figure, ONE_LINE, ROW, RULE } from "@/components/clarity/kit";
import { Button } from "@/components/ui/button";
import { OrgByokSection } from "@/components/OrgByokSection";
import { AgentPolicySection } from "@/components/AgentPolicySection";
import { OrgIndustriesSection } from "@/components/OrgIndustriesSection";
import { OrgPlaybookSection } from "@/components/OrgPlaybookSection";
import { OrgPrioritiesSection } from "@/components/OrgPrioritiesSection";
import { OWNERS_CHANGED, usesLabel } from "@/components/OwnersPanel";
import { Loading } from "@/components/ui/states";
import { SelectField } from "@/components/ui/select";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Checkbox } from "@/components/ui/checkbox";

import styles from "./settings/Settings.module.css";
import { askConfirm } from "./ui/confirm";
import { SectionJump, Status, Details, FIELDS, Field, Note, Pair, SaveLine, Stack, goTo, plural } from "./settings/parts";

const EMPTY: OrgSettings = {
  company_name: "", website: "", hq_location: "", industry: "",
  currency_code: "", timezone: "", date_format: "", fiscal_year_start_month: 1,
  chart_palette: "", chat_first_home: false, priorities: [],
};

/** The base map choices (`orgsettings/base_map.py`), as a person reads them. */
const BASE_MAPS: Record<string, string> = {
  "": "None (blank background)",
  openfreemap: "OpenFreeMap",
  own: "Your own tile server",
};

const CURRENCIES = ["", "USD", "EUR", "GBP", "JPY", "CNY", "INR", "AUD", "CAD", "CHF", "SGD", "BRL", "ZAR"];
const DATE_FORMATS = ["", "YYYY-MM-DD", "DD/MM/YYYY", "MM/DD/YYYY", "DD MMM YYYY"];
const TIMEZONES = [
  "", "UTC", "America/New_York", "America/Chicago", "America/Los_Angeles",
  "Europe/London", "Europe/Paris", "Europe/Berlin", "Asia/Kolkata", "Asia/Singapore",
  "Asia/Tokyo", "Asia/Shanghai", "Australia/Sydney",
];
const MONTHS = [
  "January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December",
];

/** Kept by the server, never sent back. */
const SERVER_KEPT = new Set<string>(["allows_chosen"]);
const norm = (v: unknown) => JSON.stringify(v ?? null);
/** The fields a person changed on the page — what Save sends, and nothing else (audit R11). */
export function changedKeys(now: OrgSettings, loaded: OrgSettings): (keyof OrgSettings)[] {
  const keys = new Set([...Object.keys(now), ...Object.keys(loaded)]) as Set<keyof OrgSettings>;
  return [...keys].filter(k => !SERVER_KEPT.has(k) && norm(now[k]) !== norm(loaded[k]));
}

/** A field as the page names it, for the sentence that says one was not saved. */
const FIELD_WORDS: Partial<Record<keyof OrgSettings, string>> = {
  company_name: "Company name", website: "Website", hq_location: "HQ location", industry: "Industry",
  currency_code: "Reporting currency", timezone: "Timezone", date_format: "Date format",
  fiscal_year_start_month: "Fiscal year starts", chart_palette: "Chart palette", chat_first_home: "Open on the conversation",
  priorities: "Priorities", instructions: "Instructions for every answer", exploration_monthly_tokens: "Exploration budget",
  briefing_metric_cap: "Headline metrics per Briefing", base_map: "Base map", base_map_url: "Tile server URL",
  share_aggregates: "Export summary statistics", outside_row_model: "Send row text to an external model",
  reason_to_read_runs: "Require a reason for run access", scheduled_model_work: "Schedule model runs",
  read_query_history: "Read warehouse query history", copy_rows_across_sources: "Copy rows for cross-source joins",
  coworker_models: "Use organization models for the coworker", web_search: "Let the coworker search the web",
  train_own_model: "Train local models in AI Factory", coworker_memory_hindsight: "Store coworker memories in Hindsight (trial)",
};
const fieldWords = (k: string) => FIELD_WORDS[k as keyof OrgSettings] ?? k.replace(/_/g, " ");
const valueWords = (v: unknown) => v === null || v === undefined || v === "" ? "nothing (not set)"
  : typeof v === "boolean" ? (v ? "on" : "off") : typeof v === "object" ? "a different list" : String(v);

/** The selector shows the setting. Add its source when there is more to explain. */
export function allowSaid(st: OrgAllowState | undefined): string {
  if (!st) return "Checking status…";
  if (st.source === "environment" || (!st.set && st.allowed)) {
    return `Enabled by ${st.variable || "the server environment"}. Choose Off to override.`;
  }
  if (!st.set) return "";
  if (st.chosen_by) return `Set by ${st.chosen_by}${st.chosen_at ? ` on ${utcDayWords(st.chosen_at)}` : ""}.`;
  return "Saved before 10 Dec 2026. Editor and date unavailable.";
}

export function OrgSettingsPanel({ workspaceId, workspaceName }: { workspaceId?: string; workspaceName?: string }) {
  const [scope, setScope] = useState<"app" | "workspace">("app");
  const [s, setS] = useState<OrgSettings>(EMPTY);
  // What the form was loaded with — so the Save line can say an edit is not saved yet.
  const [loaded, setLoaded] = useState<OrgSettings>(EMPTY);
  // ROADMAP §3.65 — each choice's answer as the server reads it, so one never set shows what it does now
  const [allows, setAllows] = useState<OrgAllows | null>(null);
  const [appDefaults, setAppDefaults] = useState<OrgSettings>(EMPTY);
  // The workspace's override as stored — a save changes only the fields a person changed in it.
  const [storedOverride, setStoredOverride] = useState<Record<string, unknown>>({});
  // What the last Save refused: a field someone else changed since the page was loaded (audit R11).
  const [refusedNote, setRefusedNote] = useState("");
  const [loading, setLoading] = useState(true);
  // BYOK is a per-ORG override. With a single tenant it can only restate the
  // deployment's own Settings ▸ Models, so it stays hidden rather than presenting a
  // second, identical set of model fields.
  const [multiTenant, setMultiTenant] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");
  // What the figures say, handed up by the section that reads it (the industries), or read here (the owners — their
  // list is its own panel, and announces a change).
  const [industries, setIndustries] = useState<IndustryChoice | null>(null);
  const [owners, setOwners] = useState<OwnerEntry[] | null>(null);
  const [ownersFailed, setOwnersFailed] = useState(false);

  const load = useCallback(async () => {
    setLoading(true); setError("");
    try {
      const app = await getOrgSettings();
      setAppDefaults(app);
      getOrgAllows().then(setAllows).catch(() => setAllows(null));
      if (scope === "workspace" && workspaceId) {
        const ws = await getWorkspace(workspaceId);
        setStoredOverride({ ...((ws.settings_override ?? {}) as Record<string, unknown>) });
        const over = { ...EMPTY, ...((ws.settings_override ?? {}) as Partial<OrgSettings>) };
        setS(over); setLoaded(over);
      } else {
        setS(app); setLoaded(app);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load settings");
    } finally {
      setLoading(false);
    }
  }, [scope, workspaceId]);

  useEffect(() => scheduleRead(() => { void load(); }), [load]);

  useEffect(() => scheduleRead(() => {
    getCapabilities()
      .then(c => setMultiTenant(!!c.multi_tenant))
      .catch(() => setMultiTenant(false));   // unknown ⇒ hide, never offer a dead control
  }), []);

  const readOwners = useCallback(() => {
    listOwners()
      .then(d => { setOwners(d.owners); setOwnersFailed(false); })
      .catch(() => setOwnersFailed(true));
  }, []);
  useEffect(() => {
    const cancel = scheduleRead(readOwners);
    window.addEventListener(OWNERS_CHANGED, readOwners);
    return () => { cancel(); window.removeEventListener(OWNERS_CHANGED, readOwners); };
  }, [readOwners]);

  const save = async () => {
    setSaving(true); setError(""); setSaved(false); setRefusedNote("");
    let refusedAny = false;
    try {
      const changed = changedKeys(s, loaded);
      if (scope === "workspace" && workspaceId) {
        // The stored override, with only what the person changed: a field set here is kept, one cleared inherits again.
        // (It used to send every field not blank — pinning the app's defaults into the override it claimed to leave.)
        const override: Record<string, unknown> = { ...storedOverride };
        changed.forEach((k) => {
          const v = s[k];
          const inherit = v === "" || v === null || v === undefined || (k === "fiscal_year_start_month" && v === 1)
            || (Array.isArray(v) && v.length === 0);
          if (inherit) delete override[k]; else override[k] = v;
        });
        await updateWorkspace(workspaceId, { settings_override: override });
      } else if (changed.length) {
        // Only what changed, with what the page showed for it: a field someone else saved meanwhile is refused, never
        // overwritten from a page that never refreshed (audit R11).
        const changes = Object.fromEntries(changed.map(k => [k, s[k] ?? null])) as Partial<OrgSettings>;
        const was = Object.fromEntries(changed.map(k => [k, loaded[k] ?? null])) as Partial<OrgSettings>;
        const out = await patchOrgSettings(changes, was);
        refusedAny = out.refused.length > 0;
        if (out.refused.length) {
          setRefusedNote(`Not saved: ${out.refused.map(r => `${fieldWords(r.key)} was changed by someone else since this `
            + `page was loaded — it now reads ${valueWords(r.now)}`).join("; ")}. `
            + (out.saved.length ? `Your other ${out.saved.length === 1 ? "change was" : "changes were"} saved. ` : "")
            + "The page now shows what is stored; change it again to replace it.");
        }
      }
      setSaved(!refusedAny);
      await load();  // reflect server-side normalization (e.g. currency upper-cased), and what someone else saved
      // Refresh the app-wide formatter cache so tables/dates pick up the new settings.
      getEffectiveSettings(workspaceId || undefined).then(setOrgSettingsCache).catch(() => {});
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to save settings");
    } finally {
      setSaving(false);
    }
  };

  const onChange = (k: keyof OrgSettings) =>
    (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => {
      const raw = e.target.value;
      setSaved(false);
      setS((prev) => ({ ...prev, [k]: k === "fiscal_year_start_month" ? Number(raw) : raw }));
    };

  const inheritPh = (k: keyof OrgSettings) =>
    scope === "workspace" && appDefaults[k] ? `Inherits: ${appDefaults[k]}` : "";

  const TextField = (k: keyof OrgSettings, label: string) => (
    <Field label={label} htmlFor={`org-${k}`}>
      <Input id={`org-${k}`} value={String(s[k] ?? "")} onChange={onChange(k)} placeholder={inheritPh(k)} />
    </Field>
  );

  const SettingSelect = (
    k: keyof OrgSettings, label: string, opts: Array<string | number>,
    render?: (o: string | number) => string,
  ) => (
    <Field label={label}>
      <SelectField value={String(s[k] ?? "")} onChange={onChange(k)} aria-label={label} style={{ cursor: "pointer" }}>
        {opts.map((o) => (
          <option key={String(o)} value={String(o)}>
            {render ? render(o) : (o === "" ? (scope === "workspace" ? "Inherit" : "Not set") : String(o))}
          </option>
        ))}
      </SelectField>
    </Field>
  );

  /** A yes/no setting. Its own helper because `onChange` reads `value`, and a
      checkbox carries its state on `checked`. */
  const BoolField = (k: keyof OrgSettings, label: string, hint: string) => (
    <label style={{ display: "flex", alignItems: "flex-start", gap: 8, cursor: "pointer" }}>
      <Checkbox
        checked={!!s[k]}
        onChange={(e) => { setSaved(false); setS((prev) => ({ ...prev, [k]: e.target.checked })); }}
        style={{ marginTop: 2, cursor: "pointer" }}
      />
      <span style={{ display: "flex", flexDirection: "column" }}>
        <span className="aug-fs-chrome" style={{ color: "var(--t1)" }}>{label}</span>
        <span className="aug-fs-sm" style={{ color: "var(--t3)" }}>{hint}</span>
      </span>
    </label>
  );

  // ROADMAP §3.65 — the choices an organisation makes about what Pramanyx may do; everything else is the platform's.
  const ALLOWS: { k: OrgAllowSetting; hint: ReactNode }[] = [
    { k: "share_aggregates",
      hint: "Manual exports show how often pack claims held. Only counts and rates are included. Names, IDs and values stay here." },
    { k: "outside_row_model",
      hint: "Row text leaves this installation for TypeSafe’s lower-cost Jev model before your primary model reviews it." },
    { k: "reason_to_read_runs",
      hint: "Records who viewed run details or exported the ledger and why." },
    { k: "scheduled_model_work",
      hint: "Runs custom agents’ checked questions nightly and retests after reviews. Spend limits apply." },
    { k: "read_query_history",
      hint: "Reads SQL only, never rows. Suggested joins, filters and formulas enter prompts only after human confirmation." },
    { k: "copy_rows_across_sources",
      hint: "If a source can’t be read in place, rows leave it for the session. The answer’s trail records the copy to the federation engine." },
    { k: "coworker_models",
      hint: "The coworker uses your organization’s keys and sends conversations and answers to your provider. Each call is logged and counts toward usage caps." },
    { k: "web_search",
      hint: "The search provider receives search terms. Results provide cited context only, never business figures." },
    { k: "train_own_model",
      hint: "Training runs here on approved metrics, the glossary, published Definitions and confirmed findings. No data leaves. Users need access to all training connections." },
    { k: "coworker_memory_hindsight",
      hint: <>
        Requested memories go to Hindsight ({s.hindsight_url || "http://127.0.0.1:8888"}) and its extraction model.
        Hindsight stores them separately for each person.
        <span style={{ display: "block" }}>
          Metrics, corrections, meanings and ontology stay here. Earlier memories stay in Pramanyx, unread while enabled.
        </span>
      </> },
  ];
  const allowField = ({ k, hint }: typeof ALLOWS[number], index: number) => {
    const label = fieldWords(k);
    const chosen = s[k] ?? null;
    const st = allows?.[k];
    const unsaved = norm(chosen) !== norm(loaded[k]);
    const value = chosen === null ? "" : chosen ? "on" : "off";
    const envOn = st && !st.set && st.allowed;
    const defaultLabel = st && !st.set ? (envOn ? "Default (on)" : "Default (off)") : "Default";
    const said = unsaved ? (chosen === null ? "Restores the installation default on save." : "Unsaved") : allowSaid(st);
    return (
      <div key={k} data-testid={`org-allows-${k}`} data-on={st ? String(unsaved ? (chosen ?? !!envOn) : st.allowed) : undefined}
        data-source={st?.source} style={{ ...ROW, ...(index ? RULE : {}), gap: 12, padding: "10px 0" }}>
        <span style={{ display: "flex", flexDirection: "column", gap: 3, flex: "1 1 320px", minWidth: 0, overflowWrap: "anywhere" }}>
          <span className="aug-fs-chrome" style={{ color: "var(--t1)", fontWeight: 500 }}>{label}</span>
          <span className="aug-fs-sm" id={`org-hint-${k}`} style={{ color: "var(--t2)", lineHeight: 1.5 }}>{hint}</span>
          {said && <span className="aug-fs-sm" data-testid={`org-allows-${k}-state`}
            style={{ color: unsaved || envOn ? "var(--amb4)" : "var(--t3)" }}>{said}</span>}
        </span>
        <SelectField value={value} aria-label={label} aria-describedby={`org-hint-${k}`} style={{ cursor: "pointer", width: 150 }}
          onChange={(e) => {
            const v = e.target.value;
            setSaved(false);
            setS((prev) => ({ ...prev, [k]: v === "" ? null : v === "on" }));
          }}>
          <option value="">{defaultLabel}</option>
          <option value="on">On</option>
          <option value="off">Off</option>
        </SelectField>
      </div>
    );
  };

  if (loading) return <Loading what="settings" />;

  const app = scope === "app";
  const dirty = changedKeys(s, loaded).length > 0;

  // ── The figures, and what needs a person ─────────────────────────────────────────────────────────────────────
  const unresolved = (owners ?? []).filter(o => !o.resolved);
  const reachable = (owners ?? []).length - unresolved.length;
  const priorities = (appDefaults.priorities ?? []).filter(p => p.metric.trim());
  const kept = industries?.industries ?? null;
  const shippedName = (id: string) => industries?.shipped.find(i => i.id === id)?.name ?? id;
  const savedBudget = appDefaults.exploration_monthly_tokens ?? 0;

  return (
    <Stack testId="org-settings">
      <div className={styles.toolbar}>
        {workspaceId && (
          <div className={styles.scope} role="group" aria-label="Settings scope">
            <span>Scope</span>
            {(["app", "workspace"] as const).map((sc) => (
              <Button
                key={sc}
                variant={scope === sc ? "secondary" : "ghost"} aria-pressed={scope === sc}
                size="xs"
                disabled={saving}
                onClick={async () => {
                  if (scope === sc) return;
                  if (dirty && !await askConfirm({
                    title: "Discard unsaved changes?",
                    body: "Switching scope reloads the settings. Save first to keep your changes.",
                    confirm: "Discard and switch", destructive: true,
                  })) return;
                  setSaved(false);
                  setRefusedNote("");
                  setScope(sc);
                }}
              >
                {sc === "app" ? "All workspaces" : (workspaceName ? `Workspace · ${workspaceName}` : "This workspace")}
              </Button>
            ))}
            {scope === "workspace" && (
              <span className="aug-fs-sm" style={{ color: "var(--t3)" }}>
                Blank fields inherit app settings. Workspace values override inferred settings.
              </span>
            )}
          </div>
        )}
        <SectionJump />
      </div>

      {ownersFailed && <div role="alert">Could not load owners. Check the Owners section below.</div>}
      {/* Identity · Localization */}
      <Pair>
        <Card label="Organization">
          <div className={styles.fieldPairs}>
            {TextField("company_name", "Company name")}
            {TextField("website", "Website")}
            {TextField("hq_location", "HQ location")}
            {TextField("industry", "Industry")}
          </div>
          <Note>Industry overrides automatic detection for briefings, metric recipes and exploration.</Note>
        </Card>
        <Card label="Localization">
          <div className={styles.fieldPairs}>
            {SettingSelect("currency_code", "Reporting currency", CURRENCIES)}
            {SettingSelect("timezone", "Timezone", TIMEZONES)}
            {SettingSelect("date_format", "Date format", DATE_FORMATS)}
            {SettingSelect("fiscal_year_start_month", "Fiscal year starts", [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12], (m) => MONTHS[(m as number) - 1])}
          </div>
          <Note>Answers flag currency differences and keep amounts in the dataset currency. Confirm it in the Business profile.</Note>
        </Card>
      </Pair>

      {/* CB-6 — the quarter's priorities, written by people; saved with the organisation settings. */}
      {app && (
        <OrgPrioritiesSection value={s.priorities ?? []} onChange={(next) => { setSaved(false); setS((prev) => ({ ...prev, priorities: next })); }} />
      )}

      {/* Punch list 94 (2026-11-18) — what every answer is told, on every connection; saved with the organisation
          settings. A connection's own instructions follow it and take precedence. */}
      {app && (
        <Card label="Instructions for every answer" ariaLabel="Instructions for every answer">
          <Textarea id="org-instructions" aria-label="Instructions for every answer" rows={2}
            value={s.instructions ?? ""} placeholder="Fiscal year starts in February. Exclude test accounts."
            onChange={(e) => { setSaved(false); setS((prev) => ({ ...prev, instructions: e.target.value })); }} />
          <Note>Applies to queries and answers. Connection instructions take precedence.</Note>
        </Card>
      )}

      <Pair>
        <Card label="Display">
          <div style={FIELDS}>
            {SettingSelect("chart_palette", "Chart palette", ["", ...CHART_PALETTE_NAMES], (p) => p ? chartPaletteLabel(String(p)) : app ? "Match theme" : "Inherit app palette")}
          </div>
          <div style={{ marginTop: 12 }}>
            {BoolField(
              "chat_first_home",
              "Open on the conversation",
              "You can still switch to the workbench.",
            )}
          </div>
        </Card>

        {/* Arc MC, MC-6 — how many approved headline metrics a Briefing measures (the user's call, 2026-10-26: 24 by
            default). A workspace may set its own. */}
        <Card label="Briefing">
          <div style={FIELDS}>
            <Field label="Headline metrics per Briefing" htmlFor="org-briefing-cap">
              <Input id="org-briefing-cap" inputMode="numeric" placeholder="default"
                value={s.briefing_metric_cap ? String(s.briefing_metric_cap) : ""}
                onChange={(e) => {
                  setSaved(false);
                  const n = Number(e.target.value.replace(/[, ]/g, ""));
                  setS((prev) => ({ ...prev, briefing_metric_cap: Number.isFinite(n) && n > 0 ? Math.min(60, Math.round(n)) : 0 }));
                }} />
            </Field>
          </div>
          <Note>Blank uses 24 metrics for area briefings or 12 otherwise. Each metric runs three warehouse queries per briefing.</Note>
        </Card>
      </Pair>

      {app && (
        <Pair>
          {/* The exploration principles §7 — the organisation's monthly budget for what the Explorer spends on its
            own initiative. A connection may set its own in the Catalog; the tighter holds. */}
          <Card label="Exploration budget">
            <div style={FIELDS}>
              <Field label="Monthly budget (model tokens)" htmlFor="org-exploration-budget">
                <Input id="org-exploration-budget" inputMode="numeric" placeholder="No cap"
                  value={s.exploration_monthly_tokens ? String(s.exploration_monthly_tokens) : ""}
                  onChange={(e) => {
                    setSaved(false);
                    const n = Number(e.target.value.replace(/[, ]/g, ""));
                    setS((prev) => ({ ...prev, exploration_monthly_tokens: Number.isFinite(n) && n > 0 ? Math.round(n) : 0 }));
                  }} />
              </Field>
            </div>
            <Note>Caps automatic exploration across all connections. A lower connection limit in Catalog still applies.</Note>
            <Details about="the exploration budget">
              Held runs explain why. Manual runs use the remaining budget and ask for confirmation once it runs out.
            </Details>
          </Card>
          {/* 2026-11-17 — the map drawn under a map answer, in the coworker's card (`orgsettings/base_map.py`). */}
          <Card label="Base map">
            <div style={FIELDS}>
              {SettingSelect("base_map", "Map background", ["", "openfreemap", "own"], (o) => BASE_MAPS[String(o)] ?? String(o))}
              {s.base_map === "own" && (
                <Field label="Your tile server's style URL" htmlFor="org-base-map-url">
                  <Input id="org-base-map-url" value={s.base_map_url ?? ""} onChange={onChange("base_map_url")}
                    placeholder="https://tiles.example.org/styles/basic" />
                </Field>
              )}
            </div>
            <Note>Rows stay here. With a base map, the tile server sees which areas each viewer opens.</Note>
            <Details about="the base map">
              OpenFreeMap is free, requires no key, sets no cookies and logs no IP addresses. Each map credits © OpenStreetMap contributors.
            </Details>
          </Card>
        </Pair>
      )}

      {app && (
        <Card label="Organization permissions">
          <div className="aug-fs-sm" style={{ color: "var(--t3)" }}>
            Default follows the server environment and is off unless explicitly enabled.
          </div>
          <div data-testid="org-allows">{ALLOWS.map(allowField)}</div>
        </Card>
      )}

      <div className={dirty || saving ? styles.saveDock : undefined}>
        {refusedNote && (
          <div role="alert" data-testid="org-save-refused" className="aug-fs-sm" style={{ color: "var(--amb4)" }}>{refusedNote}</div>
        )}
        <SaveLine saved={saved && !saving} error={error} testId="org-save">
          <Button variant="default" size="sm" onClick={save} disabled={saving}>
            {saving ? "Saving…" : "Save"}
          </Button>
          {dirty && !saving && <Chip tone="amber">unsaved changes</Chip>}
          <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>
            {app ? "Defaults for all workspaces" : `Applies only to ${workspaceName || "this workspace"}`}
          </span>
        </SaveLine>
      </div>

      <details className={styles.overview}>
        <summary data-jump>Organization overview</summary>
        <Status testId="org-figures">
          <Figure label="Industries" testId="fig-industries"
            value={!industries ? "—" : !industries.shipped.length ? "None" : kept === null ? "All" : kept.length ? `${kept.length} of ${industries.shipped.length}` : "None"}
            sub={!industries ? undefined
              : !industries.shipped.length ? "No packages installed"
              : kept === null ? "Detected per connection"
              : kept.length ? <span style={ONE_LINE} title={kept.map(shippedName).join(", ")}>{kept.map(shippedName).join(" · ")}</span>
              : "Shared knowledge only"} />
          <Figure label="Quarterly priorities" testId="fig-priorities" value={priorities.length ? formatCount(priorities.length) : "None"}
            sub={priorities.length > 0 && <span style={ONE_LINE} title={priorities.map(p => p.metric).join(", ")}>{priorities.map(p => p.metric).join(" · ")}</span>} />
          <Figure label={owners?.length === 0 ? "Owners" : "Owners reachable"} testId="fig-owners" tone={unresolved.length ? "amber" : undefined}
            value={owners === null ? "—" : owners.length ? `${reachable} of ${owners.length}` : "None"}
            sub={ownersFailed ? "Could not load owners" : owners === null ? "Loading…" : undefined} />
          <Figure label="Monthly exploration budget" testId="fig-budget"
            value={savedBudget > 0 ? compactNumber(savedBudget) : "Uncapped"}
            title={savedBudget > 0 ? `${formatCount(savedBudget)} model tokens a month` : undefined}
            sub={savedBudget > 0 ? "Tokens across all connections" : undefined} />
        </Status>
      </details>
      {unresolved.length > 0 && (
        <section className={styles.owners} aria-label="Owners to link" data-testid="org-needs">
          <h2 className="aug-section-title">Owners to link</h2>
          <div data-testid="needs-owners" className={styles.owners} style={{ flex: "1 1 280px" }}>
            <details className={styles.ownerList}>
              <summary>{plural(unresolved.length, "owner")} {unresolved.length === 1 ? "is" : "are"} unresolved</summary>
              <ul>{unresolved.map(o => <li key={o.owner_key}>{o.owner_text} · {usesLabel(o)}</li>)}</ul>
            </details>
            <Button size="xs" variant="secondary" onClick={() => goTo("settings-owners", "[data-owner-unlinked] input")}>Link</Button>
          </div>
        </section>
      )}

      {/* Industries (IP-2) — the installer's question, deployment-wide, so app scope only. It saves on
          its own: the choice is a server file, not a field of the settings row. The playbook sits BESIDE
          the industries because that is the only lever a person has over it: its entries arrive from the
          industry packages this org installs, not from anything typed here. It used to be a top-level nav
          door of its own, which promised a screen people would browse — measured 2026-09-19, 55% of its
          rows were Verifier rule-outs and 0 of 878 carried the success rate that would make browsing worth
          it. The user's call, and the right one: this is org configuration, not a plane of the product. */}
      {app && (
        <Pair>
          <OrgIndustriesSection onChoice={setIndustries} />
          <OrgPlaybookSection />
        </Pair>
      )}

      {/* DE-2b — what an outside agent (MCP) may do here. Every install has the policy, so it is not
          gated on multi-tenancy; it saves itself, like the BYOK block, because it is its own row. */}
      {app && <AgentPolicySection />}

      {/* Models & keys (CI-5b) — org scope AND multi-tenant only. Single-tenant
          deployments configure models in Settings ▸ Models; showing this there would
          be two places to set the same three fields, one of which cannot differ. */}
      {app && multiTenant && <OrgByokSection />}
    </Stack>
  );
}
