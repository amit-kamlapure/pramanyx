"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { getConnections } from "@/lib/api";
import { formatDateTime, formatPreciseNumber } from "@/lib/format";
import { send, type Run, type Item } from "./portableApi";

type Period = { start: string; end: string; as_of: string };
type Candidate = {
  connection: string;
  engine?: string;
  generation?: number;
  snapshot?: string;
  definition?: number;
  current: boolean;
  eligible: boolean;
  reason: string;
  rank: number | null;
  low_usd: string | null;
  high_usd: string | null;
  price_source: string;
  effective: string;
  missing: string[];
  elapsed_ms: number | null;
};
type Decision = {
  current: string;
  selected: string;
  period: Period;
  price_revision: number;
  query_receipt: string;
  candidates: Candidate[];
};
type Review = { candidates: Candidate[]; review: string; revision: number };
type Info = {
  admin: boolean;
  previous?: number;
  profile?: object;
  history: { id: string; at: string; route: Decision }[];
};

function Summary({ path }: { path: Candidate }) {
  return (
    <div>
      <strong>
        {path.engine === "postgres"
          ? "PostgreSQL"
          : path.engine === "duckdb"
            ? "DuckDB"
            : path.current
              ? "Current source"
              : "Alternative"}{" "}
        {path.connection}
      </strong>
      {path.current ? " · current" : ""}
      {path.eligible ? (
        <div>
          <span>
            {path.high_usd != null
              ? "$" + path.low_usd + "–$" + path.high_usd + " · rank " + path.rank
              : "Unknown price · " + path.missing.join(", ")}
          </span>
          {path.price_source && (
            <span>
              {" "}
              · {path.price_source} ({path.effective})
            </span>
          )}
          <div className="aug-fs-sm" style={{ color: "var(--t2)" }}>
            Snapshot {path.snapshot} · revision {path.definition} · route v{path.generation} ·{" "}
            {formatPreciseNumber(path.elapsed_ms ?? 0, { maximumFractionDigits: 2 })} ms observed
          </div>
        </div>
      ) : (
        <div>Excluded · {path.reason}</div>
      )}
    </div>
  );
}

export function ReportRoutes({
  item,
  conn,
  period,
  busy,
  onBusy,
  onResult,
}: {
  item: Item;
  conn: string;
  period?: Period;
  busy: boolean;
  onBusy: (value: boolean) => void;
  onResult: (run?: Run) => void;
}) {
  const url = "/query/routes/" + conn;
  const [info, setInfo] = useState<Info>();
  const [profile, setProfile] = useState("");
  const [names, setNames] = useState("");
  const [review, setReview] = useState<Review>();
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  async function load() {
    const data = await send<Info>(url + "/" + item.id);
    if (data.admin) {
      const choices = await getConnections();
      setNames(
        choices
          .filter((c) => c.id !== decodeURIComponent(conn) && ["duckdb", "postgres"].includes(c.conn_type))
          .map((c) => c.name + " · " + c.id)
          .join(" / "),
      );
      setProfile(
        JSON.stringify(
          data.profile ?? {
            id: item.id,
            revision: item.revision,
            peer_connection_id: "",
            snapshot: "",
            captured_at: "",
            expires_at: "",
            allow_summary: false,
            card: null,
            expected_bytes: 0,
          },
          null,
          2,
        ),
      );
    }
    setInfo(data);
  }
  async function act(action: "open" | "save" | "compare" | "choose", target?: string) {
    setError("");
    setMessage("");
    onBusy(true);
    setReview(undefined);
    onResult(undefined);
    try {
      if (action === "save") {
        await send(url + "/register", { profile: JSON.parse(profile), previous: info?.previous });
        setMessage("Registration saved.");
      } else if (action === "compare" || action === "choose") {
        const body = { ...period, id: item.id, revision: item.revision };
        if (!target) {
          setReview(await send<Review>(url, body));
          return;
        }
        const run = await send<Run & { receipt: string; route: Decision }>(url, {
          ...body,
          choose: target,
          review: review?.review,
        });
        onResult({ ...run, receipt_id: run.receipt });
        setMessage("Read on " + run.route.selected + " · route receipt " + run.receipt);
      }
      await load();
    } catch (e) {
      setError(String(e));
    } finally {
      onBusy(false);
    }
  }
  return (
    <div style={{ display: "grid", gap: 10 }}>
      {!info && (
        <div>
          <Button size="sm" variant="secondary" disabled={busy} onClick={() => act("open")}>
            Execution routes
          </Button>
        </div>
      )}
      {info && (
        <>
          {info.admin && (
            <>
              <strong>Register this copy · version {info.previous}</strong>
              <div>Peer connections · {names || "No other local connections"}</div>
              <div className="aug-fs-sm">
                Use a matching snapshot ID on both copies. Enter capture and expiry times with UTC offsets.
                Enable aggregate comparison only for an approved peer. A null card leaves the price unknown.
              </div>
              <Textarea
                aria-label="Route registration"
                rows={7}
                value={profile}
                disabled={busy}
                onChange={(e) => {
                  setProfile(e.target.value);
                  setMessage("");
                  setReview(undefined);
                }}
              />
              <div>
                <Button size="sm" variant="secondary" disabled={busy} onClick={() => act("save")}>
                  Save registration
                </Button>
              </div>
            </>
          )}
          {period && (
            <>
              <div>
                Compare authorized copies for this period. Each comparison and confirmation runs up to two
                metered checks. Only aggregate results and row fingerprints leave each engine.
              </div>
              <div>
                <Button size="sm" variant="secondary" disabled={busy} onClick={() => act("compare")}>
                  Compare routes
                </Button>
              </div>
              {review && (
                <div data-testid="route-review">
                  <div>Per-read estimates in USD · SQL budget revision {review.revision}</div>
                  {review.candidates.map((path) => (
                    <div
                      key={path.current ? "current" : "alternative"}
                      style={{
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "space-between",
                        paddingBlock: 10,
                        borderBottom: "1px solid var(--b1)",
                      }}
                    >
                      <Summary path={path} />
                      {path.eligible && (
                        <Button
                          variant={path.current ? "default" : "secondary"}
                          size="sm"
                          disabled={busy}
                          onClick={() => act("choose", path.connection)}
                        >
                          {path.current ? "Use current" : "Use alternative"}
                        </Button>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </>
          )}
          {info.history.length > 0 && <strong>Recent route receipts</strong>}
          {info.history.map(({ id, at, route }) => (
            <div key={id} data-testid="route-history">
              <div>
                {formatDateTime(at)} · {route.selected} · {route.period.start} → {route.period.end}
              </div>
              <div className="aug-fs-sm">
                {id} · query {route.query_receipt} · budget revision {route.price_revision}
              </div>
              {route.candidates.map((path) => (
                <Summary key={path.current ? "current" : "alternative"} path={path} />
              ))}
            </div>
          ))}
        </>
      )}
      {message && <div role="status">{message}</div>}
      {error && <div role="alert">{error}</div>}
    </div>
  );
}
