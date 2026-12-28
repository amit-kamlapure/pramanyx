"use client";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { formatMoney, formatDateTime } from "@/lib/format";
import { send } from "./portableApi";

type Range = { start: string; end: string; as_of: string; id: string; revision: number };
type Reading = {
  receipt: string;
  values: { net_sales: number; posted_refunds: number; gross_sales: number; completed_orders: number };
};
type Entry = {
  kind: string;
  received: string;
  revision: number;
  actor: string;
  text?: string;
  offer?: string;
  current?: Reading;
};
type Head = Entry & { current: Reading; prior: Reading; baseline: Range };
type Summary = { case: string; period: Range; pending?: boolean; canAccept: boolean };
type CaseView = Summary & {
  events: [Head, ...Entry[]];
  history?: Entry[];
  decision?: string;
  controller: string;
  version: number;
  incident: string;
  canControl: boolean;
  canDecide: boolean;
  offered: boolean;
  definition: { query: string; reviewer: string; revision: number; meaning: string };
};
function path(conn: string) {
  return "/query/portable/" + encodeURIComponent(conn) + "/cases";
}
const amount = (x: number) => formatMoney(x / 100, "$");
const stack = { display: "grid", gap: 12, minWidth: 0 };
const line = { display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" as const };
function Comparison({ row, title }: { row: Reading; title: string }) {
  const v = row.values;
  return (
    <div
      style={{ ...stack, gap: 4, padding: 12, borderRadius: "var(--r3)", border: "1px solid var(--b1)" }}
    >
      <strong>
        {title} · {amount(v.net_sales)}
      </strong>
      <span>
        {v.completed_orders} completed · {amount(v.gross_sales)} gross − {amount(v.posted_refunds)} posted
        refunds
      </span>
      <span className="aug-fs-sm" style={{ color: "var(--t2)" }}>
        SQL receipt {row.receipt}
      </span>
    </div>
  );
}
function Changes({ prior, current }: { prior: Reading; current: Reading }) {
  const delta = (key: keyof Reading["values"]) => current.values[key] - prior.values[key];
  return (
    <div>
      Net change {amount(delta("net_sales"))} · Gross change {amount(delta("gross_sales"))} · Refund change{" "}
      {amount(delta("posted_refunds"))}
    </div>
  );
}
export function RetailCases({ conn, onOpen }: { conn: string; onOpen: (id: string) => void }) {
  const [items, set] = useState<Summary[]>([]);
  const [error, fail] = useState(false);
  useEffect(() => {
    let live = true;
    set([]);
    fail(false);
    if (conn)
      send<Summary[]>(path(conn))
        .then((data) => {
          if (live) set(data);
        })
        .catch(() => {
          if (live) fail(true);
        });
    return () => {
      live = false;
    };
  }, [conn]);
  if (error) return <div className="aug-fs-sm">Retail cases unavailable for this connection.</div>;
  if (!items.length) return null;
  return (
    <section style={stack}>
      <strong>Retail cases</strong>
      {items.map((v) => (
        <div key={v.case} style={line}>
          <Button variant="link" onClick={() => onOpen(v.case)}>
            Net sales · {v.period.start} to {v.period.end}
          </Button>
          {v.pending ? "Review correction" : v.canAccept ? "Handoff offered" : v.case.slice(-8)}
        </div>
      ))}
    </section>
  );
}

export function RetailCase({ conn, period, lookup }: { conn: string; period?: Range; lookup?: string }) {
  const [view, set] = useState<CaseView>();
  const [busy, lock] = useState(false);
  const [error, fail] = useState("");
  const [finding, note] = useState("");
  const [email, assign] = useState("");
  const [decision, choose] = useState("");
  const [review, explain] = useState("");
  useEffect(() => {
    let live = true;
    if (lookup && conn) {
      lock(true);
      send<CaseView>(path(conn) + "/" + encodeURIComponent(lookup))
        .then((data) => {
          if (live) set(data);
        })
        .catch((e) => {
          if (live) fail(String(e));
        })
        .finally(() => {
          if (live) lock(false);
        });
    }
    return () => {
      live = false;
    };
  }, [conn, lookup]);
  async function act(action: string, text?: string) {
    lock(true);
    fail("");
    try {
      const data = await send<CaseView>(path(conn), {
        action,
        text,
        ...(view ? { case: view.case, version: view.version } : { period }),
      });
      set(data);
      note("");
      assign("");
      choose("");
      explain("");
    } catch (e) {
      fail(String(e));
      set(undefined);
    } finally {
      lock(false);
    }
  }
  if (!view)
    return (
      <div style={stack}>
        {lookup ? (
          busy ? (
            "Opening case…"
          ) : null
        ) : (
          <div style={line}>
            <Button size="sm" disabled={busy} onClick={() => act("start")}>
              Explain decline
            </Button>
            <span className="aug-fs-sm">
              Two fresh reads against the preceding equal period. A decline starts a manual watch.
            </span>
          </div>
        )}
        {error && <div role="alert">{error}</div>}
      </div>
    );
  const head = view.events[0];
  const { start, end } = view.period;
  const { query, reviewer, revision, meaning } = view.definition;
  let previous = head.current;
  return (
    <section
      style={{
        ...stack,
        overflowWrap: "anywhere",
        maxWidth: 900,
        padding: 14,
        border: "1px solid var(--b1)",
        borderRadius: "var(--r3)",
      }}
      data-testid="retail-case"
      data-case={view.case}
      data-revision={view.version}
      data-incident={view.incident}
      aria-busy={busy}
    >
      <strong className="aug-fs-h2">Why did net sales fall?</strong>
      <div>
        Manual watch · {view.controller} · Incident {view.incident.slice(0, 10)}
      </div>
      <div style={{ ...stack, gridTemplateColumns: "repeat(auto-fit,minmax(min(300px,100%),1fr))" }}>
        <Comparison title={head.baseline.start + " to " + head.baseline.end} row={head.prior} />
        <Comparison title={start + " to " + end} row={head.current} />
      </div>
      <Changes prior={head.prior} current={head.current} />
      <details>
        <summary>Approved definition and evidence</summary>
        <p>
          {query} · Revision {revision} · Reviewed by {reviewer}
        </p>
        <p>
          One row per order. Completed sales by order date less refunds posted in the period on completed
          orders. Cancelled orders excluded. Dates inclusive, UTC. USD cents shown in dollars.
        </p>
        <p>Definition {meaning}</p>
        <p>Incident {view.incident}</p>
        <p>Case {view.case}</p>
        {view.decision && <p>Decision {view.decision}</p>}
      </details>
      {view.events.map((event) => (
        <div key={event.revision}>
          <strong>{event.kind}</strong> · {event.actor} · {formatDateTime(event.received)} {event.offer}
          {event.text && <div>{event.text}</div>}
        </div>
      ))}
      {view.canControl && (
        <>
          <div style={line}>
            <Input
              style={{ flex: "1 1 300px", minWidth: 0 }}
              aria-label="Finding"
              value={finding}
              placeholder="What explains the change?"
              onChange={(e) => note(e.target.value)}
            />
            <Button size="sm" disabled={busy || !finding.trim()} onClick={() => act("finding", finding)}>
              Record finding
            </Button>
          </div>
          {view.offered ? (
            <div>
              <Button size="sm" disabled={busy} onClick={() => act("cancel")}>
                Cancel handoff
              </Button>
            </div>
          ) : (
            <>
              <div>
                Offer control to a member with the same report access. They will see this incident and its
                findings. Private decisions stay with their owner.
              </div>
              <div style={line}>
                <Input
                  style={{ flex: "1 1 300px", minWidth: 0 }}
                  aria-label="Handoff to"
                  placeholder="Member account"
                  value={email}
                  onChange={(e) => assign(e.target.value)}
                />
                <Button size="sm" disabled={busy || !email.trim()} onClick={() => act("offer", email)}>
                  Offer handoff
                </Button>
              </div>
            </>
          )}
        </>
      )}
      {view.canAccept && (
        <div>
          <Button size="sm" disabled={busy} onClick={() => act("accept")}>
            Accept handoff
          </Button>
        </div>
      )}
      {view.canDecide && (
        <div style={line}>
          <strong className="aug-fs-h2" style={{ borderTop: "1px solid var(--b1)", paddingTop: 14 }}>
            Private decision · You will own its review
          </strong>
          <Input
            style={{ flex: "1 1 300px", minWidth: 0 }}
            aria-label="Decision"
            placeholder="Record your decision. No action will run."
            value={decision}
            onChange={(e) => choose(e.target.value)}
          />
          <Button size="sm" disabled={busy || !decision.trim()} onClick={() => act("decide", decision)}>
            Record as decision owner
          </Button>
        </div>
      )}
      {view.history && (
        <>
          <strong className="aug-fs-h2" style={{ borderTop: "1px solid var(--b1)", paddingTop: 14 }}>
            Private decision · {view.pending ? "Reopened for review" : "Recorded"}
          </strong>

          {view.history.map((event) => {
            const before = previous;
            if (event.current) previous = event.current;
            return (
              <div style={{ ...stack, gap: 4 }} key={event.revision}>
                <div>
                  {event.kind} · {event.actor} · {formatDateTime(event.received)}
                </div>
                {event.text && <strong>{event.text}</strong>}
                {event.current && (
                  <>
                    <Comparison
                      title={event.kind === "Correction" ? "Corrected net sales" : "Unchanged net sales"}
                      row={event.current}
                    />
                    <Changes prior={before} current={event.current} />
                  </>
                )}
              </div>
            );
          })}
          <div style={line}>
            <Button size="sm" disabled={busy} onClick={() => act("recheck")}>
              Recheck outcome
            </Button>
            <span>One fresh read of the same dates. No automatic rechecks.</span>
          </div>
          {view.pending && (
            <div style={line}>
              <Input
                style={{ flex: "1 1 300px", minWidth: 0 }}
                aria-label="Review note"
                placeholder="How does this correction affect your decision?"
                value={review}
                onChange={(e) => explain(e.target.value)}
              />
              <Button size="sm" disabled={busy || !review.trim()} onClick={() => act("review", review)}>
                Mark reviewed
              </Button>
            </div>
          )}
        </>
      )}
      <span className="aug-fs-sm">Reopen under Decision log → Retail cases on this connection.</span>
    </section>
  );
}
