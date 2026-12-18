"use client";
import { useEffect, useState } from "react";
import { AuthControl } from "@/components/AuthControl";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select";
import { installWorkspaceHeader } from "@/lib/workspace";
import { installAuthFetch } from "@/lib/auth";
import { getApiBase } from "@/lib/config";
if (typeof window !== "undefined") {
  installAuthFetch(getApiBase());
  installWorkspaceHeader();
}
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import s from "./cloud.module.css";
const initial = {
  daily_reads: 0,
  daily_assignments: 0,
  unit_micros: 0,
  daily_cents: 0,
  denied: [] as string[],
};
type Rules = typeof initial;
type Revision = { id: string; policy: Rules; message: string };
type Status = {
  version: number;
  hosted: boolean;
  postgres: boolean;
  identity: boolean;
  remote: boolean;
  local_endpoint: boolean;
  production?: Revision;
  staging?: Revision;
  development?: Revision;
  previous?: Revision;
  day: string;
  reads: number;
  assignments: number;
  estimated_usd: number;
  points: { name: string; digest?: string; stores: number }[];
  archives: { key: string; at: string; size: number }[] | null;
  history: {
    id: string;
    action: string;
    at: string;
    actor: string;
    message: string;
  }[];
};
type Preview = {
  edges: {
    table?: string;
    column?: string;
    as?: string;
    role: string;
    confidence?: string;
  }[];
  draft: string;
  live: string;
  note?: string;
};
async function request<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch(
    getApiBase() + path,
    body
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }
      : { cache: "no-store" },
  );
  const data = await response.json().catch(() => null);
  if (!response.ok || !data)
    throw new Error(
      typeof data?.detail === "string"
        ? data.detail
        : "Unable to complete this request. Check access and input.",
    );
  return data;
}
const fields = {
  daily_reads: "Reads per day",
  daily_assignments: "Assignments per day",
  unit_micros: "USD per million reads",
  daily_cents: "Daily budget (US cents)",
};
import { formatPreciseNumber } from "@/lib/format";
const fmt = {
  format: (n: number) => formatPreciseNumber(n, { maximumFractionDigits: 6 }),
};
const policySummary = (p: Rules) =>
  [
    p.daily_reads ? fmt.format(p.daily_reads) + " reads" : "Unlimited reads",
    p.daily_assignments
      ? fmt.format(p.daily_assignments) + " assignments"
      : "Unlimited assignments",
    "$" + fmt.format(p.unit_micros) + "/M",
    p.daily_cents ? "$" + fmt.format(p.daily_cents / 100) + " cap" : "No cap",
    p.denied.length ? "Deny " + p.denied.join(", ") : "No exclusions",
  ].join(" · ");
export default function Cloud() {
  const [data, set] = useState<Status>();
  const [busy, wait] = useState(true);
  const [error, fail] = useState("");
  const [note, notify] = useState("");
  const [policy, edit] = useState(initial);
  const [names, deny] = useState("");
  const [message, describe] = useState("");
  const [sql, write] = useState(
    "SELECT c.Country, SUM(o.Freight) AS freight FROM Orders o JOIN Customers c ON o.CustomerID = c.CustomerID GROUP BY c.Country",
  );
  const [dialect, choose] = useState("sqlite");
  const [preview, report] = useState<Preview>();
  const [point, pick] = useState("");
  const [copy, select] = useState("");
  const draft = {
    ...policy,
    denied: names
      .split(",")
      .map((v) => v.trim().toLowerCase())
      .filter(Boolean),
  };
  const live = data?.production?.policy || initial;
  const selected =
    data?.points.find((p) => p.digest === point) ||
    data?.points.find((p) => p.digest);
  const archived = data?.archives?.some(
    (a) => a.key === selected?.digest + ".pax",
  );
  const archive =
    data?.archives?.find((a) => a.key === copy) || data?.archives?.[0];
  function fill(p: Rules) {
    edit(p);
    deny(p.denied.join(", "));
    report(undefined);
  }
  async function refresh(reset = false) {
    const next = await request<Status>("/cloud/status");
    set(next);
    if (reset)
      fill(
        (next.staging || next.development || next.production)?.policy ||
          initial,
      );
  }
  async function run(job: () => Promise<void>) {
    wait(true);
    fail("");
    notify("");
    try {
      await job();
    } catch (e) {
      fail(e instanceof Error ? e.message : "Request failed");
    } finally {
      wait(false);
    }
  }
  useEffect(() => {
    void run(() => refresh(true));
  }, []);
  function change(action: string) {
    void run(async () => {
      const result = await request<Status>("/cloud/releases", {
        action,
        policy: draft,
        message,
        version: data?.version,
      });
      set((current) =>
        current
          ? {
              ...current,
              ...result,
              staging: result.staging,
              previous: result.previous,
            }
          : current,
      );
      describe("");
      report(undefined);
      if (action === "rollback") fill(result.production?.policy || initial);
      notify(
        (
          {
            commit: "Development revision saved.",
            stage: "Staged for review.",
            publish: "Policy published.",
            rollback: "Prior policy restored.",
          } as Record<string, string>
        )[action],
      );
    });
  }
  function recover(action: string) {
    void run(async () => {
      if (action === "backup") {
        await request("/admin/recovery", { action });
        pick("");
        notify("Backup created.");
      } else {
        const r = await request<{
          key: string;
          entries: number;
          checked: number;
        }>("/cloud/archive", {
          action,
          value: action === "export" ? selected?.digest : archive?.key,
        });
        select(r.key);
        notify(
          action === "export"
            ? "Encrypted " + r.entries + " files."
            : "Restore verified · " +
                r.checked +
                " files checked in isolation.",
        );
      }
      await refresh();
    });
  }
  return (
    <main className={s.shell}>
      <nav>
        <a href="/?tab=home">Pramanyx</a>
        <a href="/coworker">Coworker</a>
        <a href="/notebooks">Notebooks</a>
        <a href="/pipelines">Pipelines</a>
        <a href="/workers">Workers</a>
        <a href="/?tab=evals">Evaluations</a>
        <AuthControl />
      </nav>
      <div className={s.wrap}>
        <div className={s.row}>
          <h1>Pramanyx Cloud</h1>
          <Button
            variant="outline"
            size="sm"
            disabled={busy}
            onClick={() => run(() => refresh(true))}
          >
            Reload
          </Button>
        </div>
        {data && (
          <p>
            {data.hosted ? "Dedicated deployment" : "Local installation"} ·{" "}
            {data.identity ? "Sign-in required" : "Local access"} ·{" "}
            {data.postgres ? "PostgreSQL" : "SQLite"} ·{" "}
            {data.local_endpoint
              ? "Local S3-compatible archives"
              : data.remote
                ? "S3 archives"
                : "Local archives"}
          </p>
        )}
        {(error || note || busy) && (
          <div className={s.notice} role={error ? "alert" : "status"}>
            {error || (busy ? "Working…" : note)}
          </div>
        )}
        {data && (
          <>
            <section>
              <div className={s.row}>
                <h2>Usage</h2>
                <small>{data.day} UTC</small>
              </div>
              <div className={s.grid}>
                {[
                  ["Governed reads", fmt.format(data.reads), live.daily_reads],
                  [
                    "Assignments",
                    fmt.format(data.assignments),
                    live.daily_assignments,
                  ],
                  [
                    "Estimated read cost",
                    "$" + fmt.format(data.estimated_usd),
                    live.daily_cents
                      ? "$" + fmt.format(live.daily_cents / 100)
                      : 0,
                  ],
                ].map(([label, value, limit]) => (
                  <div key={label}>
                    <p>{label}</p>
                    <strong>{value}</strong>
                    {!!limit && <small> / {limit}</small>}
                  </div>
                ))}
              </div>
            </section>
            <div className={s.pair}>
              <section>
                <h2>Access & limits</h2>
                <p>Zero leaves a limit off. Prices are estimates.</p>
                <div className={s.fields}>
                  {(Object.keys(fields) as (keyof typeof fields)[]).map((k) => (
                    <label key={k}>
                      {fields[k]}
                      <Input
                        type="number"
                        min={0}
                        disabled={busy}
                        value={policy[k]}
                        onChange={(e) => {
                          edit({ ...policy, [k]: Number(e.target.value) });
                          report(undefined);
                        }}
                      />
                    </label>
                  ))}
                </div>
                <label>
                  Restricted column names
                  <Input
                    placeholder="email, phone"
                    disabled={busy}
                    value={names}
                    onChange={(e) => {
                      deny(e.target.value);
                      report(undefined);
                    }}
                  />
                </label>
                <label>
                  Change summary
                  <Input
                    maxLength={160}
                    value={message}
                    onChange={(e) => describe(e.target.value)}
                    placeholder="Why is this changing?"
                  />
                </label>
                <div className={s.actions}>
                  <Button
                    size="sm"
                    disabled={busy || !message.trim()}
                    onClick={() => change("commit")}
                  >
                    Commit policy
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={busy}
                    onClick={() => fill(live)}
                  >
                    Load production
                  </Button>
                </div>
              </section>
              <section>
                <div className={s.row}>
                  <h2>Column lineage</h2>
                  <SelectField
                    aria-label="SQL dialect"
                    disabled={busy}
                    value={dialect}
                    onChange={(e) => {
                      choose(e.target.value);
                      report(undefined);
                    }}
                  >
                    {[
                      "sqlite",
                      "duckdb",
                      "bigquery",
                      "postgres",
                      "snowflake",
                      "spark",
                      "trino",
                    ].map((d) => (
                      <option key={d}>{d}</option>
                    ))}
                  </SelectField>
                </div>
                <label>
                  Preview SQL without execution
                  <Textarea
                    rows={4}
                    disabled={busy}
                    value={sql}
                    onChange={(e) => {
                      write(e.target.value);
                      report(undefined);
                    }}
                  />
                </label>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={busy || !sql.trim()}
                  onClick={() =>
                    run(async () =>
                      report(
                        await request<Preview>("/cloud/lineage", {
                          sql,
                          dialect,
                          policy: draft,
                        }),
                      ),
                    )
                  }
                >
                  Preview impact
                </Button>
                {preview && (
                  <>
                    <p>Production · {preview.live || "No rule matched"}</p>
                    <p>Draft · {preview.draft || "No rule matched"}</p>
                    {preview.note && <small>{preview.note}</small>}
                    {preview.edges.map((e, i) => (
                      <div key={i} className={s.line}>
                        <span>
                          {[e.table, e.column].filter(Boolean).join(".") ||
                            "Expression"}
                        </span>
                        <small>
                          {e.role}
                          {e.as ? " → " + e.as : ""} ·{" "}
                          {e.confidence || "unknown"}
                        </small>
                      </div>
                    ))}
                  </>
                )}
              </section>
            </div>
            <section>
              <div className={s.row}>
                <h2>Policy releases</h2>
                <small>Git · revision {data.version}</small>
              </div>
              <div className={s.grid}>
                {(["development", "staging", "production"] as const).map(
                  (key) => (
                    <div key={key}>
                      <b style={{ textTransform: "capitalize" }}>{key}</b>{" "}
                      <code>{data[key]?.id.slice(0, 8)}</code>
                      <p>
                        {data[key]?.message ||
                          (key === "production"
                            ? "Default policy"
                            : "No revision")}
                      </p>
                      {data[key] && (
                        <small>{policySummary(data[key].policy)}</small>
                      )}
                    </div>
                  ),
                )}
              </div>
              <div className={s.actions}>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={
                    busy ||
                    !data.development ||
                    !!data.staging ||
                    data.development.id === data.production?.id
                  }
                  onClick={() => change("stage")}
                >
                  Stage revision
                </Button>
                <Button
                  size="sm"
                  disabled={busy || !data.staging}
                  onClick={() => change("publish")}
                >
                  Publish staged policy
                </Button>
                {data.previous && (
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={busy}
                    onClick={() => change("rollback")}
                  >
                    Roll back to {data.previous.id.slice(0, 8)}
                  </Button>
                )}
              </div>
              {!!data.history.length && (
                <details>
                  <summary>Release history</summary>
                  {data.history.map((h, i) => (
                    <div key={i} className={s.line}>
                      <span>
                        {h.action} · {h.message}
                      </span>
                      <small>
                        {h.actor} · {h.at.slice(0, 16)} UTC
                      </small>
                    </div>
                  ))}
                </details>
              )}
            </section>
            <section>
              <div className={s.row}>
                <h2>Recovery</h2>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={busy}
                  onClick={() => recover("backup")}
                >
                  Create backup
                </Button>
              </div>
              <p>State files only. Back up external databases separately.</p>
              <div className={s.actions}>
                {selected && (
                  <>
                    <SelectField
                      aria-label="Backup"
                      value={selected.digest}
                      onChange={(e) => pick(e.target.value)}
                    >
                      {data.points
                        .filter((p) => p.digest)
                        .map((p) => (
                          <option key={p.digest} value={p.digest}>
                            {p.name} · {p.stores} stores
                          </option>
                        ))}
                    </SelectField>
                    <Button
                      size="sm"
                      disabled={busy || archived}
                      onClick={() => recover("export")}
                    >
                      {archived
                        ? "Already archived"
                        : data.remote
                          ? data.local_endpoint
                            ? "Encrypt and upload locally"
                            : "Encrypt and upload to S3"
                          : "Encrypt local copy"}
                    </Button>
                  </>
                )}
              </div>
              {data.archives === null && <p>Archive storage unavailable.</p>}
              {archive && (
                <div className={s.actions}>
                  <SelectField
                    aria-label="Encrypted archive"
                    value={archive.key}
                    onChange={(e) => select(e.target.value)}
                  >
                    {data.archives?.map((a) => (
                      <option key={a.key} value={a.key}>
                        {a.at.slice(0, 19)} UTC ·{" "}
                        {fmt.format(Math.ceil(a.size / 1024))} KB
                      </option>
                    ))}
                  </SelectField>
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={busy}
                    onClick={() => recover("rehearse")}
                  >
                    Rehearse restore
                  </Button>
                </div>
              )}
            </section>
          </>
        )}
      </div>
    </main>
  );
}
