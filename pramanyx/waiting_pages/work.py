"""The work pages' boxes, read into the one list's "To look after" lane (audit R9, 2026-12-09).

Each reader here is one page's former "Needs you" box, read by the SAME rule the page used (the page component and the
lib function it calls are named on each reader), from the same backend functions its routes call — no store of its own.
Every reader is scoped to the connections in view (``allowed``) and opens the page that settles what it lists.

What another lane already reads is not read again here: a staged proposal is in "To decide" (`needs_you.INBOX`), a
paused run too (`paused_run`), a decision whose review came and an inquiry whose check is due (`decision_due`,
`inquiry_due`), an open monitor alert in "Alerts". Agent Ops' Overview box and the Recommendations' due reviews were
those lanes' own rows, so they have no reader at all.

A READ WRITES NOTHING and builds nothing: a graph or an ontology not built yet is no row, never a build. Each reader is
kept cheap because the rail's count reads the lane every minute (`needs_you_pages._KEPT` holds it 60 s).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Optional

from pramanyx.record.needs_you_pages import PageSource, set_key, href, register, row

logger = logging.getLogger(__name__)

#: Up to this many of one kind are a row each; more are one row that says how many.
FEW = 5


def _seen(cid: Any, allowed: set) -> bool:
    """A thing on no connection is the organisation's, in every view; one on a connection only where it is in view."""
    return not cid or str(cid) in allowed


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _plural(n: int, one: str, many: str = "") -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def _few_or_one(items: list, named: Callable[[Any], dict], summary: Callable[[list], dict], few: int = FEW) -> list[dict]:
    """A row each while they are few; one row that says how many once they are many."""
    if not items:
        return []
    return [named(x) for x in items] if len(items) <= few else [summary(items)]


def _opening(r: dict, **params: str) -> dict:
    """The row, opening one thing on its page: the Record reads the thing a link names from ``id``
    (`web/app/page.tsx`'s ``openId``), a name `row` keeps for the row's own id."""
    res = {k: v for k, v in r["resolve"].items() if k not in ("surface", "tab", "href")}
    res.update({k: v for k, v in params.items() if v})
    tab = r["resolve"]["tab"]
    return {**r, "resolve": {"surface": "page", "tab": tab, "href": href(tab, **res), **res}}


def _first_sentence(text: str) -> str:
    """A long question's short label — its first sentence (`AgentRuns.shortQuestion`)."""
    t = " ".join(str(text or "").split())
    for i, ch in enumerate(t):
        if ch in "?!." and i + 1 < len(t) and t[i + 1] == " " and i + 2 < len(t):
            return t[:i + 1]
    return t


def _oldest(values: Iterable[Any]) -> Optional[str]:
    got = sorted(str(v) for v in values if v)
    return got[0] if got else None


# ── Evals ▸ Suites (`web/components/EvalSuitesPanel.tsx` `suite-needs`, `web/lib/evalSummary.ts::suiteState`) ─────────

#: Two runs of one configuration further apart than this disagree (`evalSummary.FLOOR`, the backend's fidelity line).
EVAL_FLOOR = 0.05
#: A run still marked running after a day never finished (`evalSummary.STALE_MS`).
EVAL_STALE_S = 24 * 3600
#: The runs the page reads to find each suite's last result (`RUN_LIMIT`; the store answers at most 200).
EVAL_RUNS_READ = 200


def _pass_rate(run: dict) -> Optional[float]:
    r = (run.get("summary") or {}).get("pass_rate")
    return float(r) if run.get("status") == "succeeded" and isinstance(r, (int, float)) and not isinstance(r, bool) else None


def _cell(run: dict) -> Optional[str]:
    c = (run.get("config") or {}).get("cell")
    return c if isinstance(c, str) and c else None


def _run_state(run: dict, now: datetime) -> str:
    if run.get("status") == "failed":
        return "failed"
    if run.get("status") == "succeeded":
        return "measured" if _pass_rate(run) is not None else "no-result"
    try:
        started = datetime.fromisoformat(str(run.get("started_at") or "").replace("Z", "+00:00"))
        started = started if started.tzinfo else started.replace(tzinfo=timezone.utc)
    except ValueError:
        return "running"
    return "unfinished" if (now - started).total_seconds() > EVAL_STALE_S else "running"


def suite_rows(suites: list[dict], runs: list[dict], allowed: set, now: Optional[datetime] = None) -> list[dict]:
    """A suite that never ran, whose last run fell below the one before it (same configuration), failed, or never
    finished — the page's rule, over the suites on the connections in view."""
    now = now or datetime.now(timezone.utc)
    never: list[dict] = []
    out: list[dict] = []
    for s in suites:
        if not _seen(s.get("connection_id"), allowed):
            continue
        mine = sorted((r for r in runs if r.get("suite_id") == s.get("id")),
                      key=lambda r: str(r.get("started_at") or ""), reverse=True)
        last = mine[0] if mine else None
        name = str(s.get("name") or "A suite")
        common = {"tab": "evals", "connection_id": str(s.get("connection_id") or ""), "layer": "suites"}
        if last is None:
            never.append(s)
            continue
        rate = _pass_rate(last)
        if rate is not None:
            prev = next((r for r in mine[1:] if _cell(r) == _cell(last) and _pass_rate(r) is not None), None)
            before = _pass_rate(prev) if prev else None
            if before is not None and before - rate > EVAL_FLOOR + 1e-9:
                out.append(row("eval_suite", f"fell:{s['id']}:{last.get('id')}",
                               f"{name} fell to {rate:.1%}", since=last.get("started_at"),
                               detail=f"from {before:.1%} the run before, same set-up", **common))
                continue
        state = _run_state(last, now)
        if state == "failed":
            note = str((last.get("summary") or {}).get("note") or "")
            out.append(row("eval_suite", f"failed:{s['id']}:{last.get('id')}", f"{name}: its last run failed",
                           since=last.get("started_at"), detail=note or "no result came back", **common))
        elif state == "unfinished":
            out.append(row("eval_suite", f"unfinished:{s['id']}:{last.get('id')}",
                           f"{name}: its last run never finished", since=last.get("started_at"),
                           detail="still marked running a day after it started", **common))
    out += _few_or_one(
        never,
        lambda s: row("eval_suite", f"never:{s['id']}", f"{s.get('name') or 'A suite'} has never run", tab="evals",
                      connection_id=str(s.get("connection_id") or ""), since=s.get("created_at"),
                      detail="no measurement yet", layer="suites"),
        lambda ss: row("eval_suite", f"never:{set_key(s['id'] for s in ss)}",
                       f"{len(ss)} eval suites have never run", tab="evals", count=len(ss),
                       since=_oldest(s.get("created_at") for s in ss), detail="no measurement yet", layer="suites"))
    return out


def read_eval_suites(scope, allowed: set) -> list[dict]:
    from pramanyx.licensing import Capability
    from pramanyx.licensing.resolver import has_capability
    if not has_capability(Capability.EVAL_SUITE):
        return []          # the page is locked on this plan, and says so itself
    from pramanyx.evals import store
    return suite_rows(store.list_suites(), store.list_runs(None, limit=EVAL_RUNS_READ), allowed)


# ── Evidence (`web/components/EvidencePanel.tsx` `evidence-needs`) ──────────────────────────────────────────────────

#: The claims the Evidence page reads per connection (`EvidencePanel.LIMIT`).
EVIDENCE_READ = 80


def evidence_rows(cid: str, claims: list[dict]) -> list[dict]:
    """Of one connection's latest claims: those nobody has reviewed, and those disputed — each kind one row."""
    unreviewed = [c for c in claims if not c.get("owner_feedback")]
    disputed = [c for c in claims if c.get("owner_feedback") == "disputed"]
    out = []
    if unreviewed:
        out.append(row("evidence_claims", f"unreviewed:{cid}:{set_key(c.get('id') for c in unreviewed)}",
                       f"{_plural(len(unreviewed), 'claim')} no one has reviewed", tab="evidence", connection_id=cid,
                       count=len(unreviewed), since=_oldest(c.get("created_at") for c in unreviewed),
                       detail="each waits to be marked validated, disputed or needs context"
                       + (f" · of the latest {EVIDENCE_READ}" if len(claims) >= EVIDENCE_READ else ""),
                       conn=cid))
    if disputed:
        out.append(row("evidence_claims", f"disputed:{cid}:{set_key(c.get('id') for c in disputed)}",
                       f"{_plural(len(disputed), 'claim')} disputed", tab="evidence", connection_id=cid,
                       count=len(disputed), since=_oldest(c.get("created_at") for c in disputed),
                       detail="Re-examine sends one to a deep analysis", conn=cid))
    return out


def read_evidence(scope, allowed: set) -> list[dict]:
    from pramanyx.db.history import list_investigation_ids
    from pramanyx.record import deep_findings
    out: list[dict] = []
    for cid in sorted(allowed):
        ids = list_investigation_ids(cid, None)
        if not ids:
            continue
        claims = [deep_findings.as_evidence(c) for c in deep_findings.recent(cid, ids, EVIDENCE_READ)]
        out += evidence_rows(cid, claims)
    return out


# ── Record ▸ Claims (`web/components/record/RecordPanel.tsx` `claim-needs`: the coverage's top blocker) ─────────────

def held_definition_rows(allowed: set, held: list[dict]) -> list[dict]:
    """Per connection, the one definition holding the most messages at the gate (`ontology.visibility`'s top
    blocker), as the Claims page said it."""
    from pramanyx.ontology.visibility import definition_holds
    out = []
    for cid in sorted(allowed):
        groups = definition_holds(cid, rows=held)
        top = groups[0] if groups else None
        if not top or not top.get("holds"):
            continue
        n = int(top["holds"])
        out.append(row("definition_held", f"{cid}:{top['definition']}",
                       f"{_plural(n, 'message')} {'waits' if n == 1 else 'wait'} for you to approve “{top['definition']}”",
                       tab="record", connection_id=cid, count=n,
                       detail="held at the gate until the definition is approved", layer="claims", conn=cid))
    return out


def read_held_definitions(scope, allowed: set) -> list[dict]:
    from pramanyx.govern.departure_store import list_departures
    from pramanyx.ontology.visibility import HELD_STATES
    return held_definition_rows(allowed, list_departures(states=list(HELD_STATES), limit=500))


# ── Record ▸ Missions (`web/components/missions/MissionsPanel.tsx` `mission-needs`) ──────────────────────────────────

def mission_rows(missions: list, allowed: set) -> list[dict]:
    """A live mission (not met, not retired) with no owner, and a proposed one that has an owner."""
    out = []
    for m in missions:
        conns = list(m.scope.connections or [])
        if not all(c in allowed for c in conns):
            continue
        if m.state in ("retired", "met"):
            continue
        cid = conns[0] if len(conns) == 1 else ""
        common = {"tab": "record", "connection_id": cid, "layer": "missions"}
        objective = str(getattr(m.objective, "text", "") or "")
        if not m.owner:
            out.append(_opening(row("mission", f"owner:{m.key or m.id}", f"{m.name} has no owner", since=m.opened_at,
                                    detail="A mission without an owner is kept and does not run", **common), id=m.id))
        elif m.state == "proposed":
            out.append(_opening(row("mission", f"proposed:{m.key or m.id}", f"{m.name} is proposed",
                                    since=m.opened_at, **common,
                                    detail=" · ".join(x for x in (objective, "activating it is a separate step") if x)),
                                id=m.id))
    return out


def read_missions(scope, allowed: set) -> list[dict]:
    from pramanyx.record.mission import list_missions
    return mission_rows(list_missions(limit=100), allowed)


# ── Record ▸ Inquiries (`web/components/inquiries/InquiriesPanel.tsx` `inquiry-needs`, its "no run yet" half) ───────

#: The inquiries the page reads (`listInquiries({ limit: 300 })`).
INQUIRIES_READ = 300


def inquiry_rows(inquiries: list, allowed: set) -> list[dict]:
    """An open inquiry with no run yet — repeats of one question folded into a count, as the page folds them. The
    other half of the page's box (a waiting inquiry whose check is due) is "To decide"'s `inquiry_due`."""
    from pramanyx.automations.temporal import ask_of
    groups: dict[tuple, list] = {}
    for q in inquiries:
        if q.state != "open" or q.runs or not _seen(q.connection_id, allowed):
            continue
        text = _first_sentence(ask_of(q.question) or q.question)
        groups.setdefault((text.lower(), q.connection_id), []).append(q)

    def named(g: list) -> dict:
        head = g[0]
        return _opening(row("inquiry_no_run", head.key or head.id,
                            _first_sentence(ask_of(head.question) or head.question), tab="record",
                            connection_id=head.connection_id, since=head.opened_at, count=len(g) if len(g) > 1 else None,
                            detail="open, with no run yet" + (f" · asked {len(g)} times" if len(g) > 1 else ""),
                            layer="inquiries"), id=head.id)

    def summary(gs: list) -> dict:
        qs = [q for g in gs for q in g]
        return row("inquiry_no_run", set_key(q.id for q in qs), f"{len(gs)} open inquiries have no run yet",
                   tab="record", count=len(gs), since=_oldest(q.opened_at for q in qs),
                   detail="a deep analysis answers each", layer="inquiries")

    return _few_or_one(list(groups.values()), named, summary)


def read_inquiries(scope, allowed: set) -> list[dict]:
    from pramanyx.record.inquiry import list_inquiries
    return inquiry_rows(list_inquiries(limit=INQUIRIES_READ), allowed)


# ── Record ▸ Decisions (`web/components/decisions/DecisionsPanel.tsx` `decision-needs`, its "reopened" half) ─────────

def decision_rows(decisions: list, allowed: set, today: Optional[str] = None) -> list[dict]:
    """A decision reopened — a claim it relied on was restated — that a person has not answered, unless its review is
    due (then it is "To decide"'s `decision_due`, as the page listed it once, under due)."""
    today = today or _today()
    out = []
    for d in decisions:
        if not d.reopened_by or not _seen(d.connection_id, allowed):
            continue
        due = bool(d.review_on) and str(d.review_on)[:10] <= today and not d.outcome
        if due:
            continue
        reopened = list((d.extra or {}).get("reopened") or [])
        # A correction has its own owner-only Inbox link. Never cache the
        # decision question in the general maintenance lane for that event.
        if d.outcome and reopened and reopened[-1].get("outcome") == d.outcome:
            continue
        out.append(_opening(row("decision_reopened", d.key or d.id, d.question, tab="record",
                                connection_id=d.connection_id,
                                since=(reopened[-1].get("at") if reopened else None) or d.recorded_at,
                                detail="A claim it relied on was restated; a person has not answered yet",
                                layer="decisions"), id=d.id))
    return out


def read_decisions(scope, allowed: set) -> list[dict]:
    from pramanyx.record.decisions import list_decisions
    return decision_rows(list_decisions(limit=300), allowed)


# ── Runs (`web/components/runs/AgentRuns.tsx` `runs-needs`) ─────────────────────────────────────────────────────────

#: The runs the page reads first (`AgentRuns.READ`).
RUNS_READ = 50
RUN_STATUS_WORDS = {"failed": "failed", "timed_out": "timed out", "interrupted": "stopped", "cancelled": "stopped"}


def _normal(q: str) -> str:
    return " ".join(str(q or "").strip().lower().split()).rstrip("?.! ")


def run_rows(runs: list[dict]) -> list[dict]:
    """The newest runs folded by question (kind, connection, words); a question whose latest run ended without an
    answer. A paused one is "To decide"'s `paused_run`, so it is not read here."""
    from pramanyx.automations.temporal import ask_of
    from pramanyx.db.history import UNFINISHED_STATUSES
    groups: dict[tuple, list[dict]] = {}
    for r in sorted(runs, key=lambda x: str(x.get("started_at") or ""), reverse=True):
        asked = ask_of(str(r.get("question") or "")) or str(r.get("question") or "")
        kind = "chat" if r.get("kind") == "chat" else "investigation"
        groups.setdefault((kind, r.get("connection_id") or "", _normal(asked)), []).append({**r, "_asked": asked})
    out = []
    for g in groups.values():
        latest = g[0]
        status = str(latest.get("status") or "")
        if status not in UNFINISHED_STATUSES:
            continue
        times = sum(1 for r in g if r.get("status") == status)
        out.append(row("run_unfinished", str(latest.get("id")),
                       _first_sentence(latest["_asked"]) or "A run with no question recorded",
                       tab="recents", connection_id=str(latest.get("connection_id") or ""),
                       since=latest.get("started_at"),
                       detail=RUN_STATUS_WORDS.get(status, status) + (f" · {times} times" if times > 1 else "")))
    return out


def read_runs(scope, allowed: set) -> list[dict]:
    from pramanyx.db.history import list_investigations
    if not allowed:
        return []
    return run_rows(list_investigations(limit=RUNS_READ, connection_ids=set(allowed)))


# ── AI Factory ▸ Overview (`web/components/aiFactory/OverviewTab.tsx` `ai-factory-needs`) ───────────────────────────

#: The withheld reason a finding nobody confirmed is counted under (`learning.knowledge.finding_items`).
UNCONFIRMED = "a finding nobody has confirmed"


def factory_rows(unconfirmed: int, environments: list[dict]) -> list[dict]:
    """Findings that wait for a person before the next training set, and the SQL writer below the pairs it needs."""
    out = []
    if unconfirmed > 0:
        out.append(row("ai_factory", "findings", f"{unconfirmed} findings wait for a person", tab="ai-factory",
                       count=unconfirmed,
                       detail="A confirmed finding joins the next training set; an unconfirmed one never does"))
    sql = next((e for e in environments if e.get("id") == "sql"), None)
    if sql is not None:
        tasks, need = int(sql.get("tasks") or 0), int(sql.get("need") or 1000)
        if tasks < need:
            out.append(row("ai_factory", "sql", "Add training examples for the SQL writer", tab="ai-factory",
                           detail=f"{tasks:,} of {need:,} checked question → SQL pairs"))
    return out


def read_factory(scope, allowed: set) -> list[dict]:
    from pramanyx.learning import knowledge
    from pramanyx.training import recipes
    conns = {cid: name for cid, name in knowledge._connections(knowledge.Withheld()).items() if cid in allowed}
    held = knowledge.Withheld()
    knowledge.finding_items(conns, held)          # the training set's own rule, over the connections in view
    return factory_rows(held.counts.get(UNCONFIRMED, 0), recipes.environments())


# ── Actions (`web/components/DeclaredActionsPanel.tsx` `actions-needs`, its outbox half) ─────────────────────────────

#: A call waits for a person when no retry will deliver it, or when no answer came back (`DeclaredActionsPanel.waits`).
SEND_WAITS = ("dead", "unknown")
SEND_WORDS = {"unknown": "no answer — being checked", "dead": "could not be delivered"}


def send_rows(sends: list, allowed: set) -> list[dict]:
    """The outbox calls that wait for a person, on the connections in view; a staged proposal is "To decide"'s."""
    by_conn: dict[str, list] = {}
    for s in sends:
        if s.status in SEND_WAITS and _seen(s.connection_id, allowed):
            by_conn.setdefault(s.connection_id or "", []).append(s)
    out: list[dict] = []
    for cid, mine in sorted(by_conn.items()):
        def named(s, cid=cid) -> dict:
            name = (s.action or {}).get("display_name") or s.action_id
            return row("action_send", s.id, f"{name}: {SEND_WORDS.get(s.status, s.status)}", tab="declared-actions",
                       connection_id=cid, since=s.updated_at or s.created_at,
                       detail=(s.last_error or "") + (f" · {_plural(s.attempts, 'attempt')}" if s.attempts else ""),
                       conn=cid)

        def summary(ss: list, cid=cid) -> dict:
            return row("action_send", f"{cid}:{set_key(s.id for s in ss)}",
                       f"{len(ss)} calls no retry will deliver", tab="declared-actions", connection_id=cid,
                       count=len(ss), since=_oldest(s.updated_at or s.created_at for s in ss),
                       detail="retry each, or leave it undelivered and say why", conn=cid)
        out += _few_or_one(mine, named, summary)
    return out


def read_sends(scope, allowed: set) -> list[dict]:
    from pramanyx.actions import outbox
    return send_rows(outbox.list_sends("", list(SEND_WAITS), limit=200), allowed)


# ── Monitors (`web/components/MonitorsPanel.tsx` `monitor-needs`, `web/lib/monitorSummary.ts::proofState`) ──────────

def proof_state(p: Optional[dict]) -> str:
    """Where a monitor's proof stands (`monitorSummary.proofState`)."""
    if not p:
        return "unknown"
    d = p.get("last_drill")
    if d and d.get("fired") and d.get("delivered") is True:
        return "proven"
    if p.get("last_real_delivery"):
        return "delivered"
    if d and d.get("fired") and d.get("delivered") is False:
        return "undelivered"
    if d and d.get("fired"):
        return "checked"
    if d:
        return "silent"
    return "never"


def monitor_rows(monitors: list, proofs: dict[str, Optional[dict]], allowed: set) -> list[dict]:
    """Monitors never proven to fire (one row, as the page said it), and each whose drill stayed silent or whose
    test alert was not delivered. An open alert is the "Alerts" lane's."""
    mine = [m for m in monitors if _seen(m.conn_id, allowed)]
    never = [m for m in mine if proof_state(proofs.get(m.id)) == "never"]
    out = []
    if never:
        out.append(row("monitor_unproven", f"never:{set_key(m.id for m in never)}",
                       f"{_plural(len(never), 'monitor has', 'monitors have')} never been proven to fire",
                       tab="monitors", count=len(never), since=_oldest(m.created_at for m in never),
                       detail="Test with sample data without sending alerts"))
    for m in mine:
        state = proof_state(proofs.get(m.id))
        if state not in ("silent", "undelivered"):
            continue
        drill = (proofs.get(m.id) or {}).get("last_drill") or {}
        out.append(row("monitor_unproven", f"{state}:{m.id}:{drill.get('at') or ''}",
                       f"{m.name}: " + ("its rule did not fire in a drill" if state == "silent"
                                        else "its test alert was not delivered"),
                       tab="monitors", connection_id=m.conn_id, since=drill.get("at"), detail=str(drill.get("detail") or "")))
    return out


def read_monitors(scope, allowed: set) -> list[dict]:
    from pramanyx.monitors.drill import proof
    from pramanyx.monitors.store import list_monitors
    from pramanyx.notifications.store import list_logs
    monitors = [m for m in list_monitors() if _seen(m.conn_id, allowed)]
    if not monitors:
        return []
    logs = list_logs(limit=500)                     # read once, not once a monitor
    return monitor_rows(monitors, {m.id: proof(m, logs=logs) for m in monitors}, allowed)


# ── Semantic Layer ▸ Metrics (`web/components/MetricsPanel.tsx` `metrics-needs`, `web/lib/semanticMetrics.ts`) ──────

ALL_DATASETS = "*"


def _same_dataset(a: Any, b: Any) -> bool:
    return str(a or ALL_DATASETS).lower() == str(b or ALL_DATASETS).lower()


def _home(m: dict) -> str:
    return m.get("home_schema") or m.get("schema_name") or ALL_DATASETS


def _stored_for(stored: list[dict], name: str, ds: str) -> Optional[dict]:
    same = next((m for m in stored if m.get("name") == name and _same_dataset(_home(m), ds)), None)
    if same is not None:
        return same
    named = [m for m in stored if m.get("name") == name]
    return named[0] if len(named) == 1 else None


def standing_of(r: dict, s: Optional[dict]) -> str:
    """Where one catalogue row stands (`semanticMetrics.standingOf`)."""
    if r.get("source") != "defined" or r.get("state") != "defined":
        return {"needs_binding": "not_bound", "needs_formula": "needs_sql", "formula_rejected": "sql_rejected",
                "gate_failed": "check_failed"}.get(str(r.get("state") or ""), "suggested")
    status = (s or {}).get("status") or r.get("status") or "draft"
    if status == "proposed":
        return "proposed"
    if status == "deprecated":
        return "retired"
    if status != "approved":
        return "draft"
    sql = str(s.get("sql") if s is not None and s.get("sql") is not None else (r.get("sql") or "")).strip()
    if not sql:
        return "no_sql"
    if s is None:
        return "unchecked"
    if not (s.get("time_kind") and s.get("time_column")):
        return "no_date"
    if s.get("measurable") is False:
        return "date_unread"
    fc = s.get("figure_check") or {}
    return "no_figure" if fc.get("ok") is False and fc.get("reason") == "no_figures" else "measured"


METRIC_NEED_WORDS = {
    "review": ("{name} is waiting for review", "{n} metrics are waiting for review", "approve or reject it"),
    "no_sql": ("{name} has no SQL", "{n} approved metrics have no SQL", "nothing can be measured until it has SQL"),
    "no_date": ("{name} can't be measured for a period", "{n} approved metrics can't be measured for a period",
                "set a date column it reads"),
    "not_bound": ("{name} is not bound", "{n} industry metrics are not bound",
                  "its package names data not bound here"),
    "duplicate": ("{name} is defined twice", "{n} metric names are defined twice", "the newer definition is read"),
}


def metric_needs(rows: list[dict], stored: list[dict]) -> list[tuple[str, list[dict]]]:
    """What needs a person, in the order to take it (`semanticMetrics.needs`)."""
    placed = []
    for r in rows:
        s = _stored_for(stored, r.get("name", ""), r.get("schema", ALL_DATASETS)) if r.get("source") == "defined" else None
        dup = r.get("source") == "defined" and sum(
            1 for m in stored if m.get("name") == r.get("name") and _same_dataset(_home(m), r.get("schema"))) > 1
        placed.append((r, standing_of(r, s), dup))
    kinds = [("review", lambda p: p[1] == "proposed"), ("no_sql", lambda p: p[1] == "no_sql"),
             ("no_date", lambda p: p[1] in ("no_date", "date_unread")), ("not_bound", lambda p: p[1] == "not_bound"),
             ("duplicate", lambda p: p[2])]
    return [(k, [p[0] for p in placed if test(p)]) for k, test in kinds if any(test(p) for p in placed)]


def metric_rows(cid: str, rows: list[dict], stored: list[dict]) -> list[dict]:
    out = []
    for kind, items in metric_needs(rows, stored):
        one, many, detail = METRIC_NEED_WORDS[kind]
        n = len(items)
        title = one.format(name=items[0].get("label") or items[0].get("name")) if n == 1 else many.format(n=n)
        keys = [f"{r.get('source')}:{r.get('schema')}:{r.get('name')}" for r in items]
        out.append(row("metric_needs", f"{cid}:{kind}:{set_key(keys)}", title, tab="semantic", connection_id=cid,
                       count=n if n > 1 else None, detail=detail, conn=cid))
    return out


def read_metrics(scope, allowed: set) -> list[dict]:
    from pramanyx.routers.metrics import declared_schema as _declared_schema, figure_check as _figure_check
    from pramanyx.semantic.metric_catalogue import catalogue_for
    from pramanyx.semantic.metric_time import measurable
    from pramanyx.semantic.metrics import home_schema, list_metrics
    out: list[dict] = []
    for cid in sorted(allowed):
        rows = [r.as_dict() for r in catalogue_for(cid, _declared_schema(cid))]
        if not rows:
            continue
        stored = [{**m.model_dump(), "home_schema": home_schema(m), "measurable": measurable(m)[0],
                   "figure_check": _figure_check(m)} for m in list_metrics(connection_id=cid)]
        out += metric_rows(cid, rows, stored)
    return out


# ── Ontology ▸ an entity type (`web/components/ontology/EntityTypePanel.tsx::needsOf`) ───────────────────────────────

def entity_needs(graph, entity) -> list[str]:
    """What on one entity type waits on a person, in the panel's words: a type a model proposed, a title nobody has
    checked names one object, a key the data did not prove unique, proposals in its other tabs."""
    from pramanyx.ontology.display import display_of
    from pramanyx.semantic.object_types import object_links, parts_of, proposals_of as _proposals
    out = []
    b = entity.backing
    platform = bool(b is not None and b.kind == "platform")
    if entity.origin == "model":
        out.append("proposed, not confirmed")
    shown = display_of(entity)
    if not platform and shown.get("source") != "key" and shown.get("verified") is not True:
        out.append("its title does not name objects" if shown.get("verified") is False else "its title is not checked")
    key = (b.primary_key if b is not None else "") or entity.identity_key
    if not platform and (b.verified if b is not None else None) is not True and key:
        out.append("its key is not unique" if (b is not None and b.verified is False) else "its key is not counted")
    sources = sum(1 for x in entity.bindings or [] if x.source == "model") + len(_proposals(entity))
    links = (sum(1 for h in object_links(graph, entity) if h.rel.origin == "model")
             + sum(1 for _, x in parts_of(graph, entity) if x.source == "model"))
    if sources + links:
        out.append(f"{_plural(sources + links, 'proposal')} on its sources and links")
    return out


def _entity_summary(needs: list[str]) -> str:
    # Existing read receipts use the original descriptions in their keys.
    labels = {
        "its title is not checked": "Check title",
        "its title does not name objects": "Fix title",
        "its key is not unique": "Duplicate key",
        "its key is not counted": "Check key",
        "proposed, not confirmed": "Review suggestion",
    }
    return " · ".join(labels.get(item, item.removesuffix(" on its sources and links")) for item in needs)


def entity_rows(cid: str, graph) -> list[dict]:
    waiting = []
    for e in sorted(graph.entities.values(), key=lambda x: (x.display_name or x.id).lower()):
        try:
            needs = entity_needs(graph, e)
        except Exception:      # a type with no key has no panel to open (`describe_object_type` refuses it)
            logger.debug("needs-you: entity %s could not be read", e.id, exc_info=True)
            continue
        if needs:
            waiting.append((e, needs))
    return _few_or_one(
        waiting,
        lambda w: row("entity_type", f"{cid}:{w[0].id}:{set_key(w[1])}", f"{w[0].display_name or w[0].id}",
                      tab="ontology", connection_id=cid, detail=_entity_summary(w[1]), conn=cid),
        lambda ws: row("entity_type", f"{cid}:{set_key(f'{e.id}:{n}' for e, n in ws)}",
                       f"{len(ws)} entity types wait for a person", tab="ontology", connection_id=cid, count=len(ws),
                       detail=", ".join(e.display_name or e.id for e, _ in ws[:3]) + (" …" if len(ws) > 3 else ""),
                       conn=cid))


def read_entities(scope, allowed: set) -> list[dict]:
    from pramanyx.routers.ontology import served_ontology_graph    # the served read: it never builds
    out: list[dict] = []
    for cid in sorted(allowed):
        graph = served_ontology_graph(cid, None)
        if graph is not None and graph.entities:
            out += entity_rows(cid, graph)
    return out


# ── Ontology ▸ Relationships (`web/components/ConnectionGraphPanel.tsx` `graph-needs` / `graph-review`) ─────────────

#: A review kind in the page's words, one and many (`web/lib/graphView.ts::REVIEW_WORD`).
GRAPH_WORDS = {"unprobed_join": ("unprobed join", "unprobed joins"),
               "contested_finding": ("contested finding", "contested findings"),
               "ungrounded_finding": ("ungrounded finding", "ungrounded findings"),
               "undocumented_hub": ("undocumented hub", "undocumented hubs"),
               "isolated_table": ("isolated table", "isolated tables"),
               "graph_behind": ("graph is behind", "graph is behind")}


def graph_rows(cid: str, items: list, found: int) -> list[dict]:
    """One connection's knowledge-graph review queue as one row: how many things it cannot vouch for, by kind."""
    if not found:
        return []
    by: dict[str, int] = {}
    for i in items:
        by[i.type] = by.get(i.type, 0) + 1
    return [row("graph_review", f"{cid}:{set_key(i.id for i in items)}",
                f"{_plural(found, 'thing')} the knowledge graph cannot vouch for", tab="graph", connection_id=cid,
                count=found, detail=" · ".join(
                    f"{n} {GRAPH_WORDS.get(t, (t.replace('_', ' '),) * 2)[0 if n == 1 else 1]}" for t, n in by.items()),
                conn=cid)]


def read_graph(scope, allowed: set) -> list[dict]:
    from pramanyx.ontology.context_graph_store import committed_graph
    from pramanyx.ontology.graph_questions import review_queue_with_total
    from pramanyx.org.context import current_org_id
    org = current_org_id()
    out: list[dict] = []
    for cid in sorted(allowed):
        cg = committed_graph(org, cid, None)          # never built here: a read never builds
        if cg is None:
            continue
        # Without the content drift (a second read of every source, about 1.5 s): whether the graph is behind is said
        # on the page's own banner, and the page's rail leaves that item out whenever the banner says it.
        # every item, so the kinds add up to the count (the queue ranks them all before it cuts; the cut is free)
        items, found = review_queue_with_total(cg, drift=None, limit=10_000)
        out += graph_rows(cid, items, found)
    return out


# ── Memory (`web/components/MemoryPanel.tsx` `memory-needs`) ────────────────────────────────────────────────────────

def trusted_rows(queries: list, allowed: set) -> list[dict]:
    """A trusted query proposed (to approve) or a draft (to fix) — proposals first."""
    mine = sorted((q for q in queries if q.status in ("proposed", "draft") and _seen(q.connection_id, allowed)),
                  key=lambda q: 0 if q.status == "proposed" else 1)
    return _few_or_one(
        mine,
        lambda q: row("trusted_query", q.id, q.question, tab="memory", connection_id=q.connection_id,
                      since=q.proposed_at or None,
                      detail="Proposed — approving lets it reach prompts" if q.status == "proposed"
                      else ("Verification failed — it stays a draft" if (q.verification or {}).get("passed") is False
                            else "Draft — re-verify to propose it")),
        lambda qs: row("trusted_query", set_key(q.id for q in qs), f"{len(qs)} trusted queries wait for approval",
                       tab="memory", count=len(qs), since=_oldest(q.proposed_at for q in qs),
                       detail=f"{sum(1 for q in qs if q.status == 'proposed')} proposed · "
                              f"{sum(1 for q in qs if q.status == 'draft')} drafts"))


def read_trusted(scope, allowed: set) -> list[dict]:
    from pramanyx.semantic.trusted_queries import list_trusted
    return trusted_rows(list_trusted("", include_unapproved=True), allowed)


register(
    PageSource("eval_suite", "evals", "eval suite", read_eval_suites),
    PageSource("evidence_claims", "evidence", "claims to review", read_evidence),
    PageSource("definition_held", "record", "held for a definition", read_held_definitions),
    PageSource("mission", "record", "mission", read_missions),
    PageSource("inquiry_no_run", "record", "inquiry with no run", read_inquiries),
    PageSource("decision_reopened", "record", "reopened decision", read_decisions),
    PageSource("run_unfinished", "recents", "run that didn't finish", read_runs),
    PageSource("ai_factory", "ai-factory", "AI Factory", read_factory),
    PageSource("action_send", "declared-actions", "undelivered call", read_sends),
    PageSource("monitor_unproven", "monitors", "monitor not proven", read_monitors),
    PageSource("metric_needs", "semantic", "metric", read_metrics),
    PageSource("entity_type", "ontology", "entity type", read_entities),
    PageSource("graph_review", "graph", "knowledge graph", read_graph),
    PageSource("trusted_query", "memory", "trusted query", read_trusted),
)
