"use client";

/**
 * BriefSchedule — PX-6's wire-or-delete sweep, on the WIRE side.
 *
 * "Push me this briefing on a schedule" was a fully built capability with no form:
 * five typed client wrappers (list / create / update / delete / test) sat in
 * lib/api.ts with zero callers while the backend ran the cron. This card is the
 * missing form. A delivery rides an existing Delivery trigger (webhook /
 * Slack / Jira) — when none exists, the honest state names that door instead of
 * offering a create that cannot deliver anywhere.
 */

import { useCallback, useEffect, useState } from "react";
import {
  createBriefSubscription, deleteBriefSubscription, getActionTriggers,
  getBriefSubscriptions, testBriefSubscription, updateBriefSubscription,
  type ActionTrigger, type BriefSubscription,
} from "@/lib/api";
import { openInApp } from "@/lib/addressOnce";
import { formatTimestamp } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { SelectField } from "@/components/ui/select";
import { Input } from "@/components/ui/input";

const CRON_PRESETS: { label: string; cron: string }[] = [
  { label: "Weekdays 8:00 UTC", cron: "0 8 * * 1-5" },
  { label: "Daily 8:00 UTC", cron: "0 8 * * *" },
  { label: "Mondays 8:00 UTC", cron: "0 8 * * 1" },
];

// Idea 3 — the month and the year send the Briefing written for the period.
const PERIOD_CRON: Record<"month" | "year", { label: string; cron: string }> = {
  month: { label: "1st of the month 8:00 UTC", cron: "0 8 1 * *" },
  year: { label: "1 January 8:00 UTC", cron: "0 8 1 1 *" },
};
const ADJECTIVE: Record<BriefSubscription["period"], string> = {
  day: "daily", week: "weekly", month: "monthly", year: "yearly",
};

/** A row's description. An alert-summary row reads exactly as it always has. */
function describe(s: BriefSubscription): string {
  const what = s.content === "briefing" ? `${ADJECTIVE[s.period]} briefing`
    : s.period === "week" ? "weekly brief" : "daily brief";
  // Arc BR-5 — where it goes when it is not a trigger, and what it replaces
  const via = s.bot_id ? ` · Slack bot to ${s.channel ?? ""}` : "";
  const replaces = s.supersedes
    ? ` · replaces an automation, paused after 7 delivered mornings (${s.delivered ?? 0} so far)` : "";
  return `${what}${s.reader?.startsWith("group:") ? " · " + s.reader.slice(6) : ""}${via}${replaces}`;
}

const field: React.CSSProperties = {
  background: "var(--bg-1)", border: "1px solid var(--b1)", borderRadius: "var(--r2)",
  color: "var(--t1)", padding: "5px 8px",
};

export function BriefSchedule({ connId, daily = false, schema, group, team, cadence }: {
  connId: string; daily?: boolean; schema?: string; group?: string; team?: string; cadence?: BriefSubscription["period"];
}) {
  const [subs, setSubs] = useState<BriefSubscription[]>([]);
  const [triggers, setTriggers] = useState<ActionTrigger[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [note, setNote] = useState("");
  // A Slack-bot row's channel, being changed in place (2026-12-15: a channel renamed in Slack left a schedule naming
  // the old one, and the row offered only Resume, Send a test and Remove).
  const [channelEdit, setChannelEdit] = useState<{ id: string; channel: string } | null>(null);
  const [form, setForm] = useState({ name: "", period: cadence ?? (daily ? "day" : "week") as BriefSubscription["period"],
    content: (cadence || daily ? "briefing" : "alert_summary") as "alert_summary" | "briefing", send_cron: cadence === "month" || cadence === "year" ? PERIOD_CRON[cadence].cron : CRON_PRESETS[daily ? 1 : cadence === "week" ? 2 : 0].cron, trigger_id: "" });
  const presets = (form.period === "month" || form.period === "year")
    ? [PERIOD_CRON[form.period]] : CRON_PRESETS;

  const load = useCallback(async () => {
    try {
      const [s, t] = await Promise.all([
        getBriefSubscriptions(connId), getActionTriggers().catch(() => []),
      ]);
      // a dashboard's subscription is kept on its dashboard; this page schedules the Briefing
      setSubs(s.filter(x => x.content !== "dashboard"));
      setTriggers(t.filter(x => x.enabled));
      setForm(f => ({ ...f, trigger_id: f.trigger_id || t.find(x => x.enabled)?.id || "" }));
      setErr("");
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
    finally { setLoaded(true); }
  }, [connId]);
  useEffect(() => { load(); }, [load]);

  const run = async (fn: () => Promise<unknown>, done: string) => {
    setBusy(true); setErr(""); setNote("");
    try { await fn(); setNote(done); await load(); }
    catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  };

  return (
    <div className="aug-fs-sm" style={{ borderRadius: "var(--r3)",
      background: "var(--bg-2)", padding: 12, margin: "0 0 16px" }}>
      <div style={{ display: "flex", alignItems: "baseline", gap: 8, marginBottom: 8 }}>
        <span style={{ fontWeight: 600, color: "var(--t1)" }}>Scheduled delivery</span>
        <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>
          {/* Audit R9: a row that posts through a Slack bot uses no Delivery trigger — saying "pushed to a Delivery trigger"
              over one, while Delivery listed 0 triggers, was a contradiction. Each row says its own route below. */}
          this briefing, sent on a schedule — through a Slack bot or a Delivery trigger; every schedule is also listed in Schedules &amp; alerts
        </span>
      </div>

      {loaded && subs.length === 0 && triggers.length === 0 && (
        <EmptyState variant="inline"
          title="No delivery destination yet.">
          Set up a webhook or Slack delivery trigger in{" "}
          <Button variant="link" size="xs" onClick={() => openInApp("/?tab=schedules&conn=" + encodeURIComponent(connId))}>
            Schedules &amp; alerts
          </Button>.
        </EmptyState>
      )}

      {subs.map(s => (
        <div key={s.id} style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap",
          padding: "6px 10px", borderRadius: "var(--r2)",
          background: "var(--bg-1)", marginBottom: 6 }}>
          <span className="aug-fs-chrome" style={{ color: "var(--t1)", fontWeight: 500 }}>{s.name}</span>
          <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>
            {describe(s)} ·{" "}
            <span style={{ fontFamily: "var(--font-mono)" }}>{s.send_cron}</span>
          </span>
          <span className="aug-fs-xs" style={{ color: s.last_status === "ok" ? "var(--grn4)"
            : s.last_status ? "var(--red4)" : "var(--t3)" }}>
            {s.last_sent_at
              ? `last sent ${formatTimestamp(s.last_sent_at, "short")} · ${s.last_status}`
              : "never sent yet"}
          </span>
          {s.last_error && (
            <span className="aug-fs-xs" style={{ color: "var(--red4)" }} title={s.last_error}>
              {s.last_error.slice(0, 60)}
            </span>
          )}
          <span style={{ flex: 1 }} />
          {s.bot_id && channelEdit?.id === s.id ? (
            <>
              {team && form.content === "briefing" && <span className="aug-fs-sm">For {team}</span>}
          <Input style={{ ...field, width: 180 }} aria-label="Slack channel" placeholder="#channel"
                value={channelEdit.channel} autoFocus
                onChange={e => setChannelEdit({ id: s.id, channel: e.target.value })}
                onKeyDown={e => { if (e.key === "Escape") setChannelEdit(null); }} />
              <Button size="xs" variant="outline" disabled={busy || !channelEdit.channel.trim()
                || channelEdit.channel.trim() === (s.channel ?? "")}
                onClick={() => run(async () => {
                  await updateBriefSubscription(s.id, {
                    conn_id: s.conn_id, name: s.name, trigger_id: s.trigger_id,
                    period: s.period, send_cron: s.send_cron, enabled: s.enabled,
                    ...(s.content ? { content: s.content } : {}),
                    channel: channelEdit.channel.trim(),
                  });
                  setChannelEdit(null);
                }, `Now goes to ${channelEdit.channel.trim()}.`)}>
                Save channel
              </Button>
              <Button size="xs" variant="ghost" disabled={busy} onClick={() => setChannelEdit(null)}>Cancel</Button>
            </>
          ) : s.bot_id && (
            <Button size="xs" variant="ghost" disabled={busy}
              onClick={() => setChannelEdit({ id: s.id, channel: s.channel ?? "" })}>
              Change channel
            </Button>
          )}
          <Button size="xs" variant="ghost" disabled={busy}
            onClick={() => run(() => updateBriefSubscription(s.id, {
              conn_id: s.conn_id, name: s.name, trigger_id: s.trigger_id,
              period: s.period, send_cron: s.send_cron, enabled: !s.enabled,
              // re-sent as it is: omitting it would save a briefing row back as an alert summary
              ...(s.content ? { content: s.content } : {}),
            }), s.enabled ? "Paused." : "Resumed.")}>
            {s.enabled ? "Pause" : "Resume"}
          </Button>
          <Button size="xs" variant="ghost" disabled={busy}
            onClick={() => run(() => testBriefSubscription(s.id),
              "Test delivery sent — the result is on the row after reload.")}>
            Send a test
          </Button>
          <Button size="xs" variant="ghost" disabled={busy}
            className="text-zinc-500 hover:text-red-400"
            onClick={() => run(() => deleteBriefSubscription(s.id), "Removed.")}>
            Remove
          </Button>
        </div>
      ))}

      {triggers.length > 0 && (
        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap", marginTop: 8 }}>
          {team && form.content === "briefing" && <span className="aug-fs-sm">For {team}</span>}
          <Input style={{ ...field, width: 180 }} placeholder="Name this delivery"
            value={form.name} onChange={e => setForm(f => ({ ...f, name: e.target.value }))} />
          <SelectField style={field} value={form.period}
            onChange={e => {
              const period = e.target.value as BriefSubscription["period"];
              // there is no monthly or yearly alert summary: those periods send the briefing
              setForm(f => (period === "month" || period === "year")
                ? { ...f, period, content: "briefing", send_cron: PERIOD_CRON[period].cron }
                : { ...f, period, send_cron: CRON_PRESETS.some(p => p.cron === f.send_cron) ? f.send_cron : CRON_PRESETS[0].cron });
            }}>
            <option value="week">weekly</option>
            <option value="day">daily</option>
            <option value="month">monthly</option>
            <option value="year">yearly</option>
          </SelectField>
          <SelectField style={field} value={form.content} aria-label="What to send"
            onChange={e => setForm(f => ({ ...f, content: e.target.value as "alert_summary" | "briefing" }))}>
            {(form.period === "week" || form.period === "day") && <option value="alert_summary">alert summary</option>}
            <option value="briefing">briefing for the period</option>
          </SelectField>
          <SelectField style={field} value={form.send_cron}
            onChange={e => setForm(f => ({ ...f, send_cron: e.target.value }))}>
            {presets.map(p => <option key={p.cron} value={p.cron}>{p.label}</option>)}
          </SelectField>
          <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>to</span>
          <SelectField style={field} value={form.trigger_id}
            onChange={e => setForm(f => ({ ...f, trigger_id: e.target.value }))}>
            {triggers.map(t => <option key={t.id} value={t.id}>{t.name} ({t.type})</option>)}
          </SelectField>
          <Button size="sm" disabled={busy || !form.name.trim() || !form.trigger_id}
            onClick={() => run(() => createBriefSubscription({
              conn_id: connId, name: form.name.trim(), trigger_id: form.trigger_id,
              period: form.period, send_cron: form.send_cron, enabled: true,
              ...(form.content === "briefing" ? { content: "briefing" as const, schema_name:schema, briefing_group:group } : {}),
            }), "Scheduled — the first delivery follows the cron.")}>
            Schedule it
          </Button>
        </div>
      )}
      {note && <p className="aug-fs-xs" style={{ color: "var(--grn4)", margin: "8px 0 0" }}>{note}</p>}
      {err && <p className="aug-fs-xs" style={{ color: "var(--red4)", margin: "8px 0 0" }}>{err}</p>}
    </div>
  );
}
