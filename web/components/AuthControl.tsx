"use client";
/* ── VA-10 · the topbar identity control ────────────────────────────────────
   Renders from the SERVED auth config (/auth/config — public by construction):

     · OIDC not configured  → the static avatar the topbar always had
     · hosted OIDC          → redirect through the API for code + PKCE
     · other providers      → Google Identity Services or manual token exchange
     · signed in            → initials chip; click for email + sign out

   The API verifies credentials and issues an HttpOnly session cookie. */
import { useCallback, useEffect, useRef, useState } from "react";
import { getApiBase } from "@/lib/config";
import {
  AUTH_EXPIRED_EVENT, rememberHostedUser, signIn, signOut, signedInEmail, startHostedLogin,
} from "@/lib/auth";
import { FormDialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";

interface AuthConfig {
  oidc_configured: boolean;
  identity_required?: boolean;
  issuer?: string;
  client_id?: string;
  provider?: string;
  signed_in_user?: string | null;
}

declare global {
  interface Window {
    google?: {
      accounts: { id: {
        initialize: (cfg: object) => void;
        renderButton: (el: HTMLElement, cfg: object) => void;
      } };
    };
  }
}

const GSI_SRC = "https://accounts.google.com/gsi/client";

function IdentitySignIn({ issuer }: { issuer?: string }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const endpoint = getApiBase();
  const target = new URL(endpoint, window.location.href);
  const secure = window.isSecureContext && (target.protocol === "https:" ||
    ["localhost", "127.0.0.1", "[::1]"].includes(target.hostname));
  return <>
    <Button size="sm" variant="secondary" onClick={() => { setError(""); setOpen(true); }}>Sign in</Button>
    <FormDialog title="Sign in" open={open} onOpenChange={setOpen} busy={busy} width={440}
      description={secure ? `Use an ID token from ${issuer} to sign in to ${target.origin}.` : "Use HTTPS to sign in."}>
      {secure && <form className="grid gap-3" autoComplete="off" onSubmit={async e => {
        e.preventDefault();
        if (busy) return;
        const field = e.currentTarget.elements.namedItem("credential") as HTMLInputElement;
        const value = field.value.trim();
        field.value = "";
        if (!value || endpoint !== getApiBase()) { setError("Check the server and try again."); return; }
        setBusy(true);
        setError("");
        try {
          if (await signIn(endpoint, value)) { window.location.reload(); return; }
          setError("Sign-in failed. Check your organization and use a current token.");
        } catch { setError("Could not reach the sign-in service."); }
        setBusy(false);
      }}>
        <Input aria-label="ID token" name="credential" placeholder="ID token" type="password"
          autoComplete="off" spellCheck={false} disabled={busy} required />
        {error && <span role="alert">{error}</span>}
        <Button type="submit" variant="secondary" disabled={busy}>{busy ? "Signing in…" : "Continue"}</Button>
      </form>}
    </FormDialog>
  </>;
}

function StaticAvatar() {
  // No identity is configured, so there is no one to name — the avatar alone, in the
  // user-menu frame the signed-in state wears.
  return (
    <div className="aug-user-menu" style={{ padding: 2 }} title="No identity configured">
      <span className="aug-avatar">AU</span>
    </div>
  );
}

/** A sidebar can host the identity and sign-out action in its own account menu. */
export function AuthControl({ renderAccount }: {
  renderAccount?: (email: string | null, logout?: React.ReactNode) => React.ReactNode;
}) {
  const [config, setConfig] = useState<AuthConfig | null>(null);
  const [who, setWho] = useState<string | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [loginFailed, setLoginFailed] = useState(false);
  const buttonHost = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    setWho(signedInEmail());
    const controller = new AbortController();
    fetch(`${getApiBase()}/auth/config`, {
      cache: "no-store", credentials: "include", signal: controller.signal,
    })
      .then(r => (r.ok ? r.json() : null))
      .then((next: AuthConfig | null) => {
        if (controller.signal.aborted) return;
        if (next?.provider === "oidc") {
          const email = next.signed_in_user || null;
          rememberHostedUser(email);
          setWho(email);
          const url = new URL(window.location.href);
          if (url.searchParams.get("signin") === "failed") {
            setLoginFailed(true);
            url.searchParams.delete("signin");
            window.history.replaceState(window.history.state, "", url);
          }
        }
        setConfig(next);
      })
      .catch(() => { if (!controller.signal.aborted) setConfig(null); });
    const expired = () => setWho(null);
    window.addEventListener(AUTH_EXPIRED_EVENT, expired);
    return () => {
      controller.abort();
      window.removeEventListener(AUTH_EXPIRED_EVENT, expired);
    };
  }, []);

  const onCredential = useCallback((resp: { credential?: string }) => {
    if (!resp?.credential) return;
    // The credential is handed to the API once, for an HttpOnly cookie (Track A9); the page
    // keeps only the email. Everything already on screen was fetched without the identity —
    // reload so every panel re-reads as the signed-in principal.
    signIn(getApiBase(), resp.credential).then(ok => { if (ok) window.location.reload(); });
  }, []);

  // Load GIS and render its button only in the signed-out, Google-configured state.
  useEffect(() => {
    if (!config?.oidc_configured || config.provider !== "google" || who) return;
    let cancelled = false;
    const render = () => {
      if (cancelled || !window.google || !buttonHost.current || !config.client_id) return;
      window.google.accounts.id.initialize({
        client_id: config.client_id, callback: onCredential,
      });
      window.google.accounts.id.renderButton(buttonHost.current, {
        type: "standard", size: "small", text: "signin", shape: "rectangular",
      });
    };
    if (window.google) render();
    else {
      let script = document.querySelector(`script[src="${GSI_SRC}"]`) as HTMLScriptElement | null;
      if (!script) {
        script = document.createElement("script");
        script.src = GSI_SRC;
        script.async = true;
        document.head.appendChild(script);
      }
      script.addEventListener("load", render);
      return () => { cancelled = true; script?.removeEventListener("load", render); };
    }
    return () => { cancelled = true; };
  }, [config, who, onCredential]);

  if (!config?.oidc_configured) return renderAccount ? renderAccount(null) : <StaticAvatar />;

  if (!who) {
    return (
      <>
        {renderAccount?.(null)}
        <div style={{ display: "flex", alignItems: "center" }}>
          <div ref={buttonHost} data-testid="gsi-button-host" />
          {config.provider === "oidc" && <>
            {loginFailed && <span role="alert" className="aug-fs-xs mr-2">Sign-in failed. Check your organization account.</span>}
            <Button size="sm" variant="secondary" onClick={() => startHostedLogin(getApiBase())}>
              Sign in with SSO
            </Button>
          </>}
          {config.provider === "generic" && <IdentitySignIn issuer={config.issuer} />}
        </div>
      </>
    );
  }

  const email = who;
  const initials = email.slice(0, 2).toUpperCase();
  const logout = config.provider === "oidc" ? (
    <form method="post" action={`${getApiBase()}/auth/oidc/logout`}>
      <Button type="submit" variant="secondary" size="xs">Sign out</Button>
    </form>
  ) : <Button variant="plain" size="xs" className="h-auto px-2 py-1 aug-fs-xs font-normal"
    style={{ background: "var(--gray-a3)", alignSelf: "flex-start" }}
    onClick={() => { setMenuOpen(false); signOut(getApiBase()).then(() => { setWho(null); window.location.reload(); }); }}>
    Sign out
  </Button>;
  if (renderAccount) return renderAccount(email, logout);
  return (
    <div style={{ position: "relative" }}>
      <Button variant="plain" onClick={() => setMenuOpen(o => !o)} title={email}
        aria-expanded={menuOpen}
        className="aug-user-menu h-auto font-normal">
        <span className="aug-avatar">{initials}</span>
        <span style={{ maxWidth: 140, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
          {email.split("@")[0]}
        </span>
        <span aria-hidden className="aug-mono" style={{ color: "var(--t3)" }}>▾</span>
      </Button>
      {menuOpen && (
        <div style={{
          position: "absolute", right: 0, top: 34, zIndex: 60, minWidth: 200,
          background: "var(--bg-3)", border: "1px solid var(--b2)",
          borderRadius: "var(--r2)", boxShadow: "var(--shadow-sm)", padding: 10,
          display: "flex", flexDirection: "column", gap: 8,
        }}>
          <span className="aug-fs-sm" style={{ color: "var(--t1)", overflowWrap: "anywhere" }}>{email}</span>
          <span className="aug-fs-xs" style={{ color: "var(--t3)" }}>verified by the server on every call</span>
          {logout}
        </div>
      )}
    </div>
  );
}
