import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { getApiBase } from "@/lib/config";
import { formatCount, formatDateTime } from "@/lib/format";

const checks = {
  model: "Provider and model",
  access: "Access and guardrails",
  definitions: "Governed definitions",
  brief: "Agent brief",
};
const labels = {
  current: "Current",
  changed: "Changed",
  missing: "No evidence",
  unstable: "Changed during run",
  fallback: "Fallback used",
  unavailable: "Cannot verify",
};
type Rule = {
  ready: boolean;
  required: boolean;
  revision: string;
  reason: string;
  count: number;
  evaluated_at?: string;
  freshness: Record<keyof typeof checks, keyof typeof labels>;
};

export function ReleaseCheck({
  id,
  connection,
  revision,
}: {
  id: string;
  connection: string;
  revision: string;
}) {
  const url =
    getApiBase() +
    "/agents/custom/" +
    encodeURIComponent(id) +
    "/release-check?connection_id=" +
    encodeURIComponent(connection);
  const [state, set] = useState<Rule>();
  const [error, fail] = useState("");
  const [busy, wait] = useState(false);
  const [writeError, setWriteError] = useState("");
  const [refresh, recheck] = useState(0);
  useEffect(() => setWriteError(""), [url, revision, refresh]);
  useEffect(() => {
    if (busy) return;
    fail("");
    const onVisible = () => {
      if (document.visibilityState === "visible") recheck((n) => n + 1);
    };
    document.addEventListener("visibilitychange", onVisible);
    const controller = new AbortController();
    set(undefined);
    fetch(url, { cache: "no-store", signal: controller.signal })
      .then(async (res) => {
        if (!res.ok) throw new Error("Release checks unavailable in this workspace.");
        const data = await res.json();
        if (!data.freshness) throw new Error("Release evidence unavailable. Check the server version.");
        if (!controller.signal.aborted) set(data);
      })
      .catch((e) => {
        if (!controller.signal.aborted) fail(e.message);
      });
    return () => {
      controller.abort();
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [url, revision, refresh, busy]);
  async function change(rule: Rule) {
    setWriteError("");
    wait(true);
    try {
      const res = await fetch(url, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ required: !rule.required, revision: rule.revision }),
      });
      const data = await res.json();
      if (!res.ok)
        throw new Error(
          typeof data.detail === "string"
            ? data.detail
            : "Could not change the release rule. Check admin access.",
        );
    } catch (e) {
      setWriteError((e as Error).message);
    } finally {
      wait(false);
    }
  }
  return (
    <section
      aria-label="Release check"
      style={{ border: "1px solid var(--b1)", borderRadius: "var(--r2)", padding: 14 }}
    >
      <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
        <strong>Release check</strong>
        {state && (
          <span
            role="status"
            style={{ color: state.ready ? "var(--grn4)" : state.required ? "var(--amb4)" : "var(--t2)" }}
          >
            {state.required ? (state.ready ? "Ready to release" : "Release on hold") : "Advisory"} ·{" "}
            {formatCount(state.count)} certified
          </span>
        )}
        <Button
          style={{ marginLeft: "auto" }}
          variant="ghost"
          size="sm"
          disabled={busy || (!state && !error)}
          onClick={() => recheck((n) => n + 1)}
        >
          {!state && !error ? "Checking…" : "Check freshness"}
        </Button>
        {state && (
          <Button variant="outline" size="sm" disabled={busy} onClick={() => change(state)}>
            {state.required ? "Make advisory" : "Require passing suite"}
          </Button>
        )}
      </div>
      {state && (
        <div style={{ marginTop: 8 }}>
          <div className="aug-fs-xs" style={{ display: "flex", gap: 12, flexWrap: "wrap", color: "var(--t2)" }}>
            {state.evaluated_at && <span>Evaluated {formatDateTime(state.evaluated_at)}</span>}
            {(Object.keys(checks) as (keyof typeof checks)[]).map((key) => {
              const value = state.freshness[key];
              return (
                <span key={key}>
                  {checks[key]} ·{" "}
                  <strong style={{ color: value === "current" ? "var(--grn4)" : "var(--t1)" }}>
                    {labels[value] ?? labels.unavailable}
                  </strong>
                </span>
              );
            })}
          </div>
          <p className="aug-fs-sm" style={{ margin: "6px 0 0", color: "var(--t2)" }}>
            {state.reason || "All certified results match under current conditions."}{" "}
            {state.required
              ? "Checks apply to changes and resumes."
              : "Enable to block unverified changes and resumes."}
          </p>
          <p className="aug-fs-xs" style={{ margin: "6px 0 0", color: "var(--t3)" }}>
            Checking freshness makes no model calls. Choosing “Run evaluation” may use model credits.
          </p>
        </div>
      )}
      {writeError && <p role="alert">{writeError}</p>}
      {error && <p role="alert">{error}</p>}
    </section>
  );
}
