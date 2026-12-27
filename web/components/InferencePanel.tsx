"use client";

/**
 * InferencePanel — Settings → Models. Choose & change the LLM provider,
 * models, base URLs and API keys at runtime (no restart). Keys are write-only:
 * the server stores them secretvault-encrypted and only ever reports whether a
 * key is set, so nothing sensitive round-trips back to the browser.
 *
 * Redone to `pramanyx-v2/CLARITY.md` (2026-10-12): what is in force first, as four figures — the provider, the roles
 * bound, the fallback, the keys — then what needs a person (a provider with no usable key, a role with no model, a
 * fallback that would be skipped, a bound model with no price), then the form: the provider and its roles beside the
 * fallback, and one Save with the tools beside it. The figures and "Needs you" read the SAVED configuration; the form
 * below is the draft.
 *
 * Last, the providers a person added (2026-11-09): any OpenAI-compatible endpoint, added, edited and removed in a dialog
 * over the page and saved at once — after which it is in both pickers by the name it was given.
 */
import { useCallback, useEffect, useState } from "react";
import {
  addLlmModel, addLlmProvider, cacheProbe, editLlmProvider, getLlmConfig, getLlmModels, getUsageReport, removeLlmModel,
  removeLlmProvider, setLlmConfig, signOutChatgpt, startChatgptSignIn, testLlmConfig,
  type CacheProbeResult, type LlmAddedProvider, type LlmCapability, type LlmConfig, type LlmModelCatalog,
  type LlmTestReport, type UsageReport,
} from "@/lib/api";
import { Card, Chip, Figure, MUTED, NeedsRow, ONE_LINE, ROW, RULE, type Tone } from "@/components/clarity/kit";
import { Button } from "@/components/ui/button";
import { FormDialog } from "@/components/ui/dialog";
import { formatCount } from "@/lib/format";
import { providerLabel } from "@/lib/llmMeta";
import { requestTab } from "@/lib/navigate";
import { Loading, ReadFailed } from "@/components/ui/states";
import { SelectField } from "@/components/ui/select";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Checkbox } from "@/components/ui/checkbox";

import { SectionJump, FIELDS, Field, Note, Pair, Stack, Status, Setup, ToolsMenu, goTo, plural } from "./settings/parts";

const ROLES = ["coder", "narrator", "fast"] as const;
const ROLE_NAME: Record<string, string> = { coder: "Coder", narrator: "Narrator", fast: "Fast" };
const ROLE_USE: Record<string, string> = {
  coder: "SQL & reasoning",
  narrator: "report prose",
  fast: "quick interpretation",
};

// Where context goes (PLATFORM_ARCHITECTURE.md §5b.4) — the governance-relevant axis.
const PRIVACY_META: Record<string, { label: string; tone: Tone; note: string }> = {
  local:            { label: "On-device", tone: "up", note: "Prompts stay on this machine." },
  private_endpoint: { label: "Private endpoint", tone: "plain", note: "Prompts go to your own hosted endpoint." },
  public_api:       { label: "Public API", tone: "amber", note: "Prompts are sent to a third-party API." },
};
const CACHE_NOTE: Record<string, string> = {
  explicit_breakpoint: "prefix-cacheable",
  auto_prefix: "auto prefix-cache",
  auto_prefix_unverified: "prefix-cache unverified",
  none: "no prefix cache",
};
/** The caveat a public-API binding carries — said as a chip, the whole of it on hover. */
const LEAVES = "A bound model sends prompts to a third-party API. Schema, sample rows and findings in the prompt leave "
  + "this machine — bind a local or private-endpoint model for data that must stay in-tenant.";

const MONO = { fontFamily: "var(--font-mono)" } as const;

/** A context window, honestly formatted — 1M reads as "1M", not "1049k". */
function fmtCtx(n: number): string {
  if (n >= 1_000_000) return `${+(n / 1_048_576).toFixed(1)}M ctx`;
  return n >= 1000 ? `${Math.round(n / 1000)}k ctx` : `${n} ctx`;
}

/** Chips describing the model in the FIELD — not the one last saved.
 *
 *  `cap` is the server's profile for the SAVED binding (`_active_model`), so typing a new
 *  id left the *previous* model's chips sitting underneath it. That is how a paid,
 *  1M-context model came to display "free · 33k ctx": `free` was the old `:free` binding's
 *  tier and 33k is `_DEFAULT_CONTEXT`, the "model not recognised" fallback. A panel that
 *  labels a metered model free is the one error this screen must never make.
 *
 *  Truth order: the live catalogue first (it carries the real `context_length` and the real
 *  price, and we already fetch it for the datalist), then the server's declared profile for
 *  the axes a catalogue cannot answer — privacy, prefix-cache, tooling. */
interface ChipSpec { text: string; title: string; tone?: Tone }

function capabilityChips({ cap, typed = "", saved = "", catalog = null, plan = false }: {
  cap: LlmCapability;
  typed?: string;
  saved?: string;
  catalog?: LlmModelCatalog | null;
  /** The provider in the form is paid by a person's plan (the ChatGPT plan): no model on it is "$/token". */
  plan?: boolean;
}): ChipSpec[] {
  const p = PRIVACY_META[cap.privacy_class] ?? PRIVACY_META.private_endpoint;
  const id = typed.trim();
  const entry = id ? (catalog?.models ?? []).find((m) => m.id === id) : undefined;
  const unsaved = !!id && id !== saved;

  const ctx = entry?.context ?? cap.max_context;
  const ctxK = fmtCtx(ctx);
  // `free` means two different things upstream: the catalogue knows the real PRICE, the
  // server marks the `:free` TIER. Prefer the price — that is what actually bills you.
  const cost: string = plan ? "plan"
    : entry?.free !== undefined
      ? (entry.free ? "free" : "per_token")
      : id
        ? (id.endsWith(":free") ? "free" : "per_token")
        : cap.cost;
  return [
    { text: p.label, title: p.note, tone: p.tone },
    { text: ctxK, title: entry?.context
      ? `${formatCount(ctx)} tokens — from the ${catalog?.backend} catalogue`
      : "model context window (drives payload caps) — declared default, not measured" },
    { text: CACHE_NOTE[cap.cache_mode] ?? cap.cache_mode, title: `cache_mode: ${cap.cache_mode}` },
    ...(cap.tooling === "native_tools" ? [{ text: "tools", title: "native tool calling" }] : []),
    { text: cost === "per_token" ? "$/token" : cost === "plan" ? "your plan" : cost,
      title: cost === "plan" ? "cost: your ChatGPT plan pays — no per-call charge; each call draws on its allowance"
        : entry?.free !== undefined
          ? `cost: ${cost} — from the catalogue's own pricing`
          : `cost: ${cost}` },
    ...(unsaved ? [{ text: "unsaved", title: "these describe the id you typed — press Save to bind it", tone: "accent" as Tone }] : []),
    ...(cap.token_accounting === "estimated" ? [{ text: "est. tokens", title: "usage estimated (provider omits a usage block)" }] : []),
  ];
}

function CapabilityRow({ chips, lead }: { chips: ChipSpec[]; lead?: string }) {
  return (
    <div style={{ ...ROW, gap: 5, marginTop: 5 }}>
      {lead && <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>{lead}</span>}
      {chips.map(c => <Chip key={c.text} tone={c.tone} title={c.title}>{c.text}</Chip>)}
    </div>
  );
}

/** A model id field: free text, with the backend's catalogue as suggestions.
 *
 *  Deliberately an input+datalist rather than a select. Model catalogues change
 *  weekly and a closed dropdown that has gone stale means "you cannot use the
 *  model you are paying for" — the list should help, never gate. "Keep" pins a
 *  typed id into the list for next time. */
function ModelField({ context, value, onChange, placeholder, catalog, listId, onKeep, busy, id }: {
  context: string;
  value: string;
  onChange: (v: string) => void;
  placeholder: string;
  catalog: LlmModelCatalog | null;
  listId: string;
  onKeep: (model: string) => void;
  busy: boolean;
  id?: string;
}) {
  const trimmed = value.trim();
  const known = new Set((catalog?.models ?? []).map((m) => m.id));
  const isCustom = (catalog?.custom ?? []).includes(trimmed);
  const canKeep = !!trimmed && !isCustom && !known.has(trimmed);

  return (
    <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
      <Input
        id={id}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        list={listId}
        spellCheck={false}
        autoComplete="off"
        style={{ ...MONO, flex: 1 }}
      />
      {canKeep && (
        <Button
          variant="ghost"
          size="xs"
          disabled={busy}
          onClick={() => onKeep(trimmed)}
          aria-label={`Keep ${context} model ${trimmed} in the list`}
          title="Keep this model in the list for next time"
          style={{ whiteSpace: "nowrap" }}
        >
          Keep
        </Button>
      )}
    </div>
  );
}

/** The fallback has its own catalogue and write target. Switching providers
 * remounts this field, so a delayed response cannot populate another list. */
function FallbackField({ backend, name, value, change }: {
  backend: string; name: string; value: string; change: (model: string) => void;
}) {
  const [showPaid, setShowPaid] = useState(false);
  const [catalog, setCatalog] = useState<LlmModelCatalog | null>(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  useEffect(() => {
    let current = true;
    getLlmModels(backend).then(c => { if (current) setCatalog(c); })
      .catch(() => { if (current) setError("Model list unavailable. Enter a model ID directly."); })
      .finally(() => { if (current) setBusy(false); });
    return () => { current = false; };
  }, [backend]);
  const keep = async (id: string) => {
    setBusy(true);
    setError("");
    try {
      await addLlmModel(backend, id);
      setCatalog(await getLlmModels(backend));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not update the model list.");
    } finally { setBusy(false); }
  };
  const listId = `llm-fallback-models-${backend}`;
  return (
    <>
      <ModelField context="fallback" id="llm-fallback-model" value={value} onChange={change}
        placeholder={`Enter a model ID from ${name}`} catalog={catalog} listId={listId} onKeep={keep} busy={busy} />
      <datalist id={listId}>
        {catalog?.models.filter(m => backend !== "openrouter" || showPaid || m.free)
          .map(m => <option key={m.id} value={m.id}>{m.label ?? m.id}{backend === "openrouter" && !m.free ? " · paid" : ""}</option>)}
      </datalist>
      {backend === "openrouter" && catalog?.models.some(m => !m.free) && (
        <Button variant="ghost" size="xs" style={{ alignSelf: "flex-start" }} onClick={() => setShowPaid(v => !v)}>
          {showPaid ? "Hide paid suggestions" : "Show paid suggestions"}
        </Button>
      )}
      {error && <span role="alert" className="aug-fs-sm" style={{ color: "var(--amb4)" }}>{error}</span>}
    </>
  );
}

/** The shared <datalist> plus the catalogue's provenance and custom entries. */
function CatalogFooter({ catalog, name, busy, error, onRefresh, onRemove, showPaid, onTogglePaid }: {
  showPaid: boolean;
  onTogglePaid: () => void;
  catalog: LlmModelCatalog | null;
  /** The provider's name — an added one's own, which the module's built-in labels do not know. */
  name: string;
  busy: boolean;
  error: string | null;
  onRefresh: () => void;
  onRemove: (model: string) => void;
}) {
  // Free-by-default: the OpenRouter suggestion list starts at the `:free` tier;
  // paid models stay one toggle away (and a typed id always works regardless).
  if (!catalog) return null;
  const custom = catalog.custom ?? [];
  const freeOnly = catalog.backend === "openrouter" && !showPaid;
  const listed = freeOnly ? catalog.models.filter(m => m.free) : catalog.models;
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
      <datalist id={`llm-models-${catalog.backend}`}>
        {listed.map((m) => (
          <option key={m.id} value={m.id}>
            {[m.label ?? m.id,
              m.context ? `${Math.round(m.context / 1000)}k ctx` : "",
              m.free ? "free" : "paid"].filter(Boolean).join(" · ")}
          </option>
        ))}
      </datalist>

      <div className="aug-fs-xs" style={{ ...ROW, color: "var(--t3)" }}>
        <span>
          {catalog.live
            ? `${catalog.live_count} models from ${name}`
            : custom.length > 0
              ? "no live list"
              : "no models — this list comes from the provider"}
          {custom.length > 0 && ` · ${custom.length} custom`}
        </span>
        {catalog.backend === "openrouter" && (
          <Button variant="ghost" size="xs" onClick={onTogglePaid}
                  title={showPaid
                    ? "Suggest only :free models (the default posture)"
                    : "Also suggest paid models — binding one still needs an explicit ack"}>
            {showPaid ? `all ${catalog.models.length} — hide paid` : `${listed.length} free — show paid`}
          </Button>
        )}
        <Button variant="ghost" size="xs" disabled={busy} onClick={onRefresh}>
          {busy ? "…" : "Refresh"}
        </Button>
      </div>

      {/* A failed live fetch is stated, not hidden. There is no built-in list behind
          it any more (2026-08-15) — the suggestions ARE the provider's own catalogue,
          so a failure means an empty picker, and saying so beats a silent blank. The
          field is free text either way: a known id can still be typed straight in. */}
      {!catalog.live && (error || catalog.error) && (
        <div className="aug-fs-sm" style={{ color: "var(--amb4)" }}>
          Couldn’t reach {name} for its model
          list ({error || catalog.error}). Type a model id directly, or Refresh to retry.
        </div>
      )}

      {custom.length > 0 && (
        <div style={{ display: "flex", flexWrap: "wrap", gap: 4 }}>
          {custom.map((m) => (
            <Chip key={m}>
              <span style={MONO}>{m}</span>
              <Button
                variant="plain"
                size="xs"
                disabled={busy}
                onClick={() => onRemove(m)}
                title={`Remove ${m} from the list`}
                aria-label={`Remove ${m} from the list`}
                style={{ height: "auto", padding: "0 2px", margin: 0 }}
              >
                ×
              </Button>
            </Chip>
          ))}
        </div>
      )}
    </div>
  );
}

/** A bound model the ledger saw calls for that no rate covered — its spend is unknown, not zero. */
function unpricedBound(report: UsageReport | null, bound: Array<{ backend: string; model: string }>) {
  if (!report) return [];
  return bound.flatMap(({ backend, model }) => {
    const rows = report.rows.filter(r => String(r.model ?? "") === model
      && (r.provider === undefined || String(r.provider) === backend) && r.unpriced_calls > 0);
    const calls = rows.reduce((n, r) => n + r.unpriced_calls, 0);
    return calls > 0 ? [{ model, calls }] : [];
  });
}

/** What the provider dialog is open for: adding one, or editing or removing one already added. */
type ProviderDialogFor = { mode: "add" } | { mode: "edit"; p: LlmAddedProvider } | { mode: "remove"; p: LlmAddedProvider };

const KEY_STATE: Record<LlmAddedProvider["key_state"], { text: string; tone: Tone }> = {
  set: { text: "key set", tone: "up" },
  unset: { text: "no key", tone: "plain" },
  unreadable: { text: "key unreadable", tone: "down" },
};

/** The server's own reason for a refused write — said in the dialog whose write it was. */
function Refused({ text }: { text: string | null }) {
  if (!text) return null;
  return <div role="alert" data-testid="llm-provider-refused" className="aug-fs-sm"
    style={{ color: "var(--red4)", lineHeight: 1.5 }}>{text}</div>;
}

const ACTIONS = { display: "flex", gap: 8, justifyContent: "flex-end" } as const;

/** Add a provider, or edit one added: its name (fixed once added — every setting names it by it), its base URL, its
 *  key (write-only, and optional: an endpoint may take none) and the model ids to offer where it lists none. */
function ProviderForm({ p, busy, setBusy, onCancel, onDone }: {
  p: LlmAddedProvider | null;
  busy: boolean;
  setBusy: (b: boolean) => void;
  onCancel: () => void;
  onDone: (next: LlmConfig) => void;
}) {
  const [name, setName] = useState(p?.name ?? "");
  const [url, setUrl] = useState(p?.base_url ?? "");
  const [key, setKey] = useState("");
  const [dropKey, setDropKey] = useState(false);
  const [models, setModels] = useState((p?.models ?? []).join("\n"));
  const [err, setErr] = useState<string | null>(null);
  const listed = models.split(/[\n,]/).map(m => m.trim()).filter(Boolean);

  const submit = async () => {
    setBusy(true); setErr(null);
    try {
      onDone(p
        ? await editLlmProvider(p.id, {
          base_url: url.trim(), models: listed,
          // Blank keeps the stored key; the box below is the one way to remove it.
          ...(dropKey ? { api_key: "" } : key.trim() ? { api_key: key.trim() } : {}),
        })
        : await addLlmProvider({ name: name.trim(), base_url: url.trim(), api_key: key.trim(), models: listed }));
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
    setBusy(false);
  };

  return (
    <>
      <Refused text={err} />
      <div style={FIELDS}>
        <Field label="Name" htmlFor="llm-provider-name" meta={p ? <span>· fixed once added</span> : undefined}>
          <Input id="llm-provider-name" value={name} disabled={!!p} autoFocus={!p} placeholder="Mistral"
            onChange={(e) => setName(e.target.value)} />
        </Field>
        <Field label="Base URL" htmlFor="llm-provider-url">
          <Input id="llm-provider-url" value={url} autoFocus={!!p} placeholder="https://api.mistral.ai/v1"
            spellCheck={false} autoComplete="off" style={MONO} onChange={(e) => setUrl(e.target.value)} />
        </Field>
      </div>
      <Field label="API key" htmlFor="llm-provider-key"
        meta={p ? <Chip tone={KEY_STATE[p.key_state].tone}>{KEY_STATE[p.key_state].text}</Chip> : undefined}>
        <Input id="llm-provider-key" type="password" autoComplete="off" value={key} disabled={dropKey}
          onChange={(e) => setKey(e.target.value)}
          placeholder={p?.key_state === "set" ? "•••••••••• (leave blank to keep)"
            : p?.key_state === "unreadable" ? "re-paste the key, or restore PRAMANYX_SECRET_KEY"
            : "paste a key, or leave blank for an endpoint that takes none"} />
      </Field>
      {p && p.key_state !== "unset" && (
        <label className="aug-fs-chrome" style={{ display: "flex", alignItems: "center", gap: 7, cursor: "pointer",
          color: "var(--t2)" }}>
          <Checkbox checked={dropKey} onChange={(e) => setDropKey(e.target.checked)} />
          <span>Remove the stored key — this endpoint takes none</span>
        </label>
      )}
      <Field label="Models" htmlFor="llm-provider-models" meta={<span>· optional, one per line</span>}>
        <Textarea id="llm-provider-models" rows={3} value={models} spellCheck={false} placeholder="mistral-large-latest"
          style={MONO} onChange={(e) => setModels(e.target.value)} />
      </Field>
      <Note>
        Any endpoint that speaks the OpenAI API: Azure OpenAI, Mistral, DeepSeek, xAI, Fireworks, your own vLLM. The key is
        stored encrypted and never shown again. The models are offered in the picker beside any the provider lists itself.
      </Note>
      <div style={ACTIONS}>
        <Button variant="ghost" size="sm" disabled={busy} onClick={onCancel}>Cancel</Button>
        <Button variant="default" size="sm" disabled={busy || !url.trim() || (!p && !name.trim())}
          onClick={() => void submit()} data-testid="llm-provider-submit">
          {busy ? "Saving…" : p ? "Save changes" : "Add provider"}
        </Button>
      </div>
    </>
  );
}

/** Removing one says first what it will clear — the binding every role runs on, the fallback — and the server says
 *  after what it did clear, an organisation's own binding included. */
function RemoveProvider({ p, cfg, busy, setBusy, onCancel, onDone }: {
  p: LlmAddedProvider;
  cfg: LlmConfig;
  busy: boolean;
  setBusy: (b: boolean) => void;
  onCancel: () => void;
  onDone: (next: LlmConfig, removed: { name: string; said: string[] }) => void;
}) {
  const [err, setErr] = useState<string | null>(null);
  const clears = [
    cfg.backend === p.id && "Every role runs on it: that binding and its models are cleared, and calls go to the "
      + "next provider in force until you choose one.",
    cfg.fallback?.backend === p.id && "It is the fallback: the fallback goes back to the built-in order.",
  ].filter((s): s is string => !!s);
  const go = async () => {
    setBusy(true); setErr(null);
    try {
      const r = await removeLlmProvider(p.id);
      onDone(r.config, { name: r.name, said: r.said });
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
    setBusy(false);
  };
  return (
    <>
      <Refused text={err} />
      <div className="aug-fs-sm" style={{ display: "flex", flexDirection: "column", gap: 6, color: "var(--t2)",
        lineHeight: 1.5 }}>
        {clears.map(s => <span key={s}>{s}</span>)}
        <span>Its key and its listed models are deleted. An organisation that chose it as its own provider goes back to
          the deployment&apos;s. The call log keeps what was asked of it.</span>
      </div>
      <div style={ACTIONS}>
        <Button variant="ghost" size="sm" disabled={busy} onClick={onCancel}>Cancel</Button>
        <Button variant="destructive" size="sm" disabled={busy} onClick={() => void go()}
          data-testid="llm-provider-remove-confirm">
          {busy ? "Removing…" : `Remove ${p.name}`}
        </Button>
      </div>
    </>
  );
}

/** One dialog over the page for adding, editing and removing a provider — opened only by its button. */
function ProviderDialog({ open, cfg, onClose, onDone }: {
  open: ProviderDialogFor | null;
  cfg: LlmConfig;
  onClose: () => void;
  onDone: (next: LlmConfig, removed?: { name: string; said: string[] }) => void;
}) {
  const [busy, setBusy] = useState(false);
  const p = open && open.mode !== "add" ? open.p : null;
  const title = !open ? "" : open.mode === "add" ? "Add a provider"
    : open.mode === "edit" ? `Edit ${open.p.name}` : `Remove ${open.p.name}?`;
  return (
    <FormDialog open={!!open} onOpenChange={(o) => { if (!o) onClose(); }} busy={busy} title={title} width={600}
      testId="llm-provider-dialog"
      description={open?.mode === "add" ? "An OpenAI-compatible endpoint, chosen afterwards for the roles or as the fallback."
        : undefined}>
      {/* Keyed by what it is open for, so each opening starts from what is stored, never a cancelled draft. */}
      {open && (open.mode === "remove" && p
        ? <RemoveProvider key={`remove-${p.id}`} p={p} cfg={cfg} busy={busy} setBusy={setBusy} onCancel={onClose}
            onDone={onDone} />
        : <ProviderForm key={p ? `edit-${p.id}` : "add"} p={p} busy={busy} setBusy={setBusy} onCancel={onClose}
            onDone={(next) => onDone(next)} />)}
    </FormDialog>
  );
}

export function InferencePanel() {
  const [cfg, setCfg] = useState<LlmConfig | null>(null);
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const [backend, setBackend] = useState("");
  const [models, setModels] = useState<Record<string, string>>({});
  const [baseUrls, setBaseUrls] = useState<Record<string, string>>({});
  const [keys, setKeys] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [testing, setTesting] = useState(false);
  const [result, setResult] = useState<LlmTestReport | null>(null);
  const [probing, setProbing] = useState(false);
  const [probe, setProbe] = useState<CacheProbeResult | null>(null);
  const [catalog, setCatalog] = useState<LlmModelCatalog | null>(null);
  const [catalogBusy, setCatalogBusy] = useState(false);
  const [catalogErr, setCatalogErr] = useState<string | null>(null);
  // Free-by-default: binding a paid OpenRouter model requires this explicit ack —
  // the server refuses without it, this checkbox is how the user grants it.
  const [showPaid, setShowPaid] = useState(false);
  const [paidAck, setPaidAck] = useState(false);
  // Models pinned to JSON structured output on the CURRENT backend. A model that
  // advertises tool calling and does not do it makes the binding fail by name
  // (`tools_unsupported`); this is how an operator who knows that says "use it anyway".
  const [jsonPins, setJsonPins] = useState<string[]>([]);
  // The fallback binding — where calls go when the primary refuses. "" = the built-in
  // order, "none" = no fallback, else the one chosen backend.
  const [fallbackBackend, setFallbackBackend] = useState("");
  const [fallbackModel, setFallbackModel] = useState("");
  // What the ledger says each model cost — read only to name a bound model with no price. A failed read is said
  // ("prices not checked"), never taken as "every model is priced".
  const [usage, setUsage] = useState<UsageReport | null>(null);
  const [usageFailed, setUsageFailed] = useState(false);
  // The provider dialog — add, edit, remove a provider a person added — and what the last removal said it cleared.
  const [providerDialog, setProviderDialog] = useState<ProviderDialogFor | null>(null);
  const [removed, setRemoved] = useState<{ name: string; said: string[] } | null>(null);
  // The ChatGPT plan's sign-in: busy while the API is asked, the link when the browser would not open a tab,
  // and what a sign-in or sign-out said when it did not go as asked.
  const [planBusy, setPlanBusy] = useState(false);
  const [planLink, setPlanLink] = useState<string | null>(null);
  const [planSaid, setPlanSaid] = useState<string | null>(null);

  const load = useCallback(() =>
    getLlmConfig()
      .then((c) => {
        setLoadErr(null);
        setCfg(c);
        setBackend(c.backend);
        setModels({ ...c.models_set });
        setBaseUrls({ ...c.base_urls_set });
        setKeys({});
        setFallbackBackend(c.fallback?.backend ?? "");
        setFallbackModel(c.fallback?.model ?? "");
        setJsonPins([...(c.json_mode?.[c.backend] ?? [])]);
      })
      .catch((e) => setLoadErr(e instanceof Error ? e.message : String(e))), []);

  const loadCatalog = useCallback((b: string, refresh = false) => {
    if (!b) return;
    setCatalogBusy(true);
    setCatalogErr(null);
    getLlmModels(b, refresh)
      .then((c) => setCatalog(c))
      .catch((e) => setCatalogErr(e instanceof Error ? e.message : String(e)))
      .finally(() => setCatalogBusy(false));
  }, []);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    getUsageReport("provider,model").then(r => { setUsage(r); setUsageFailed(false); })
      .catch(() => setUsageFailed(true));
  }, []);

  // A ChatGPT sign-in finishes in another tab, at the API's callback; this page learns of it by asking. Only the
  // SAVED config is refreshed — the form is a draft, and a person who picked "ChatGPT plan" to sign in keeps it.
  const planPending = !!cfg?.chatgpt_plan?.signing_in;
  const planSignedIn = !!cfg?.chatgpt_plan?.plan_usage;
  useEffect(() => {
    if (!planPending) return;
    const timer = setInterval(() => {
      getLlmConfig().then((c) => setCfg(c)).catch(() => undefined);
    }, 3000);
    return () => clearInterval(timer);
  }, [planPending]);
  // …and when the page is looked at again: the sign-in may have happened in another tab or another browser on this
  // machine, which this page never asked to watch. Seen live on 2026-11-24 — signed in elsewhere, this page still
  // said "not signed in".
  useEffect(() => {
    const refresh = () => {
      if (document.visibilityState === "visible") getLlmConfig().then((c) => setCfg(c)).catch(() => undefined);
    };
    window.addEventListener("focus", refresh);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      window.removeEventListener("focus", refresh);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, []);

  // Refetch when the provider changes — a catalogue belongs to its backend, and
  // showing Anthropic's models while OpenRouter is selected would be worse than
  // showing none. State is only touched in the callbacks, and `ignore` drops a
  // late response: switching provider twice quickly could otherwise land the
  // first fetch after the second and show the wrong backend's models.
  useEffect(() => {
    if (!backend) return;
    let ignore = false;
    getLlmModels(backend)
      .then((c) => { if (!ignore) { setCatalog(c); setCatalogErr(null); } })
      .catch((e) => { if (!ignore) setCatalogErr(e instanceof Error ? e.message : String(e)); })
      .finally(() => { if (!ignore) setCatalogBusy(false); });
    return () => { ignore = true; };
    // A ChatGPT sign-in landing re-reads it too: the account's own list, refused a moment ago, can be read now.
  }, [backend, planSignedIn]);

  const keepModel = (model: string) => {
    if (!backend) return;
    setCatalogBusy(true);
    addLlmModel(backend, model)
      .then(() => loadCatalog(backend))
      .catch((e) => { setCatalogErr(e instanceof Error ? e.message : String(e)); setCatalogBusy(false); });
  };

  const removeModel = (model: string) => {
    if (!backend) return;
    setCatalogBusy(true);
    removeLlmModel(backend, model)
      .then(() => loadCatalog(backend))
      .catch((e) => { setCatalogErr(e instanceof Error ? e.message : String(e)); setCatalogBusy(false); });
  };

  if (loadErr && !cfg) return <ReadFailed what="the model settings" error={loadErr} onRetry={() => void load()} />;
  if (!cfg) return <Loading what="the model settings" />;

  // The providers a person added are in `backends` already; these are their names and what they are.
  const added = cfg.providers ?? [];
  const names = Object.fromEntries(added.map(p => [p.id, p.name]));
  // A provider's name: an added one's own, else the built-in label.
  const label = (b: string) => providerLabel(b, names);
  const addedSel = added.find(p => p.id === backend);

  // An add, an edit or a removal is saved at once, apart from the draft below — which keeps its edits, unless a
  // removal took the provider or the fallback it names: then it follows what is stored, or Save would be refused.
  const onProviderDone = (next: LlmConfig, gone?: { name: string; said: string[] }) => {
    setCfg(next);
    if (!next.backends.includes(backend)) {
      setBackend(next.backend);
      setModels({ ...next.models_set });
      setJsonPins([...(next.json_mode?.[next.backend] ?? [])]);
    }
    if (fallbackBackend && fallbackBackend !== "none" && !next.backends.includes(fallbackBackend)) {
      setFallbackBackend(next.fallback?.backend ?? "");
      setFallbackModel(next.fallback?.model ?? "");
    }
    // An edit can change the models the picker offers for the provider being edited.
    if (providerDialog?.mode === "edit" && providerDialog.p.id === backend) loadCatalog(backend, true);
    setRemoved(gone ?? null);
    setProviderDialog(null);
  };

  const isLocal = cfg.local_backends.includes(backend);
  const needsKey = cfg.needs_key.includes(backend);
  // The ChatGPT plan: its credential is a sign-in, so the form offers that in place of a key field.
  const signInBackends = cfg.sign_in_backends ?? [];
  const isSignIn = signInBackends.includes(backend);
  const plan = cfg.chatgpt_plan;

  const signInToPlan = () => {
    // The tab opens inside the click, before anything is awaited: one opened after an await is a pop-up the
    // browser may block. It is pointed at OpenAI's page once the API has the address.
    const tab = window.open("about:blank", "_blank");
    setPlanBusy(true); setPlanSaid(null); setPlanLink(null);
    startChatgptSignIn()
      .then(({ authorize_url }) => {
        if (tab && !tab.closed) {
          tab.opener = null;
          tab.location.href = authorize_url;
        } else {
          setPlanLink(authorize_url);
        }
        return getLlmConfig().then((c) => setCfg(c));
      })
      .catch((e) => { tab?.close(); setPlanSaid(e instanceof Error ? e.message : String(e)); })
      .finally(() => setPlanBusy(false));
  };

  const signOutOfPlan = () => {
    setPlanBusy(true); setPlanSaid(null);
    signOutChatgpt()
      .then((out) => {
        if (out.revocation && out.revocation !== "revoked") setPlanSaid(`Signed out here; ${out.revocation}.`);
        return getLlmConfig().then((c) => setCfg(c));
      })
      .catch((e) => setPlanSaid(e instanceof Error ? e.message : String(e)))
      .finally(() => setPlanBusy(false));
  };
  // Always {} since 2026-08-15 — no backend ships a default model. Kept because the
  // payload still carries the key; it must never again put a model id in this form.
  // Does this backend honour a JSON-mode pin? The server says so; the UI does not guess,
  // because offering a control that silently does nothing is worse than omitting it.
  const jsonPinnable = (cfg.json_mode_backends ?? []).includes(backend);
  // The distinct models currently bound across the roles — what a pin can apply to.
  const boundModels = Array.from(new Set(
    Object.values(models).map(m => (m ?? "").trim()).filter(Boolean)));

  // Three states, not two. A key that is stored but cannot be decrypted answered
  // "configured" here while the provider rejected it — which sends a person to rotate a
  // key that was fine. `keys_state` names the real fault; `keys_set` is kept for older
  // payloads and now means USABLE.
  const stateOf = (b: string) => cfg.keys_state?.[b] ?? (cfg.keys_set[b] ? "set" : "unset");
  const keyState = stateOf(backend);
  const keySet = keyState === "set";
  const keyUnreadable = keyState === "unreadable";

  const roleDefault = (role: string) => backend === cfg.backend ? cfg.models[role] : undefined;
  // Only offer general chat models actually returned by the selected provider.
  const quickModels = catalog?.backend !== backend || !catalog?.live ? [] :
    catalog.models.filter(m => {
      if (backend === "ollama") return !/embed|rerank/i.test(m.id);
      if (backend === "openrouter" && (!m.id.startsWith("openai/") || (!showPaid && !m.free))) return false;
      return (backend === "openai" || backend === "openrouter") &&
        /^gpt-[0-9]+(?:[.][0-9]+)?o?(?:-mini)?(:free)?$/.test(m.id.replace(/^openai\//, ""));
    }).sort((a, b) => b.id.localeCompare(a.id, "en", { numeric: true })).slice(0, 6);
  const onBackend = (b: string) => {
    setShowPaid(false);
    // Models are backend-specific — a name tuned for the previous provider must never ride
    // along. What DID change: the bindings this operator already chose for `b` are restored
    // rather than cleared. Nothing is invented — an unconfigured backend still fills in
    // nothing, and the field stays free text — but re-selecting a provider no longer asks
    // for a model that was chosen here once already, and the same remembered value is what
    // lets the fallback chain dispatch to that backend at all.
    setBackend(b);
    setModels({ ...(cfg?.models_by_backend?.[b] ?? {}) });
    // Pins are per backend too — carrying the previous provider's over would silently
    // apply a decision made about a different model.
    setJsonPins([...(cfg?.json_mode?.[b] ?? [])]);
    setResult(null);
    setSaved(false);
  };

  // Paid bindings among the typed role models (openrouter only — the `:free`
  // suffix is that catalog's tier marker; BYO-key backends are paid by design).
  const paidBindings = [
    ...(backend === "openrouter"
      ? Object.values(models).filter(m => m && m.trim() && !m.trim().endsWith(":free"))
      : []),
    // The fallback is where calls land when the primary refuses — the moment least likely
    // to be watched, and so the one that must not be able to start billing unnoticed.
    ...(fallbackBackend === "openrouter" && fallbackModel.trim()
      && !fallbackModel.trim().endsWith(":free") ? [fallbackModel.trim()] : []),
  ];

  const save = async () => {
    setSaving(true); setSaved(false); setResult(null);
    try {
      const next = await setLlmConfig({
        backend,
        models: { coder: models.coder || "", narrator: models.narrator || "", fast: models.fast || "" },
        base_urls: isLocal ? { [backend]: baseUrls[backend] || "" } : {},
        keys: Object.fromEntries(Object.entries(keys).filter(([, v]) => v && v.trim())),
        fallback: { backend: fallbackBackend, model: fallbackModel.trim() },
        ...(paidBindings.length > 0 ? { allow_paid: paidAck } : {}),
        // Only for a backend that honours the pin — sending it elsewhere would store a
        // setting nothing reads.
        ...(jsonPinnable ? { json_mode: { [backend]: jsonPins } } : {}),
      });
      setCfg(next);
      setBackend(next.backend);
      setModels({ ...next.models_set });
      setBaseUrls({ ...next.base_urls_set });
      setKeys({});
      setFallbackBackend(next.fallback?.backend ?? "");
      setFallbackModel(next.fallback?.model ?? "");
      setJsonPins([...(next.json_mode?.[next.backend] ?? [])]);
      setSaved(true);
      setTimeout(() => setSaved(false), 2500);
    } catch (e) {
      setResult({ ok: false, backend, error: e instanceof Error ? e.message : String(e) });
    }
    setSaving(false);
  };

  const test = async () => {
    setTesting(true); setResult(null);
    try {
      // What is on the form is what is tested: the models picked beside the provider, saved or not.
      setResult(await testLlmConfig(backend, undefined, true,
        { coder: models.coder || "", narrator: models.narrator || "", fast: models.fast || "" }));
    } catch (e) {
      setResult({ ok: false, backend, error: e instanceof Error ? e.message : String(e) });
    }
    setTesting(false);
  };

  const runProbe = async () => {
    setProbing(true); setProbe(null);
    try {
      const r = await cacheProbe("coder");
      setProbe(r);
      await load();   // the verdict is persisted → reload so the capability chips update
    } catch (e) {
      setProbe({ ok: false, backend, model: models.coder || "", error: e instanceof Error ? e.message : String(e) });
    }
    setProbing(false);
  };

  // What each role's model is, as chips — said once when all three say the same thing.
  const chipsByRole: Record<string, ChipSpec[] | null> = Object.fromEntries(ROLES.map(role => [role,
    cfg.capabilities?.[role]
      ? capabilityChips({ cap: cfg.capabilities[role], typed: models[role] ?? "", saved: cfg.models[role] ?? "", catalog,
          plan: isSignIn })
      : null]));
  const chipsShared = ROLES.every(r => chipsByRole[r])
    && ROLES.every(r => JSON.stringify(chipsByRole[r]) === JSON.stringify(chipsByRole.coder));

  // ── What is in force (the SAVED binding), and what needs a person ──────────────────────────────────────────
  const live = cfg.backend;
  const liveNeedsKey = cfg.needs_key.includes(live);
  const liveKey = stateOf(live);
  // An added provider runs wherever its address says — never "on this machine" by default, as a keyless local one does.
  const liveAdded = added.find(p => p.id === live);
  const hostOf = (url: string) => { try { return new URL(url).host; } catch { return url; } };
  const savedModel = (role: string) => (cfg.models[role] ?? "").trim();
  const boundRoles = ROLES.filter(r => savedModel(r));
  const emptyRoles = ROLES.filter(r => !savedModel(r));
  const distinct = Array.from(new Set(boundRoles.map(savedModel)));
  const classes = new Set(Object.values(cfg.capabilities ?? {}).map((c) => c.privacy_class));
  const privacy = classes.has("public_api") ? "public_api" : classes.has("private_endpoint") ? "private_endpoint"
    : classes.has("local") ? "local" : null;
  const fb = cfg.fallback;
  const chain = fb?.chain ?? [];
  const fbChosen = !!fb?.backend && fb.backend !== "none";
  const keyed = cfg.needs_key;
  const keysUsable = keyed.filter(b => stateOf(b) === "set").length;
  const keysUnreadable = keyed.filter(b => stateOf(b) === "unreadable");
  const chainNoKey = chain.filter(b => keyed.includes(b) && stateOf(b) !== "set");
  const noPrice = unpricedBound(usage, [
    ...boundRoles.map(r => ({ backend: live, model: savedModel(r) })),
    ...(fbChosen && fb?.model ? [{ backend: fb.backend, model: fb.model }] : []),
  ].filter((b, i, all) => all.findIndex(x => x.model === b.model && x.backend === b.backend) === i));

  const liveSignIn = signInBackends.includes(live);
  const needs = [
    liveSignIn && !plan?.plan_usage && (
      <NeedsRow key="sign-in" testId="needs-sign-in"
        title={plan?.signed_in ? "ChatGPT is signed in, but plan use was not allowed" : "Nobody is signed in to the ChatGPT plan"}
        detail={`Every call to it fails until someone signs in and allows plan use${plan?.ended ? ` · the last session: ${plan.ended}` : ""}.`}
        actions={<Button size="xs" variant="secondary" onClick={() => goTo("models-provider", "#llm-chatgpt")}>Sign in</Button>} />
    ),
    liveNeedsKey && liveKey === "unset" && (
      <NeedsRow key="key" testId="needs-key" title={`${label(live)} has no API key`}
        detail="Every call to it fails until a key is pasted."
        actions={<Button size="xs" variant="secondary" onClick={() => goTo("models-provider", "#llm-key")}>Paste a key</Button>} />
    ),
    liveNeedsKey && liveKey === "unreadable" && (
      <NeedsRow key="key" testId="needs-key" title={`${label(live)}'s stored key cannot be decrypted`}
        detail="PRAMANYX_SECRET_KEY is missing or has changed since it was saved; the key itself may be fine."
        actions={<Button size="xs" variant="secondary" onClick={() => goTo("models-provider", "#llm-key")}>Re-paste</Button>} />
    ),
    liveAdded?.key_state === "unreadable" && (
      <NeedsRow key="added-key" testId="needs-key" title={`${liveAdded.name}'s stored key cannot be decrypted`}
        detail="PRAMANYX_SECRET_KEY is missing or has changed since it was saved; the key itself may be fine."
        actions={<Button size="xs" variant="secondary" onClick={() => setProviderDialog({ mode: "edit", p: liveAdded })}>
          Re-paste</Button>} />
    ),
    emptyRoles.length > 0 && (
      <NeedsRow key="roles" testId="needs-roles"
        title={`${plural(emptyRoles.length, "role")} ${emptyRoles.length === 1 ? "has" : "have"} no model · ${emptyRoles.map(r => ROLE_NAME[r]).join(", ")}`}
        detail="Nothing is assumed: a blank role fails its calls, saying so."
        actions={<Button size="xs" variant="secondary" onClick={() => goTo("models-provider", `#llm-model-${emptyRoles[0]}`)}>Choose</Button>} />
    ),
    fbChosen && !fb?.model && (
      <NeedsRow key="fb-model" testId="needs-fallback-model" title={`The fallback, ${label(fb!.backend)}, has no model`}
        detail="Without one this link is skipped, so the fallback does nothing."
        actions={<Button size="xs" variant="secondary" onClick={() => goTo("models-fallback", "#llm-fallback-model")}>Choose</Button>} />
    ),
    chainNoKey.length > 0 && (
      <NeedsRow key="fb-key" testId="needs-fallback-key"
        title={`The fallback ${chainNoKey.length === 1 ? "provider has" : "providers have"} no usable key · ${chainNoKey.map(label).join(", ")}`}
        detail="Choose it as the provider above to paste its key." />
    ),
    fb?.active && (
      <NeedsRow key="fb-active" testId="needs-fallback-active" title="The primary is spent — calls are landing on the fallback"
        detail={chain.length ? `Answering on ${chain.map(label).join(" → ")}.` : undefined} />
    ),
    noPrice.length > 0 && (
      <NeedsRow key="price" testId="needs-price"
        title={noPrice.length === 1 ? `${noPrice[0].model} has no price` : `${noPrice.length} bound models have no price`}
        detail={`${noPrice.map(p => `${noPrice.length > 1 ? p.model + " · " : ""}${plural(p.calls, "call")} unpriced`).join(" · ")}. Spend is unknown for these calls.`}
        actions={<Button size="xs" variant="ghost" onClick={() => requestTab("spend")}>Open Spend</Button>} />
    ),
  ].filter(Boolean);

  const testResult = result && (
    <div className="aug-fs-sm" data-testid="llm-test-result" style={{
      padding: "8px 12px", borderRadius: "var(--r2)", lineHeight: 1.5,
      background: result.ok ? "var(--grn1)" : "var(--red1)",
      border: `1px solid ${result.ok ? "var(--grn2)" : "var(--red2)"}`,
      color: result.ok ? "var(--grn5)" : "var(--red4)",
      ...MONO, wordBreak: "break-word",
    }}>
      {/* Per-model, because the roles can be bound to different models and a
          single headline would hide a narrator or fast binding that is broken. */}
      {result.results?.length ? (
        <div style={{ display: "flex", flexDirection: "column", gap: 3 }}>
          <div style={{ fontWeight: 600 }}>
            {result.ok
              ? `✓ ${label(backend)} — ${result.tested} model${result.tested === 1 ? "" : "s"} responded`
              : `✗ ${result.failed} of ${result.tested} failed`}
          </div>
          {result.results.map((r) => (
            <div key={r.model} style={{ color: r.ok ? "inherit" : "var(--red4)" }}>
              {r.ok ? "✓" : "✗"} {r.model}
              <span style={{ opacity: 0.7 }}>
                {" · "}{r.used_by.join(", ")}{r.ok && r.ms ? ` · ${Math.round(r.ms)}ms` : ""}
              </span>
              {!r.ok && r.error ? <div style={{ paddingLeft: 14 }}>{r.error}</div> : null}
            </div>
          ))}
        </div>
      ) : result.ok
        ? `✓ ${label(backend)} responded${result.model ? ` (${result.model})` : ""}`
        : `✗ ${result.error || "test failed"}`}
    </div>
  );

  // Prefix-cache probe verdict
  const probeResult = probe && (() => {
    const ok = probe.ok && probe.verdict;
    const reuse = probe.verdict === "reuse_active";
    const tone = !ok ? { bg: "var(--red1)", fg: "var(--red4)", bd: "var(--red2)" }
      : reuse ? { bg: "var(--grn1)", fg: "var(--grn5)", bd: "var(--grn2)" }
      : probe.verdict === "no_reuse" ? { bg: "var(--amb1)", fg: "var(--amb5)", bd: "var(--amb2)" }
      : { bg: "var(--bg-3)", fg: "var(--t2)", bd: "var(--b1)" };
    const headline = !ok ? `✗ ${probe.error || "probe failed"}`
      : reuse ? "✓ Prefix cache reused — prefix-aligned prompts pay off here"
      : probe.verdict === "no_reuse" ? "✗ No cross-request prefix reuse — prefix alignment won't help this binding"
      : "~ Inconclusive — measurement was ambiguous; left as declared";
    return (
      <div className="aug-fs-sm" data-testid="llm-probe-result" style={{
        padding: "8px 12px", borderRadius: "var(--r2)", lineHeight: 1.55,
        background: tone.bg, color: tone.fg, border: `1px solid ${tone.bd}`,
        ...MONO, wordBreak: "break-word",
      }}>
        <div>{headline}</div>
        {ok && probe.warm_median_ms != null && (
          <div style={{ opacity: 0.85, marginTop: 3 }}>
            warm {probe.warm_median_ms}ms vs cold {probe.cold_median_ms}ms · ratio {probe.ratio}
            {probe.cache_mode ? ` · recorded cache_mode=${probe.cache_mode}` : ""}
          </div>
        )}
      </div>
    );
  })();

  return (
    <Stack testId="models-panel">
      <Card label="Model overview" right={<SectionJump />}>
      <Status testId="models-figures">
        <Figure label="Provider" value={label(live)} testId="fig-provider"
          sub={<>
            {liveAdded ? <span style={{ ...ONE_LINE, ...MONO }} title={liveAdded.base_url}>{hostOf(liveAdded.base_url)}</span>
              // A sign-in provider has no key either, and is no more on this machine than a keyed one.
              : liveSignIn ? (cfg.chatgpt_plan?.plan_usage
                ? <span style={ONE_LINE} title={cfg.chatgpt_plan.account ?? undefined}>on your ChatGPT plan</span>
                : <Chip tone="amber">not signed in</Chip>)
              : !liveNeedsKey ? <span>runs on this machine</span>
              : liveKey !== "set" && <Chip tone="amber">{liveKey === "unreadable" ? "key unreadable" : "no key"}</Chip>}
            {privacy && <Chip tone={PRIVACY_META[privacy].tone} title={privacy === "public_api" ? LEAVES : PRIVACY_META[privacy].note}>
              {privacy === "public_api" ? "prompts leave this machine" : PRIVACY_META[privacy].label}</Chip>}
          </>} />
        <Figure label="Roles bound" value={`${boundRoles.length} of ${ROLES.length}`} testId="fig-roles"
          tone={emptyRoles.length ? "amber" : undefined}
          sub={distinct.length ? <span style={{ ...ONE_LINE, ...MONO }} title={distinct.join(", ")}>{distinct.join(" · ")}</span> : "no model bound"} />
        <Figure label="Fallback" testId="fig-fallback" title={chain.length ? `Tried in order: ${chain.map(label).join(" → ")}` : undefined}
          value={chain.length ? `${label(chain[0])}${chain.length > 1 ? ` +${chain.length - 1}` : ""}` : "None"}
          sub={<>
            <span style={ONE_LINE}>
              {fb?.model && <span style={MONO}>{fb.model}</span>}
              {fb?.model && chain.length > 1 && " · "}
              {chain.length > 1 && `then ${chain.slice(1).map(label).join(" → ")}`}
              {!fb?.model && chain.length <= 1 && (chain.length ? "the built-in order" : "a failing primary fails the call")}
            </span>
            {fb?.env_pinned && <Chip title="PRAMANYX_FALLBACK_BACKENDS is set in the environment and overrides the choice below.">set by the environment</Chip>}
          </>} />
        <Figure label="Keys" value={`${keysUsable} of ${keyed.length}`} testId="fig-keys"
          sub={keysUnreadable.length
            ? <Chip tone="amber">{plural(keysUnreadable.length, "key")} unreadable</Chip>
            : "providers with a usable key"} />
      </Status>
      </Card>

      {/* The one "Needs you" list counts these (`waiting_pages/install.py`, the same rule) and opens this page;
          here they are with the buttons that settle them (audit R9). What could not be checked is still said. */}
      <Setup testId="models-to-set-right" title="Setup issues">{needs}</Setup>
      {usageFailed && (
        <div className="aug-fs-sm" data-testid="models-prices-unchecked" style={MUTED}>
          Prices not checked · the usage ledger could not be read
        </div>
      )}

      <Pair min={380}>
        <div id="models-provider" style={{ minWidth: 0 }}>
          <Card label="Primary provider">
            <div style={FIELDS}>
              <Field label="Provider">
                <SelectField value={backend} onChange={(e) => onBackend(e.target.value)} aria-label="Provider">
                  {cfg.backends.map((b) => (
                    <option key={b} value={b}>{label(b)}</option>
                  ))}
                </SelectField>
              </Field>

              {/* API key (hosted backends only) */}
              {needsKey && (
                <Field label="API key" htmlFor="llm-key"
                  meta={<Chip tone={keySet ? "up" : keyUnreadable ? "down" : "amber"}>
                    {keySet ? "configured" : keyUnreadable ? "stored, but unreadable" : "not set"}</Chip>}>
                  <Input
                    id="llm-key"
                    type="password"
                    autoComplete="off"
                    value={keys[backend] ?? ""}
                    onChange={(e) => setKeys({ ...keys, [backend]: e.target.value })}
                    placeholder={keySet ? "•••••••••• (leave blank to keep)"
                      : keyUnreadable ? "re-paste the key, or restore PRAMANYX_SECRET_KEY"
                      : "paste API key"}
                  />
                </Field>
              )}

              {/* The ChatGPT plan: a sign-in in place of a key, saved at once — the provider choice is saved with Save. */}
              {isSignIn && (
                <Field label="ChatGPT plan"
                  meta={<Chip tone={plan?.plan_usage ? "up" : "amber"}>
                    {plan?.plan_usage ? "Using ChatGPT plan" : plan?.signed_in ? "plan use not allowed" : "not signed in"}</Chip>}>
                  <div style={{ ...ROW, gap: 8, flexWrap: "nowrap" }}>
                    {plan?.signed_in ? (
                      <>
                        <span className="aug-fs-chrome" style={{ ...ONE_LINE, flex: 1 }} title={plan.account ?? undefined}>
                          {plan.account ?? "Signed in"}</span>
                        <Button id="llm-chatgpt" variant="secondary" size="xs"
                          onClick={() => window.open(plan.usage_url, "_blank", "noopener,noreferrer")}>Manage usage</Button>
                        {!plan.plan_usage && (
                          <Button variant="secondary" size="xs" disabled={planBusy} onClick={signInToPlan}>Sign in again</Button>
                        )}
                        <Button variant="ghost" size="xs" disabled={planBusy} onClick={signOutOfPlan}>Sign out</Button>
                      </>
                    ) : (
                      <>
                        <Button id="llm-chatgpt" size="xs" disabled={planBusy} onClick={signInToPlan}>Continue with ChatGPT</Button>
                        {plan?.signing_in && (
                          <span className="aug-fs-xs" style={{ ...ONE_LINE, color: "var(--t3)" }}>
                            Waiting for you to finish on OpenAI&apos;s page
                            {planLink ? <> — <a href={planLink} target="_blank" rel="noreferrer">open it</a></> : "…"}
                          </span>
                        )}
                      </>
                    )}
                  </div>
                </Field>
              )}

              {/* An added provider: its address and key are edited in its own dialog, saved at once. */}
              {addedSel && (
                <Field label="Base URL" meta={<Chip tone={KEY_STATE[addedSel.key_state].tone}>
                  {KEY_STATE[addedSel.key_state].text}</Chip>}>
                  <div style={{ ...ROW, gap: 8, flexWrap: "nowrap" }}>
                    <span className="aug-fs-chrome" style={{ ...MONO, ...ONE_LINE, flex: 1 }} title={addedSel.base_url}>
                      {addedSel.base_url}</span>
                    <Button variant="ghost" size="xs" onClick={() => setProviderDialog({ mode: "edit", p: addedSel })}>
                      Edit</Button>
                  </div>
                </Field>
              )}

              {/* Base URL (local backends only) */}
              {isLocal && (
                <Field label="Base URL" htmlFor="llm-base-url">
                  <Input
                    id="llm-base-url"
                    value={baseUrls[backend] ?? ""}
                    onChange={(e) => setBaseUrls({ ...baseUrls, [backend]: e.target.value })}
                    placeholder={cfg.base_urls[backend] || ""}
                    style={MONO}
                  />
                </Field>
              )}
            </div>
            {isSignIn && (
              <Note tone={planSaid ? "red" : undefined}>
                {planSaid
                  ?? (plan?.plan_usage
                    ? `Calls on this provider draw on your ChatGPT plan's allowance, not a per-call charge. When it runs out, ${
                      chain.length ? `calls go to the fallback (${label(chain[0])}) until it resets`
                        : "calls fail, saying so, until it resets — choose a fallback to keep answering"}.`
                    : `Sign in from a browser on the machine the API runs on; OpenAI returns you here. The sign-in is stored encrypted on the server.${plan?.ended ? ` The last session: ${plan.ended}.` : ""}`)}
              </Note>
            )}
            {needsKey && (
              <Note tone={keyUnreadable ? "red" : undefined}>
                {keyUnreadable
                  ? "A key is stored but cannot be decrypted — PRAMANYX_SECRET_KEY is missing or has changed since it was saved. The key itself may be perfectly good; the provider will reject it either way."
                  : "Stored encrypted on the server (secretvault). Save before testing a new key."}
              </Note>
            )}

            {/* Models */}
            {quickModels.length > 0 && ROLES.some(r => !models[r]?.trim() && !roleDefault(r)?.trim()) && (
              <div style={{ marginTop: 12 }}>
                <Note>Fill empty roles with one model. Save to apply.</Note>
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 6 }}>
                  {quickModels.map(m =>
                    <Button key={m.id} size="xs" variant="secondary" disabled={catalogBusy || saving}
                      onClick={() => setModels(prev => {
                        const next = { ...prev };
                        for (const r of ROLES) if (!prev[r]?.trim() && !roleDefault(r)?.trim()) next[r] = m.id;
                        return next;
                      })}>{m.id}</Button>)}
                </div>
              </div>
            )}
            <div style={{ display: "flex", flexDirection: "column", gap: 12, marginTop: 14 }}>
              {ROLES.map((role) => (
                <Field key={role} htmlFor={`llm-model-${role}`}
                  label={<><span style={{ color: "var(--t2)" }}>{ROLE_NAME[role]}</span><span>· {ROLE_USE[role]}</span></>}>
                  <ModelField
                    context={ROLE_NAME[role]} id={`llm-model-${role}`}
                    value={models[role] ?? ""}
                    onChange={(v) => setModels({ ...models, [role]: v })}
                    placeholder={roleDefault(role) || "pick a model"}
                    catalog={catalog}
                    listId={`llm-models-${backend}`}
                    onKeep={keepModel}
                    busy={catalogBusy}
                  />
                  {!chipsShared && chipsByRole[role] && <CapabilityRow chips={chipsByRole[role]!} />}
                </Field>
              ))}
              {chipsShared && <CapabilityRow lead="Every role:" chips={chipsByRole.coder!} />}

              <CatalogFooter
                showPaid={showPaid}
                onTogglePaid={() => setShowPaid(v => !v)}
                catalog={catalog}
                name={label(catalog?.backend ?? backend)}
                busy={catalogBusy}
                error={catalogErr}
                onRefresh={() => loadCatalog(backend, true)}
                onRemove={removeModel}
              />
            </div>
            <Note>Choose a listed model or enter its ID.</Note>

            {jsonPinnable && boundModels.length > 0 && (
              <div className="aug-fs-sm" style={{ display: "flex", flexDirection: "column", gap: 6, marginTop: 12,
                color: "var(--t2)" }}>
                <span>
                  <strong>Structured output</strong> · Try JSON mode if a model returns no tool call.
                </span>
                {boundModels.map(m => (
                  <label key={m} className="aug-fs-chrome" style={{ display: "flex", alignItems: "center", gap: 7, cursor: "pointer" }}>
                    <Checkbox
                      checked={jsonPins.includes(m)}
                      onChange={e => setJsonPins(prev =>
                        e.target.checked ? Array.from(new Set([...prev, m])) : prev.filter(x => x !== m))}
                    />
                    <span>Use JSON structured output for <code className="aug-fs-chrome">{m}</code></span>
                  </label>
                ))}
              </div>
            )}
          </Card>
        </div>

        {/* Fallback — where calls go when the primary refuses.
            This used to be reachable only through PRAMANYX_FALLBACK_BACKENDS /
            PRAMANYX_FALLBACK_MODEL_<BACKEND>: invisible from the product, so a deployment
            nobody had set them on ran with a chain that had no model to dispatch with and
            silently skipped every link. An env pin still wins, and says so below. */}
        <div id="models-fallback" style={{ minWidth: 0 }}>
          <Card label="Fallback">
            <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <Field label="Provider">
                <SelectField
                  value={fallbackBackend}
                  onChange={(e) => { setFallbackBackend(e.target.value); setFallbackModel(""); }}
                  aria-label="Fallback provider"
                >
                  <option value="">Built-in order (try each configured provider)</option>
                  <option value="none">No fallback — fail on the primary</option>
                  {cfg.backends.filter((b) => b !== backend).map((b) => (
                    <option key={b} value={b}>
                      {label(b)}
                      {cfg.needs_key.includes(b) && !cfg.keys_set[b] ? " — no key set" : ""}
                    </option>
                  ))}
                </SelectField>
              </Field>

              {fallbackBackend && fallbackBackend !== "none" && (
                <Field label="Model" htmlFor="llm-fallback-model">
                  <FallbackField key={fallbackBackend} backend={fallbackBackend} name={label(fallbackBackend)}
                    value={fallbackModel} change={setFallbackModel} />
                </Field>
              )}
            </div>
            {fallbackBackend && fallbackBackend !== "none" && (
              <Note>All roles use this fallback model. Leave it blank to skip this provider.</Note>
            )}
            <Note>
              {chain.length ? null : <>Calls fail if the primary provider fails. </>}
              Agents without a pinned model inherit these fallback settings.
            </Note>
            {fb?.env_pinned && (
              <Note tone="amber" testId="fallback-env-pinned">
                <code style={MONO}>PRAMANYX_FALLBACK_BACKENDS</code> is set in the environment and overrides the choice
                above — the chain shown is the one used. Unset it to steer the fallback from here.
              </Note>
            )}
          </Card>
        </div>
      </Pair>

      {/* Save, the tools, and what they answered */}
      <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
        {paidBindings.length > 0 && (
          <div className="aug-fs-sm" data-testid="llm-paid-ack" style={{
            lineHeight: 1.5, padding: "8px 12px", borderRadius: "var(--r3)",
            background: "var(--amb1)", color: "var(--amb4)", display: "flex", flexWrap: "wrap", gap: "4px 14px",
            alignItems: "center",
          }}>
            <span>
              {paidBindings.length === 1
                ? <><code>{paidBindings[0]}</code> is a paid model</>
                : `${paidBindings.length} of these are paid models`}
              {" "}— every paid call bills your OpenRouter credit (<code>:free</code> models are the default).
            </span>
            <label style={{ display: "flex", alignItems: "center", gap: 7, cursor: "pointer" }}>
              <Checkbox checked={paidAck}
                onChange={e => setPaidAck(e.target.checked)} />
              <span>Bind {paidBindings.length === 1 ? "it" : "them"} anyway — I accept the charges</span>
            </label>
          </div>
        )}
        <div style={{ ...ROW, gap: 10 }}>
          <Button variant="default" size="sm"
            onClick={save}
            disabled={saving || (paidBindings.length > 0 && !paidAck)}
            title={paidBindings.length > 0 && !paidAck
              ? "A paid model is bound — tick the acknowledgment above to save"
              : undefined}>
            {saving ? "Saving…" : "Save"}
          </Button>
          <ToolsMenu testId="models-tools" tools={[
            { label: testing ? "Testing…" : "Test connection", onSelect: () => void test(), disabled: testing,
              testId: "llm-test" },
            { label: probing ? "Measuring…" : "Measure prefix cache", onSelect: () => void runProbe(), disabled: probing,
              title: "Measure whether this backend reuses a shared prompt prefix across requests, and record the verdict",
              testId: "llm-probe" },
          ]} />
          {(testing || probing) && <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>{testing ? "Testing…" : "Measuring…"}</span>}
          {saved && <span className="aug-fs-xs" style={{ color: "var(--grn4)" }}>✓ Saved</span>}
          {loadErr && <span className="aug-fs-sm" style={{ color: "var(--red4)" }}>Could not re-read the settings: {loadErr}</span>}
        </div>
        {testResult}
        {probeResult}
      </div>

      {/* The providers a person added. Each is saved the moment its dialog says so — apart from the draft above,
          where it then appears in both pickers. */}
      <div id="models-added" style={{ minWidth: 0 }}>
        <Card label="Added providers" testId="llm-added-providers"
          right={<Button variant="ghost" size="xs" onClick={() => setProviderDialog({ mode: "add" })}
            data-testid="llm-provider-add">Add a provider</Button>}>
          {added.length === 0 ? (
            <Note>
              None yet. Any endpoint that speaks the OpenAI API can be added — Azure OpenAI, Mistral, DeepSeek, xAI,
              Fireworks, your own vLLM — and then chosen above for the roles or as the fallback.
            </Note>
          ) : added.map(p => (
            <div key={p.id} data-testid={`llm-provider-${p.id}`}
              className="aug-fs-chrome" style={{ ...ROW, ...RULE, gap: 10, padding: "7px 0", flexWrap: "nowrap" }}>
              <span style={{ fontWeight: 600, whiteSpace: "nowrap" }}>{p.name}</span>
              <span className="aug-fs-sm" style={{ ...MONO, ...ONE_LINE, color: "var(--t3)", flex: 1 }}
                title={p.base_url}>{p.base_url}</span>
              {p.id === live && <Chip tone="accent" title="Every role runs on it">in use</Chip>}
              {p.id === fb?.backend && <Chip title="Calls land on it when the primary refuses">fallback</Chip>}
              <Chip tone={KEY_STATE[p.key_state].tone}>{KEY_STATE[p.key_state].text}</Chip>
              {p.models.length > 0 && <Chip title={p.models.join(", ")}>{plural(p.models.length, "model")}</Chip>}
              <Button variant="ghost" size="xs" onClick={() => setProviderDialog({ mode: "edit", p })}>Edit</Button>
              <Button variant="destructive" size="xs" onClick={() => setProviderDialog({ mode: "remove", p })}>
                Remove</Button>
            </div>
          ))}
          {removed && (
            <Note testId="llm-provider-removed">
              {removed.name} is removed.{removed.said.length > 0 && <> {removed.said.join(" ")}</>}
            </Note>
          )}
        </Card>
      </div>

      <ProviderDialog open={providerDialog} cfg={cfg} onClose={() => setProviderDialog(null)} onDone={onProviderDone} />
    </Stack>
  );
}
