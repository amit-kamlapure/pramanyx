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
import { useCallback, useEffect, useState } from "react";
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
import { Card, Chip, Figure, Figures, NeedsRow, ONE_LINE, ROW, ToActOn } from "@/components/clarity/kit";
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

import { Details, FIELDS, Field, Note, Pair, SaveLine, Stack, goTo, plural } from "./settings/parts";

const EMPTY: OrgSettings = {
  company_name: "", website: "", hq_location: "", industry: "",
  currency_code: "", timezone: "", date_format: "", fiscal_year_start_month: 1,
  chart_palette: "", chat_first_home: false, priorities: [],
};

/** The base map choices (`orgsettings/base_map.py`), as a person reads them. */
const BASE_MAPS: Record<string, string> = {
  "": "None — shapes on a blank ground",
  openfreemap: "OpenFreeMap's public map",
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
  share_aggregates: "Allow exporting summary statistics", outside_row_model: "Send row text to an outside model",
  reason_to_read_runs: "Ask for a reason before reading a run", scheduled_model_work: "Model work on its own schedule",
  read_query_history: "Read each warehouse's query history", copy_rows_across_sources: "Copy rows for cross-source joins",
  coworker_models: "The coworker's models through Pramanyx", web_search: "Let the coworker search the web",
  train_own_model: "Train the organisation's own models", coworker_memory_hindsight: "Coworker memory in Hindsight",
};
const fieldWords = (k: string) => FIELD_WORDS[k as keyof OrgSettings] ?? k.replace(/_/g, " ");
const valueWords = (v: unknown) => v === null || v === undefined || v === "" ? "nothing (not set)"
  : typeof v === "boolean" ? (v ? "on" : "off") : typeof v === "object" ? "a different list" : String(v);

/** What is in force for one choice and why, in a sentence (audit R11): "On — set by the former variable … in this
 *  install's environment; choose here to decide" · "Off — not chosen" · "On — chosen by … on …". */
export function allowSaid(st: OrgAllowState | undefined): string {
  if (!st) return "Reading what is in force…";
  const on = st.allowed ? "On" : "Off";
  if (st.source === "environment" || (!st.set && st.allowed)) {
    return `On — set by the former variable ${st.variable || "of the flag it replaced"} in this install's environment; choose here to decide.`;
  }
  if (!st.set) return "Off — not chosen.";
  if (st.chosen_by) return `${on} — chosen by ${st.chosen_by}${st.chosen_at ? ` on ${utcDayWords(st.chosen_at)}` : ""}.`;
  return `${on} — chosen here (who and when were not kept before 10 Dec 2026).`;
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

  useEffect(() => { void load(); }, [load]);

  useEffect(() => {
    getCapabilities()
      .then(c => setMultiTenant(!!c.multi_tenant))
      .catch(() => setMultiTenant(false));   // unknown ⇒ hide, never offer a dead control
  }, []);

  const readOwners = useCallback(() => {
    listOwners()
      .then(d => { setOwners(d.owners); setOwnersFailed(false); })
      .catch(() => setOwnersFailed(true));
  }, []);
  useEffect(() => {
    readOwners();
    window.addEventListener(OWNERS_CHANGED, readOwners);
    return () => window.removeEventListener(OWNERS_CHANGED, readOwners);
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
            {render ? render(o) : (o === "" ? (scope === "workspace" ? "(inherit)" : "(none)") : String(o))}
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
  const ALLOWS: { k: OrgAllowSetting; label: string; hint: string }[] = [
    { k: "share_aggregates", label: "Allow exporting this install's summary statistics",
      hint: "How often packs' claims held here, as counts and rates. Nothing sends them anywhere: a person can export them from this install to pass on. Names, ids and values are never in it." },
    { k: "outside_row_model", label: "Send row text to an outside, cheaper model",
      hint: "TypeSafe's Jev judges text rows before your own strong model. Row text leaves this install." },
    { k: "reason_to_read_runs", label: "Ask for a reason before anyone reads a run's details",
      hint: "The reason is kept with who read it. Exporting the ledger asks too." },
    { k: "scheduled_model_work", label: "Let Pramanyx run model work on its own schedule",
      hint: "Nightly runs of each custom agent's checked questions, and re-tests after reviews, within the Spend budget." },
    { k: "read_query_history", label: "Read each warehouse's own query history",
      hint: "The SQL people ran there, mined for joins, filters and formulas to propose. Statement text is read, never rows; nothing reaches a prompt until a person confirms it." },
    { k: "copy_rows_across_sources", label: "Copy a source's rows into the federation engine for cross-source joins",
      hint: "Only where a source cannot be read in place (an upload, an API mirror, a bucket). Rows leave their source for the session; the answer's door trail says so." },
    { k: "coworker_models", label: "Let the coworker ask its models through Pramanyx",
      hint: "The coworker's model calls are made with your organisation's models and keys. A conversation there, and the answers in it, go to that provider. Each call is recorded and counts against the usage caps." },
    { k: "web_search", label: "Let the coworker search the web for outside context",
      hint: "Holidays, news, an announcement: cited, and never used as a figure about your business. The words searched go to the search provider." },
    { k: "train_own_model", label: "Let the AI Factory train the organisation's own models",
      hint: "Approved metrics, the glossary, published Definitions and confirmed findings become a model of your own, trained on this install's hardware. Nothing leaves the install; the model answers only people who may see every connection it learned from." },
    { k: "coworker_memory_hindsight", label: "Keep what each person asks the coworker to remember in Hindsight (a trial)",
      hint: `What a person asks to be remembered is sent to the Hindsight service at ${s.hindsight_url || "http://127.0.0.1:8888"} and to the model it extracts facts with, and is kept there instead of in Pramanyx — one bank per person. Metrics, corrections, meanings and the ontology never go there. Memories kept before stay in Pramanyx, unread while this is on.` },
  ];
  // Each choice says what is in force and why, and can go back to the install's default (audit R11): "Not chosen"
  // stores nothing, so the former flag's variable answers again — never an explicit Off that looked like the default.
  const allowField = ({ k, label, hint }: { k: OrgAllowSetting; label: string; hint: string }) => {
    const chosen = s[k] ?? null;
    const st = allows?.[k];
    const unsaved = norm(chosen) !== norm(loaded[k]);
    const value = chosen === null ? "" : chosen ? "on" : "off";
    const envOn = st && !st.set && st.allowed;
    const said = unsaved
      ? `${chosen === null ? `Not chosen — the install's default${envOn ? `, On through ${st?.variable}` : ", Off"}` : chosen ? "On" : "Off"} once you save.`
      : allowSaid(st);
    return (
      <div key={k} data-testid={`org-allows-${k}`} data-on={st ? String(unsaved ? (chosen ?? !!envOn) : st.allowed) : undefined}
        data-source={st?.source} style={{ display: "flex", alignItems: "flex-start", gap: 10 }}>
        <span style={{ display: "flex", flexDirection: "column", flex: 1, minWidth: 0 }}>
          <span className="aug-fs-chrome" style={{ color: "var(--t1)" }}>{label}</span>
          <span className="aug-fs-sm" style={{ color: "var(--t3)" }}>{hint}</span>
          <span className="aug-fs-sm" data-testid={`org-allows-${k}-state`}
            style={{ color: envOn && !unsaved ? "var(--amb4)" : "var(--t2)" }}>{said}</span>
        </span>
        <SelectField value={value} aria-label={label} style={{ cursor: "pointer", minWidth: 150 }}
          onChange={(e) => {
            const v = e.target.value;
            setSaved(false);
            setS((prev) => ({ ...prev, [k]: v === "" ? null : v === "on" }));
          }}>
          <option value="">{envOn ? "Not chosen (On via env)" : "Not chosen (Off)"}</option>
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
      <Figures testId="org-figures">
        <Figure label="Industries" testId="fig-industries"
          value={!industries ? "—" : !industries.shipped.length ? "None" : kept === null ? "Every" : `${kept.length} of ${industries.shipped.length}`}
          sub={!industries ? "not read"
            : !industries.shipped.length ? "no industry package ships"
            : kept === null ? "each connection's, detected from its data"
            : kept.length ? <span style={ONE_LINE} title={kept.map(shippedName).join(", ")}>{kept.map(shippedName).join(" · ")}</span>
            : "none — shared knowledge only"} />
        <Figure label="Priorities" testId="fig-priorities" value={formatCount(priorities.length)}
          sub={priorities.length
            ? <span style={ONE_LINE} title={priorities.map(p => p.metric).join(", ")}>{priorities.map(p => p.metric).join(" · ")}</span>
            : "none set this quarter"} />
        <Figure label="Owners reachable" testId="fig-owners" tone={unresolved.length ? "amber" : undefined}
          value={owners === null ? "—" : `${reachable} of ${owners.length}`}
          sub={ownersFailed && owners === null ? "could not be read"
            : owners === null ? "reading…"
            : unresolved.length ? `${unresolved.length} unresolved`
            : owners.length ? "every owner reachable" : "no declaration names an owner"} />
        <Figure label="Exploration budget" testId="fig-budget"
          value={savedBudget > 0 ? compactNumber(savedBudget) : "None"}
          title={savedBudget > 0 ? `${formatCount(savedBudget)} model tokens a month` : undefined}
          sub={savedBudget > 0 ? "model tokens a month, every connection" : "the Explorer's own runs have no monthly cap"} />
      </Figures>

      {/* An unresolved owner is in the one Needs you list too (audit R9): a section in the page's words, drawn only when
          one is — every owner reachable, or the owners unread, is said on the Owners reachable figure above */}
      <ToActOn title="Owners to link" testId="org-needs">
        {unresolved.length > 0 && (
          <NeedsRow key="owners" testId="needs-owners"
            title={`${plural(unresolved.length, "owner")} ${unresolved.length === 1 ? "is" : "are"} unresolved`}
            detail={`${unresolved.map(o => `${o.owner_text} · ${usesLabel(o)}`).join("  ·  ")} — a question for ${unresolved.length === 1 ? "it" : "them"} has nowhere to go`}
            actions={<Button size="xs" variant="secondary"
              onClick={() => goTo("settings-owners", "[data-owner-unlinked] input")}>Link</Button>} />
        )}
      </ToActOn>

      {workspaceId && (
        <div style={{ ...ROW, gap: 6 }}>
          <span className="aug-fs-xs" style={{ color: "var(--t3)", marginRight: 2 }}>Scope</span>
          {(["app", "workspace"] as const).map((sc) => (
            <Button
              key={sc}
              variant={scope === sc ? "secondary" : "ghost"} aria-pressed={scope === sc}
              size="xs"
              onClick={() => { setSaved(false); setScope(sc); }}
            >
              {sc === "app" ? "App default" : (workspaceName || "This workspace")}
            </Button>
          ))}
          {scope === "workspace" && (
            <span className="aug-fs-sm" style={{ color: "var(--t3)" }}>
              Overrides for <b>{workspaceName}</b>. Blank fields inherit the app default; a set value also
              wins over what Pramanyx infers from the data.
            </span>
          )}
        </div>
      )}

      {/* Identity · Localization */}
      <Pair>
        <Card label="Organization">
          <div style={FIELDS}>
            {TextField("company_name", "Company name")}
            {TextField("website", "Website")}
            {TextField("hq_location", "HQ location")}
            {TextField("industry", "Industry")}
          </div>
          <Note>Steers briefings, metric recipes and exploration. A set industry overrides what Pramanyx infers.</Note>
        </Card>
        <Card label="Localization">
          <div style={FIELDS}>
            {SettingSelect("currency_code", "Reporting currency", CURRENCIES)}
            {SettingSelect("timezone", "Timezone", TIMEZONES)}
            {SettingSelect("date_format", "Date format", DATE_FORMATS)}
            {SettingSelect("fiscal_year_start_month", "Fiscal year starts", [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12], (m) => MONTHS[(m as number) - 1])}
          </div>
          <Note>
            The reporting currency says how the organisation reports. A figure keeps its data&apos;s currency — confirmed
            per dataset on its Business profile — and nothing converts: an answer whose data is in another currency
            says so, and that no rate is set.
          </Note>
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
          <Textarea id="org-instructions" aria-label="Instructions for every answer" rows={4}
            value={s.instructions ?? ""} placeholder="Fiscal year starts in February. Exclude test accounts."
            onChange={(e) => { setSaved(false); setS((prev) => ({ ...prev, instructions: e.target.value })); }} />
          <Note>Every question on every connection reads these when it writes its query and its answer. A connection&apos;s own instructions follow them and win where the two disagree.</Note>
        </Card>
      )}

      <Pair>
        <Card label="Display">
          <div style={FIELDS}>
            {SettingSelect("chart_palette", "Chart palette", ["", ...CHART_PALETTE_NAMES], (p) => chartPaletteLabel(String(p)))}
          </div>
          <Note>“Default” follows the light or dark theme.</Note>
          <div style={{ marginTop: 12 }}>
            {BoolField(
              "chat_first_home",
              "Open on the conversation",
              "Land on the chat; the workbench stays one click away.",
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
          <Note>Empty = the default: 24 while the Briefing reads by area, 12 otherwise. Each one is three warehouse queries per Briefing.</Note>
        </Card>

        {/* The exploration principles §7 — the organisation's monthly budget for what the Explorer spends on its
            own initiative. A connection may set its own in the Catalog; the tighter holds. */}
        {app && (
          <Card label="Exploration budget">
            <div style={FIELDS}>
              <Field label="Monthly budget (model tokens)" htmlFor="org-exploration-budget">
                <Input id="org-exploration-budget" inputMode="numeric" placeholder="none"
                  value={s.exploration_monthly_tokens ? String(s.exploration_monthly_tokens) : ""}
                  onChange={(e) => {
                    setSaved(false);
                    const n = Number(e.target.value.replace(/[, ]/g, ""));
                    setS((prev) => ({ ...prev, exploration_monthly_tokens: Number.isFinite(n) && n > 0 ? Math.round(n) : 0 }));
                  }} />
              </Field>
            </div>
            <Note>What the Explorer spends on its own each month, across every connection. Empty = no budget.</Note>
            <Details about="the exploration budget">
              A connection may set its own in the Catalog; the tighter holds, and a held run says so. A person&apos;s own
              Start is capped at what is left, and once it is spent asks before it runs.
            </Details>
          </Card>
        )}
      </Pair>

      {app && (
        <Pair>
          <Card label="What Pramanyx may do">
            <div style={{ display: "flex", flexDirection: "column", gap: 10 }} data-testid="org-allows">
              {ALLOWS.map(allowField)}
            </div>
            <Note>
              Each says what is in force now and why. &quot;Not chosen&quot; is the install&apos;s default: off, unless a
              variable of the flag it replaced is set in this install&apos;s environment. Everything else Pramanyx does
              is part of the platform, not a switch.
            </Note>
          </Card>
          {/* 2026-11-17 — the map drawn under a map answer, in the coworker's card (`orgsettings/base_map.py`). */}
          <Card label="Base map">
            <div style={FIELDS}>
              {SettingSelect("base_map", "Under a map answer", ["", "openfreemap", "own"], (o) => BASE_MAPS[String(o)] ?? String(o))}
              {s.base_map === "own" && (
                <Field label="Your tile server's style URL" htmlFor="org-base-map-url">
                  <Input id="org-base-map-url" value={s.base_map_url ?? ""} onChange={onChange("base_map_url")}
                    placeholder="https://tiles.example.org/styles/basic" />
                </Field>
              )}
            </div>
            <Note>None by default: an answer&apos;s shapes and points are drawn on a blank ground, and its rows never leave.</Note>
            <Details about="the base map">
              With a base map, each viewer&apos;s browser fetches the map squares they look at from that tile server, so
              which squares are viewed leave this install. OpenFreeMap is free and needs no key, sets no cookies and keeps
              no IP addresses in its logs; its data is © OpenStreetMap contributors, credited under every map.
            </Details>
          </Card>
        </Pair>
      )}

      {refusedNote && (
        <div role="alert" data-testid="org-save-refused" className="aug-fs-sm" style={{ color: "var(--amb4)" }}>{refusedNote}</div>
      )}
      <SaveLine saved={saved && !saving} error={error} testId="org-save">
        <Button variant="default" size="sm" onClick={save} disabled={saving}>
          {saving ? "Saving…" : "Save"}
        </Button>
        {dirty && !saving && <Chip tone="amber">unsaved changes</Chip>}
        <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>
          {app ? "Saves what you changed above" : `Saves what you changed in ${workspaceName || "this workspace"}'s overrides`}
        </span>
      </SaveLine>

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
