"use client";

/**
 * The welcome — "Connect your data · Explore the demo · Ask a question" — the one screen the 2026-12-08 audit's new user
 * called the clearest in the product. It was drawn only on an install that had asked nothing, so a newcomer to a
 * populated install never saw what the product is or where to start (audit R9). Now it is offered there too, as a
 * newcomer's three doors under one line of what the product is, and a person who knows their way closes it: Dismiss is
 * kept in this browser (a convenience, never a record), and the first run of an empty install still opens on it whole.
 */
import { useState } from "react";

import { useExperience } from "@/lib/profiles";
import { Button } from "@/components/ui/button";
import { Icon, type IconName } from "@/components/ui/icon";

/** This browser's "I know my way" for the welcome on a populated install. */
export const WELCOME_DISMISSED_KEY = "pramanyx_welcome_dismissed";

type WelcomeProps = {
  /** An install that has asked nothing: the welcome is the page, and cannot be dismissed. */
  firstRun: boolean;
  onAddConnection: () => void;
  onTryDemo: () => void;
  demoLoading: boolean;
  onAsk: () => void;
};

export function Welcome(props: WelcomeProps) {
  const { ready, profile, scope } = useExperience();
  if (!ready) return null;
  const onboarding = profile.onboarding.trim();
  const storageKey = scope ? `${WELCOME_DISMISSED_KEY}.${JSON.stringify([scope, profile.id, onboarding])}` : WELCOME_DISMISSED_KEY;
  return <WelcomeContent key={storageKey} {...props} onboarding={onboarding} storageKey={storageKey} />;
}

function WelcomeContent({ firstRun, onAddConnection, onTryDemo, demoLoading, onAsk, onboarding, storageKey }:
  WelcomeProps & { onboarding: string; storageKey: string }) {
  const { allows } = useExperience();
  const [dismissed, setDismissed] = useState(() => {
    try { return localStorage.getItem(storageKey) === "1"; } catch { return false; }
  });
  const compact = !firstRun || !!onboarding;
  if (compact && dismissed) return null;
  const dismiss = () => {
    setDismissed(true);
    try { localStorage.setItem(storageKey, "1"); } catch { /* closed for this visit */ }
  };
  const steps = [
    { n: 1, icon: "db", title: "Connect your data", desc: "Connect a database or upload a file.", cta: "Add a connection", accent: "var(--cyn3)", action: onAddConnection },
    { n: 2, icon: "brief", title: "Explore the demo", desc: "Find an outage in 90 days of sample revenue.", cta: demoLoading ? "Loading…" : "Load the demo", accent: "var(--vio3)", action: onTryDemo, busy: demoLoading },
    { n: 3, firstRunOnly: true, icon: "home", title: "Ask a question", desc: "Ask in plain language and inspect the SQL.", cta: "Ask now", accent: "var(--grn3)", action: onAsk },
  ].filter(step => step.firstRunOnly ? allows("chat") && (firstRun || !!onboarding) : allows("catalog"));
  if (!steps.length && !onboarding) return null;
  if (compact) {
    return (
      <section aria-label="Welcome to Pramanyx" data-testid="home-welcome"
        style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
        <span className="aug-fs-chrome" style={{ color: "var(--t2)", lineHeight: 1.5, whiteSpace: "pre-line",
          overflowWrap: "anywhere", minWidth: 0, flex: onboarding ? "1 1 260px" : undefined }}>{onboarding || "New here?"}</span>
        {steps.map(step => (
          <Button key={step.n} size="xs" variant="outline" onClick={step.action} disabled={!!step.busy} title={step.desc}>
            <Icon name={step.firstRunOnly ? "spark" : step.icon as IconName} size={14} />{step.cta}
          </Button>
        ))}
        <Button size="icon-xs" variant="ghost" data-testid="home-welcome-dismiss" onClick={dismiss}
          aria-label="Dismiss" title="Dismiss on this browser"><Icon name="close" size={15} /></Button>
      </section>
    );
  }
  return (
    <section aria-label="Welcome to Pramanyx" data-testid="home-welcome" style={{ background: "var(--bg-2)", borderRadius: "var(--r3)", padding: "22px 24px" }}>
      <div style={{ display: "flex", alignItems: "baseline", gap: 10, marginBottom: 12 }}>
        <div style={{ fontSize: 15, fontWeight: 650, color: "var(--t1)" }}>Welcome to Pramanyx</div>
      </div>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(min(100%,210px),1fr))", gap: 10 }}>
        {steps.map(s => (
          <div key={s.n} style={{ borderRadius: "var(--r2)", padding: 14, background: "var(--bg-3)", display: "flex", flexDirection: "column" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8 }}>
              <span style={{ color: s.accent, display: "inline-flex" }}><Icon name={s.icon as IconName} size={13} /></span>
              <div style={{ fontSize: 13, fontWeight: 600, color: "var(--t1)" }}>{s.title}</div>
            </div>
            <div className="aug-fs-sm" style={{ color: "var(--t3)", lineHeight: 1.5, flex: 1, marginBottom: 12 }}>{s.desc}</div>
            <button onClick={s.action} disabled={!!s.busy} style={{ alignSelf: "flex-start", fontSize: 11, fontWeight: 600, color: s.accent, background: s.accent + "14", border: `1px solid ${s.accent}44`, borderRadius: "var(--r2)", padding: "6px 12px", cursor: s.busy ? "progress" : "pointer", opacity: s.busy ? 0.6 : 1 }}>{s.cta}</button>
          </div>
        ))}
      </div>
    </section>
  );
}
