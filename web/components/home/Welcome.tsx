"use client";

/**
 * The welcome — "Connect your data · Explore the demo · Ask a question" — the one screen the 2026-12-08 audit's new user
 * called the clearest in the product. It was drawn only on an install that had asked nothing, so a newcomer to a
 * populated install never saw what the product is or where to start (audit R9). Now it is offered there too, as a
 * newcomer's three doors under one line of what the product is, and a person who knows their way closes it: Dismiss is
 * kept in this browser (a convenience, never a record), and the first run of an empty install still opens on it whole.
 */
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { Icon, type IconName } from "@/components/ui/icon";

/** This browser's "I know my way" for the welcome on a populated install. */
export const WELCOME_DISMISSED_KEY = "pramanyx_welcome_dismissed";

export function Welcome({ firstRun, onAddConnection, onTryDemo, demoLoading, onAsk }: {
  /** An install that has asked nothing: the welcome is the page, and cannot be dismissed. */
  firstRun: boolean;
  onAddConnection: () => void;
  onTryDemo: () => void;
  demoLoading: boolean;
  onAsk: () => void;
}) {
  // Read after mount: the server draws no localStorage, and a dismissed welcome must not flash in.
  const [dismissed, setDismissed] = useState<boolean | null>(null);
  useEffect(() => {
    try { setDismissed(localStorage.getItem(WELCOME_DISMISSED_KEY) === "1"); }   // eslint-disable-line react-hooks/set-state-in-effect -- read once after mount
    catch { setDismissed(false); }
  }, []);
  if (!firstRun && dismissed !== false) return null;
  const dismiss = () => {
    setDismissed(true);
    try { localStorage.setItem(WELCOME_DISMISSED_KEY, "1"); } catch { /* closed for this visit */ }
  };
  const steps = [
    { n: 1, icon: "db", title: "Connect your data", desc: "Add a database, or upload a CSV / Parquet / Excel file.", cta: "Add a connection", accent: "var(--cyn3)", action: onAddConnection },
    { n: 2, icon: "brief", title: "Explore the demo", desc: "No data handy? Load a synthetic dataset — 90 days of SaaS revenue with a real outage to find.", cta: demoLoading ? "Loading…" : "Load the demo", accent: "var(--vio3)", action: onTryDemo, busy: demoLoading },
    { n: 3, icon: "home", title: "Ask a question", desc: "Ask anything — Pramanyx writes the SQL and runs the Agent for you.", cta: "Ask now", accent: "var(--grn3)", action: onAsk },
  ];
  return (
    <section aria-label="Welcome to Pramanyx" data-testid="home-welcome" style={{ background: "var(--bg-2)", borderRadius: "var(--r3)", padding: "22px 24px" }}>
      <div style={{ display: "flex", alignItems: "baseline", gap: 10, marginBottom: 4 }}>
        <div style={{ fontSize: 15, fontWeight: 650, color: "var(--t1)" }}>{firstRun ? "Welcome to Pramanyx" : "New here? Start with one of these"}</div>
        <span style={{ flex: 1 }} />
        {!firstRun && (
          <Button size="xs" variant="outline" data-testid="home-welcome-dismiss" onClick={dismiss}
            title="Close the welcome in this browser — the rail's ? beside each page says what it is">Dismiss</Button>
        )}
      </div>
      <div style={{ fontSize: 12, color: "var(--t3)", marginBottom: 18, lineHeight: 1.5 }}>
        Autonomous analysis of your data — ask in plain English, get investigated answers. Get started in three steps:
      </div>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(3,1fr)", gap: 10 }}>
        {steps.map(s => (
          <div key={s.n} style={{ borderRadius: "var(--r2)", padding: 14, background: "var(--bg-3)", display: "flex", flexDirection: "column" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8 }}>
              <div style={{ width: 22, height: 22, borderRadius: "50%", background: s.accent + "22", border: `1px solid ${s.accent}55`, color: s.accent, display: "flex", alignItems: "center", justifyContent: "center", fontSize: 11, fontWeight: 700 }}>{s.n}</div>
              <span style={{ color: s.accent, display: "inline-flex" }}><Icon name={s.icon as IconName} size={13} /></span>
              <div style={{ fontSize: 13, fontWeight: 600, color: "var(--t1)" }}>{s.title}</div>
            </div>
            <div className="aug-fs-sm" style={{ color: "var(--t3)", lineHeight: 1.5, flex: 1, marginBottom: 12 }}>{s.desc}</div>
            <button onClick={s.action} disabled={!!s.busy} style={{ alignSelf: "flex-start", fontSize: 11, fontWeight: 600, color: s.accent, background: s.accent + "14", border: `1px solid ${s.accent}44`, borderRadius: "var(--r2)", padding: "6px 12px", cursor: s.busy ? "progress" : "pointer", opacity: s.busy ? 0.6 : 1 }}>{s.cta} →</button>
          </div>
        ))}
      </div>
    </section>
  );
}
