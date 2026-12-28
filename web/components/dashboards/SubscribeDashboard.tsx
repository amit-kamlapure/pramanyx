"use client";

/**
 * A published dashboard on a rhythm (the study's R21): by email or to a Slack channel as a PDF or a PNG, or as its words through an
 * Action Hub trigger. It is a Briefing subscription, so the one scheduler sends it and every send passes the departure gate. Nothing
 * is sent from here: Preview builds what a send would say and sends nothing.
 *
 * Audit R9 (2026-12-09): "send me this every Monday" could not be said — the rhythm had no weekday and no time, and the
 * dialog did not say whether a first copy went at once. A week takes its weekday and a month its day, each with a time
 * in the person's own clock (turned into the scheduler's UTC cron, `lib/schedules.ts`), and the dialog says when the
 * first copy goes: at its first time, or now as well if the person ticks it.
 */
import { useCallback, useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { FormDialog } from "@/components/ui/dialog";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Segmented } from "@/components/ui/segmented";
import { SelectField } from "@/components/ui/select";
import { toast } from "@/components/ui/toast";
import {
  createBriefSubscription, deleteBriefSubscription, getActionTriggers, getBriefSubscriptions, getSlackBots, previewBriefSubscription,
  type ActionTrigger, type BriefSubscription, type SlackBotSummary,
} from "@/lib/api";
import { signedInEmail } from "@/lib/auth";
import { formatDateTime } from "@/lib/format";
import { WEEKDAYS, myClock, nextRunWords, rhythmCron } from "@/lib/schedules";

const RHYTHMS = [{ value: "day", label: "Every day" }, { value: "week", label: "Every week" }, { value: "month", label: "Every month" }];
const RHYTHM_WORDS: Record<string, string> = { day: "Every day", week: "Every week", month: "Every month", year: "Every year" };
type Way = "email" | "slack" | "trigger";

/** Where a subscription goes, as a person says it. */
export function destinationWords(s: BriefSubscription, bots: SlackBotSummary[], triggers: ActionTrigger[]): string {
  if (s.email_to) return s.email_to;
  if (s.bot_id) return `${s.channel} as ${bots.find(b => b.id === s.bot_id)?.name ?? "a Slack bot"}`;
  return triggers.find(t => t.id === s.trigger_id)?.name ?? "an Action Hub trigger";
}

export function SubscribeDashboard({ open, onClose, connectionId, dashboardId, title, owner }: {
  open: boolean; onClose: () => void; connectionId: string; dashboardId: string; title: string; owner?: string;
}) {
  const signed = !!signedInEmail();
  const [held, setHeld] = useState<BriefSubscription[]>([]);
  const [bots, setBots] = useState<SlackBotSummary[]>([]);
  const [triggers, setTriggers] = useState<ActionTrigger[]>([]);
  const [period, setPeriod] = useState<BriefSubscription["period"]>("week");
  const [weekday, setWeekday] = useState(1);
  const [day, setDay] = useState(1);
  const [time, setTime] = useState("09:00");
  const [nowToo, setNowToo] = useState(false);
  const [way, setWay] = useState<Way>("email");
  const [format, setFormat] = useState<"pdf" | "png">("pdf");
  const [email, setEmail] = useState("");
  const [bot, setBot] = useState("");
  const [channel, setChannel] = useState("");
  const [trigger, setTrigger] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [receipt, setReceipt] = useState("");
  const [preview, setPreview] = useState<{ id: string; words: string } | null>(null);

  const read = useCallback(() => getBriefSubscriptions(connectionId)
    .then(all => setHeld(all.filter(s => s.content === "dashboard" && s.dashboard === dashboardId)))
    .catch(e => setProblem((e as Error).message)), [connectionId, dashboardId]);
  useEffect(() => {
    if (!open) return;
    void read();
    if (signed) { setWay("email"); return; }
    getSlackBots().then(b => { const on = b.filter(x => x.enabled); setBots(on); setBot(v => v || on[0]?.id || ""); }).catch(() => setBots([]));
    getActionTriggers().then(t => { const on = t.filter(x => x.enabled); setTriggers(on); setTrigger(v => v || on[0]?.id || ""); }).catch(() => setTriggers([]));
  }, [open, read, signed]);

  const clock = myClock();
  const rhythm = rhythmCron({ period: period === "year" ? "month" : period as "day" | "week" | "month", weekday, day, time }, clock);
  const firstWords = "cron" in rhythm ? nextRunWords(rhythm.first.toISOString(), new Date(), clock).replace(/^next /, "") : "";
  const ready = "cron" in rhythm && (way === "email" ? !!email.trim() : way === "slack" ? !!bot && !!channel.trim() : !!trigger);
  const subscribe = async () => {
    setBusy(true); setProblem("");
    try {
      if (!("cron" in rhythm)) return;
      // `first_copy_now` is read by the route on create (`routers/briefs.py`); the typed client predates it.
      const body = {
        conn_id: connectionId, name: `${title} · ${rhythm.words}`, period, send_cron: rhythm.cron, content: "dashboard" as const,
        dashboard: dashboardId, ...(owner ? { dashboard_owner: owner } : {}), file_format: format, trigger_id: way === "trigger" ? trigger : "",
        ...(way === "email" ? { email_to: email.trim() } : {}), ...(way === "slack" ? { bot_id: bot, channel: channel.trim() } : {}),
        first_copy_now: nowToo,
      };
      await createBriefSubscription(body);
      setEmail(""); setChannel("");
      toast.success(nowToo ? `Subscribed. A first copy goes within a minute; then ${rhythm.words}.`
        : `Subscribed. Nothing is sent now — the first copy goes ${firstWords}.`);
      await read();
    } catch (e) { setProblem((e as Error).message); } finally { setBusy(false); }
  };
  const remove = async (id: string) => {
    setBusy(true);
    try { await deleteBriefSubscription(id); if (preview?.id === id) setPreview(null); await read(); }
    catch (e) { setProblem((e as Error).message); } finally { setBusy(false); }
  };
  const look = async (id: string) => {
    setBusy(true);
    setPreview(null);
    try {
      const out = await previewBriefSubscription(id);
      setPreview({ id, words: out.error || out.markdown || "Nothing would be sent." });
    } catch (e) { setProblem((e as Error).message); } finally { setBusy(false); }
  };

  const ways = [{ value: "email", label: "Email" }, { value: "slack", label: "Slack" }, ...(triggers.length ? [{ value: "trigger", label: "Action Hub" }] : [])];
  return (
    <FormDialog open={open} onOpenChange={o => { if (!o) onClose(); }} busy={busy} title={`Subscribe to ${title}`} width={560} testId="dashboard-subscribe"
      description={signed
        ? "Preview uses your access. Email refreshes the latest publication with the recipient’s access. Revocation stops future emails. Recipients keep earlier files."
        : "Each delivery refreshes the latest publication. Preview sends nothing."}>
      <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
        <Segmented label="How often" value={period} options={RHYTHMS} onChange={v => setPeriod(v as BriefSubscription["period"])} />
        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
          {period === "week" && (
            <SelectField aria-label="On" data-testid="dashboard-subscribe-weekday" value={String(weekday)} onChange={e => setWeekday(Number(e.target.value))} style={{ width: 160 }}>
              {[1, 2, 3, 4, 5, 6, 0].map(d => <option key={d} value={d}>{`Every ${WEEKDAYS[d]}`}</option>)}
            </SelectField>
          )}
          {period === "month" && (
            <SelectField aria-label="On day" data-testid="dashboard-subscribe-day" value={String(day)} onChange={e => setDay(Number(e.target.value))} style={{ width: 160 }}>
              {Array.from({ length: 28 }, (_, i) => i + 1).map(d => <option key={d} value={d}>{`On day ${d}`}</option>)}
            </SelectField>
          )}
          <Input aria-label="At" data-testid="dashboard-subscribe-time" type="time" value={time} onChange={e => setTime(e.target.value)} style={{ width: 120 }} />
          <span className="aug-fs-sm" style={{ color: "var(--t2)" }}>{`your time (${clock})`}</span>
        </div>
        <span className="aug-fs-sm" data-testid="dashboard-subscribe-when" style={{ color: "var(--t2)" }}>
          {"cron" in rhythm
            ? (nowToo ? `A first copy goes within a minute; then ${rhythm.words}.` : `${rhythm.words}. Nothing is sent now — the first copy goes ${firstWords}.`)
            : rhythm.refused}
        </span>
        <label className="aug-fs-sm" style={{ display: "inline-flex", alignItems: "center", gap: 8, color: "var(--t1)" }}>
          <Checkbox aria-label="Also send a first copy now" checked={nowToo} onChange={e => setNowToo(e.target.checked)} />
          Also send a first copy now
        </label>
        {!signed && <Segmented label="Send by" value={way} options={ways} onChange={v => setWay(v as Way)} />}
        {way === "email" && <Input aria-label="Email address" type="email" placeholder="name@company.com" value={email} onChange={e => setEmail(e.target.value)} />}
        {way === "slack" && (bots.length ? (
          <div style={{ display: "flex", gap: 8 }}>
            <SelectField aria-label="Slack bot" value={bot} onChange={e => setBot(e.target.value)} style={{ flex: 1 }}>
              {bots.map(b => <option key={b.id} value={b.id}>{b.name}</option>)}
            </SelectField>
            <Input aria-label="Slack channel" placeholder="#channel" value={channel} onChange={e => setChannel(e.target.value)} style={{ flex: 1 }} />
          </div>
        ) : <span className="aug-fs-sm" style={{ color: "var(--t2)" }}>No Slack bot is connected yet.</span>)}
        {way === "trigger" && (
          <>
            <SelectField aria-label="Action Hub trigger" value={trigger} onChange={e => setTrigger(e.target.value)}>
              {triggers.map(t => <option key={t.id} value={t.id}>{t.name}</option>)}
            </SelectField>
            <span className="aug-fs-sm" style={{ color: "var(--t2)" }}>A trigger carries the words and no file.</span>
          </>
        )}
        {way !== "trigger" && <Segmented label="File" value={format} options={[{ value: "pdf", label: "PDF" }, { value: "png", label: "PNG" }]} onChange={v => setFormat(v as "pdf" | "png")} />}
        {problem && <span className="aug-fs-sm" role="alert" data-testid="dashboard-subscribe-problem" style={{ color: "var(--t1)" }}>{problem}</span>}
        <div><Button size="sm" data-testid="dashboard-subscribe-save" disabled={!ready || busy} onClick={() => void subscribe()}>Subscribe</Button></div>
        {held.length > 0 && (
          <div data-testid="dashboard-subscriptions" style={{ display: "flex", flexDirection: "column", gap: 6, paddingTop: 14 }}>
            {held.map(s => (
              <div key={s.id} data-testid="dashboard-subscription" className="aug-fs-sm" style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                {/* its rhythm as it was said ("Every Monday at 09:00 Asia/Kolkata", kept in its name), else its period's */}
                <span style={{ flex: 1, minWidth: 0, color: "var(--t1)" }}>{s.name.split(" · ").slice(1).join(" · ") || RHYTHM_WORDS[s.period]} · {destinationWords(s, bots, triggers)}</span>
                {s.last_status && <span style={{ color: "var(--t3)" }}>{s.last_status === "ok" ? "Delivered" : s.last_status === "timeout" ? "Unconfirmed" : s.last_status === "held" ? "Held" : "Failed"}</span>}
                {s.last_delivery?.calculation && <Button size="xs" variant="ghost" aria-expanded={receipt === s.id}
                  onClick={() => setReceipt(receipt === s.id ? "" : s.id)}>Receipt</Button>}
                <Button size="xs" variant="ghost" disabled={busy} onClick={() => void look(s.id)}>Preview</Button>
                <Button size="xs" variant="ghost" disabled={busy} onClick={() => void remove(s.id)}>Remove</Button>
                {s.last_error && <span style={{ flexBasis: "100%", color: "var(--t2)" }}>{s.last_error}</span>}
                {receipt === s.id && s.last_delivery?.calculation && (
                  <div style={{ flexBasis: "100%", color: "var(--t2)", overflowWrap: "anywhere" }}>
                    <div>Published v{s.last_delivery.calculation.published_version} · Source {s.last_delivery.calculation.source}</div>
                    <div>Publication owner {s.last_delivery.calculation.publication_owner || "not recorded"}</div>
                    <div>Scheduled by {s.last_delivery.calculation.submitter} · Calculated as {s.last_delivery.calculation.runner}</div>
                    <div>Destination {s.last_delivery.calculation.audience}</div>
                    {s.last_delivery.checked_at && <div>Access checked {formatDateTime(s.last_delivery.checked_at)}</div>}
                    {s.last_delivery.decision && !s.last_error && <div>{s.last_delivery.decision}</div>}
                    {s.last_delivery.departure_id && <div>Receipt {s.last_delivery.departure_id}</div>}
                  </div>
                )}
              </div>
            ))}
            {preview && <pre className="aug-fs-sm" data-testid="dashboard-subscribe-preview" style={{ margin: 0, whiteSpace: "pre-wrap", color: "var(--t2)" }}>{preview.words}</pre>}
          </div>
        )}
      </div>
    </FormDialog>
  );
}
