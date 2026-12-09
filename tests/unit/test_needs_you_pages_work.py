"""The work pages' boxes, read into the one list (audit R9, 2026-12-09): each reader lists what its page's "Needs you"
box listed, by the same rule, on the connections in view only, and opens the page that settles it. The stores are
monkeypatched with the shapes they return; nothing here opens a live store."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as NS
from urllib.parse import parse_qs

import pytest

from pramanyx.record import needs_you_pages as P
from pramanyx.waiting_pages import work as W

ALLOWED = {"c1", "c2"}
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)


def _iso(days: float) -> str:
    return (NOW - timedelta(days=days)).isoformat()


def _opens(r: dict) -> dict:
    """The page a row's door opens, as `web/app/page.tsx` reads it."""
    return {k: v[0] for k, v in parse_qs(r["resolve"]["href"].lstrip("?")).items()}


def test_every_work_reader_is_registered_once_under_its_own_name():
    names = [s.source for s in P.PAGE_SOURCES]
    mine = {"eval_suite", "evidence_claims", "definition_held", "mission", "inquiry_no_run", "decision_reopened",
            "run_unfinished", "ai_factory", "action_send", "monitor_unproven", "metric_needs", "entity_type",
            "graph_review", "trusted_query"}
    assert mine <= set(names)
    assert len(names) == len(set(names))


# ── Evals ▸ Suites ─────────────────────────────────────────────────────────────────────────────────────────────────

def _run(rid, suite, status, days, rate=None, cell=None, note=""):
    summary = {"pass_rate": rate} if rate is not None else {}
    if note:
        summary["note"] = note
    return {"id": rid, "suite_id": suite, "status": status, "started_at": _iso(days),
            "config": {"cell": cell} if cell else {}, "summary": summary}


def test_eval_suites_never_ran_fell_failed_unfinished_on_the_connections_in_view(monkeypatch):
    import pramanyx.evals.store as store
    import pramanyx.licensing.resolver as lic
    suites = [{"id": "never", "name": "Never", "connection_id": "c1", "created_at": _iso(9)},
              {"id": "fell", "name": "Fell", "connection_id": "c1"},
              {"id": "failed", "name": "Failed", "connection_id": "c2"},
              {"id": "stuck", "name": "Stuck", "connection_id": "c1"},
              {"id": "steady", "name": "Steady", "connection_id": "c1"},
              {"id": "other-cell", "name": "Other cell", "connection_id": "c1"},
              {"id": "elsewhere", "name": "Elsewhere", "connection_id": "c9"}]
    runs = [_run("f2", "fell", "succeeded", 1, 0.70), _run("f1", "fell", "succeeded", 2, 0.90),
            _run("x1", "failed", "failed", 1, note="TRANSPORT failure"),
            _run("s1", "stuck", "running", 3),
            _run("ok2", "steady", "succeeded", 1, 0.89), _run("ok1", "steady", "succeeded", 2, 0.90),
            # a drop against a run of ANOTHER configuration is not a fall
            _run("c2", "other-cell", "succeeded", 1, 0.50, cell="b"), _run("c1", "other-cell", "succeeded", 2, 0.90, cell="a")]
    monkeypatch.setattr(lic, "has_capability", lambda cap, **_: True)
    monkeypatch.setattr(store, "list_suites", lambda limit=100: suites)
    monkeypatch.setattr(store, "list_runs", lambda suite_id=None, limit=50: runs)
    got = {r["id"].split(":")[0] + ":" + r["id"].split(":")[1]: r for r in W.read_eval_suites(NS(), ALLOWED)}
    assert set(got) == {"never:never", "fell:fell", "failed:failed", "unfinished:stuck"}
    assert got["fell:fell"]["title"] == "Fell fell to 70.0%" and "90.0%" in got["fell:fell"]["line"]
    assert got["failed:failed"]["line"] == "TRANSPORT failure"
    assert _opens(got["never:never"]) == {"tab": "evals", "layer": "suites"}
    assert got["never:never"]["since"] == _iso(9)


def test_eval_suites_say_nothing_on_a_plan_without_evals(monkeypatch):
    import pramanyx.licensing.resolver as lic
    monkeypatch.setattr(lic, "has_capability", lambda cap, **_: False)
    assert W.read_eval_suites(NS(), ALLOWED) == []


def test_many_suites_never_run_are_one_row_with_their_count():
    suites = [{"id": f"s{i}", "name": f"S{i}", "connection_id": "c1", "created_at": _iso(i)} for i in range(W.FEW + 2)]
    [one] = W.suite_rows(suites, [], ALLOWED, now=NOW)
    assert (one["count"], one["title"]) == (W.FEW + 2, f"{W.FEW + 2} eval suites have never run")


# ── Evidence ─────────────────────────────────────────────────────────────────────────────────────────────────────

def test_evidence_counts_unreviewed_and_disputed_claims_per_connection_in_view(monkeypatch):
    import pramanyx.db.history as history
    from pramanyx.record import deep_findings
    asked = []
    claims = {"c1": [{"id": "a", "owner_feedback": None, "created_at": _iso(3)},
                     {"id": "b", "owner_feedback": "", "created_at": _iso(1)},
                     {"id": "c", "owner_feedback": "disputed", "created_at": _iso(2)},
                     {"id": "d", "owner_feedback": "validated", "created_at": _iso(2)}],
              "c2": [{"id": "e", "owner_feedback": "validated", "created_at": _iso(1)}]}

    def ids(cid, canvas=None, limit=500):
        asked.append(cid)
        return [f"inv-{cid}"]
    monkeypatch.setattr(history, "list_investigation_ids", ids)
    monkeypatch.setattr(deep_findings, "recent", lambda cid, inv_ids, limit=50: claims.get(cid, [])[:limit])
    monkeypatch.setattr(deep_findings, "as_evidence", lambda c: c)
    rows = W.read_evidence(NS(), ALLOWED)
    assert sorted(asked) == ["c1", "c2"]                       # c9 is never read
    by = {r["id"].split(":")[0]: r for r in rows}
    assert by["unreviewed"]["count"] == 2 and by["unreviewed"]["title"] == "2 claims no one has reviewed"
    assert by["unreviewed"]["since"] == _iso(3)
    assert by["disputed"]["count"] == 1 and by["disputed"]["title"] == "1 claim disputed"
    assert _opens(by["unreviewed"]) == {"tab": "evidence", "conn": "c1"}
    assert {r["connection_id"] for r in rows} == {"c1"}        # c2 is all reviewed


# ── Record ▸ Claims: the definition holding the most messages ─────────────────────────────────────────────────────

def test_the_top_held_definition_is_said_per_connection_in_view(monkeypatch):
    import pramanyx.govern.departure_store as deps

    def held(conn, name, verdict=""):
        return {"conn_id": conn, "verdict": verdict, "automation_id": "a1", "ts": _iso(1),
                "checks": json.dumps({"definition_missing": name})}
    rows = [held("c1", "revenue"), held("c1", "revenue"), held("c1", "churn"), held("c1", "revenue", verdict="ok"),
            held("c9", "margin"), held("c9", "margin"), held("c9", "margin")]
    monkeypatch.setattr(deps, "list_departures", lambda *a, **k: rows)
    [one] = W.read_held_definitions(NS(), ALLOWED)
    assert (one["connection_id"], one["count"]) == ("c1", 2)
    assert one["title"] == "2 messages wait for you to approve “revenue”"
    assert _opens(one) == {"tab": "record", "layer": "claims", "conn": "c1"}


# ── Record ▸ Missions ────────────────────────────────────────────────────────────────────────────────────────────

def test_missions_without_an_owner_and_proposed_ones_with_an_owner(monkeypatch):
    from pramanyx.record import mission as M

    def m(mid, *, owner="", state="active", conns=("c1",)):
        return M.Mission(id=mid, key=f"mission:{mid}", name=f"Mission {mid}", owner=owner, state=state,
                         objective=M.Objective(metric="repeat_purchase_rate", text="Repeat purchase reaches 18%"),
                         scope=M.Scope(connections=list(conns)), opened_at=_iso(4))
    missions = [m("orphan"), m("proposed", owner="user:a", state="proposed"), m("running", owner="user:a"),
                m("retired", state="retired"), m("elsewhere", conns=("c1", "c9")), m("org", conns=())]
    monkeypatch.setattr(M, "list_missions", lambda **k: missions)
    rows = {r["id"]: r for r in W.read_missions(NS(), ALLOWED)}
    assert set(rows) == {"owner:mission:orphan", "proposed:mission:proposed", "owner:mission:org"}
    assert rows["proposed:mission:proposed"]["title"] == "Mission proposed is proposed"
    assert _opens(rows["owner:mission:orphan"]) == {"tab": "record", "layer": "missions", "id": "orphan"}


# ── Record ▸ Inquiries: open, with no run yet ───────────────────────────────────────────────────────────────────

def test_open_inquiries_with_no_run_fold_their_repeats(monkeypatch):
    from pramanyx.record import inquiry as I

    def q(qid, question, *, state="open", runs=(), conn="c1"):
        return I.Inquiry(id=qid, key=f"inq:{qid}", question=question, state=state, connection_id=conn,
                         runs=[I.RunNote(run=r, verdict="answered") for r in runs], opened_at=_iso(2))
    rows_in = [q("a", "Why did revenue fall?"), q("b", "Why did revenue fall?"), q("c", "What changed? More words."),
               q("ran", "Why X?", runs=("r1",)), q("wait", "Why Y?", state="waiting"), q("far", "Why Z?", conn="c9")]
    monkeypatch.setattr(I, "list_inquiries", lambda **k: rows_in)
    rows = {r["title"]: r for r in W.read_inquiries(NS(), ALLOWED)}
    assert set(rows) == {"Why did revenue fall?", "What changed?"}
    assert rows["Why did revenue fall?"]["count"] == 2
    assert _opens(rows["Why did revenue fall?"]) == {"tab": "record", "layer": "inquiries", "id": "a"}


# ── Record ▸ Decisions: reopened, not answered ──────────────────────────────────────────────────────────────────

def test_reopened_decisions_not_yet_due(monkeypatch):
    from pramanyx.record import decisions as D

    def d(did, *, reopened="", review_on="2027-01-01", outcome="", conn="c1"):
        return D.Decision(id=did, key=f"dec:{did}", question=f"Decision {did}", reopened_by=reopened,
                          review_on=review_on, outcome=outcome, connection_id=conn,
                          source=D.Source(kind="declared", ref=did),
                          extra={"reopened": [{"at": _iso(1), "claim": "k"}]} if reopened else {})
    rows_in = [d("open", reopened="claim:2"), d("due", reopened="claim:3", review_on="2026-12-01"),
               d("settled"), d("far", reopened="claim:4", conn="c9")]
    monkeypatch.setattr(D, "list_decisions", lambda **k: rows_in)
    [one] = W.read_decisions(NS(), ALLOWED)
    assert (one["id"], one["since"]) == ("dec:open", _iso(1))
    assert _opens(one) == {"tab": "record", "layer": "decisions", "id": "open"}


# ── Runs ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_question_whose_latest_run_did_not_finish(monkeypatch):
    import pramanyx.db.history as history
    asked = {}

    def runs(limit=50, *, connection_ids=None, **_):
        asked["conns"], asked["limit"] = connection_ids, limit
        return [{"id": "r3", "question": "Why did revenue fall?", "connection_id": "c1", "kind": "investigation",
                 "status": "failed", "started_at": _iso(1)},
                {"id": "r2", "question": "why did revenue fall", "connection_id": "c1", "kind": "investigation",
                 "status": "failed", "started_at": _iso(2)},
                {"id": "r4", "question": "Fixed now?", "connection_id": "c1", "kind": "chat", "status": "complete",
                 "started_at": _iso(1)},
                {"id": "r5", "question": "Fixed now?", "connection_id": "c1", "kind": "chat", "status": "failed",
                 "started_at": _iso(3)},
                {"id": "r6", "question": "Waiting?", "connection_id": "c2", "kind": "investigation",
                 "status": "paused", "started_at": _iso(1)}]
    monkeypatch.setattr(history, "list_investigations", runs)
    [one] = W.read_runs(NS(), ALLOWED)
    assert asked == {"conns": ALLOWED, "limit": W.RUNS_READ}   # the store reads only the connections in view
    assert (one["id"], one["title"], one["line"]) == ("r3", "Why did revenue fall?", "failed · 2 times")
    assert _opens(one) == {"tab": "recents"}


# ── AI Factory ──────────────────────────────────────────────────────────────────────────────────────────────────

def test_ai_factory_counts_unconfirmed_findings_in_view_and_the_sql_writer_below_its_need(monkeypatch):
    import pramanyx.db.registry as registry
    import pramanyx.explorer.store as explorer
    import pramanyx.learning.exporters as exporters
    import pramanyx.record.claims as claims
    import pramanyx.training.recipes as recipes

    def claim(conn, tier, state="current"):
        return NS(extra={"writer": "explorer", "finding_id": "f"}, state=state, tier=tier, statement=NS(text="x"),
                  as_of="2026-12-01", id=f"{conn}-{tier}-{state}")
    found = {"c1": [claim("c1", "inferred"), claim("c1", "inferred"), claim("c1", "inferred", state="withdrawn")],
             "c9": [claim("c9", "inferred")] * 5}
    monkeypatch.setattr(registry, "list_connections",
                        lambda org_id=None: [{"id": "c1", "name": "One"}, {"id": "c9", "name": "Nine"},
                                             {"id": "pramanyx_ops", "name": "Ops"}])
    monkeypatch.setattr(exporters, "in_org", lambda cid: True)
    monkeypatch.setattr(explorer, "get_findings", lambda cid, include_invalid=False: [])
    monkeypatch.setattr(claims, "list_claims", lambda **k: found.get(k.get("conn_id"), []))
    monkeypatch.setattr(recipes, "environments", lambda: [{"id": "sql", "tasks": 8, "need": 1000},
                                                          {"id": "corrections", "tasks": 0, "need": 150}])
    rows = {r["id"]: r for r in W.read_factory(NS(), ALLOWED)}
    assert rows["findings"]["count"] == 2                       # c9's five are not in view; a withdrawn one is not waiting
    assert rows["sql"]["line"] == "8 of 1,000 checked question → SQL pairs"
    assert _opens(rows["findings"]) == {"tab": "ai-factory"}


# ── Actions: the outbox calls that wait for a person ─────────────────────────────────────────────────────────────

def test_undelivered_calls_on_the_connections_in_view(monkeypatch):
    from pramanyx.actions import outbox

    def send(sid, status, conn="c1"):
        return outbox.Send(id=sid, connection_id=conn, action_id="notify", action={"display_name": "Notify owner"},
                           status=status, attempts=3, last_error="503 from the webhook", updated_at=_iso(1))
    asked = {}

    def sends(connection_id="", statuses=None, **k):
        asked["statuses"] = statuses
        # every status, whatever was asked: the reader keeps only the calls that wait, by its own rule
        return [send("d1", "dead"), send("u1", "unknown"), send("q1", "queued"), send("far", "dead", "c9")]
    monkeypatch.setattr(outbox, "list_sends", sends)
    rows = {r["id"]: r for r in W.read_sends(NS(), ALLOWED)}
    assert set(asked["statuses"]) == {"dead", "unknown"}
    assert set(rows) == {"d1", "u1"}
    assert rows["d1"]["title"] == "Notify owner: could not be delivered"
    assert _opens(rows["d1"]) == {"tab": "declared-actions", "conn": "c1"}


# ── Monitors: never proven, a silent drill, an undelivered test alert ────────────────────────────────────────────

def test_monitors_never_proven_and_broken_drills_reading_the_delivery_log_once(monkeypatch):
    from pramanyx.monitors import drill as Dr
    from pramanyx.monitors import store as Ms
    from pramanyx.monitors.models import Monitor
    from pramanyx.notifications import store as Ns
    mons = [Monitor(id="m-never", conn_id="c1", name="Never"), Monitor(id="m-never2", conn_id="c2", name="Never 2"),
            Monitor(id="m-silent", conn_id="c1", name="Silent"), Monitor(id="m-undel", conn_id="c1", name="Undelivered"),
            Monitor(id="m-real", conn_id="c1", name="Real"), Monitor(id="m-far", conn_id="c9", name="Far")]
    drills = {"m-silent": Dr.Drill("m-silent", _iso(1), False, None, "the rule did not fire"),
              "m-undel": Dr.Drill("m-undel", _iso(1), True, False, "the webhook refused")}
    reads = []
    monkeypatch.setattr(Ms, "list_monitors", lambda **k: mons)
    monkeypatch.setattr(Dr, "last_drill", lambda mid: drills.get(mid))
    monkeypatch.setattr(Ns, "list_logs", lambda limit=100, **k: reads.append(limit) or [
        {"investigation_id": "monitor:m-real", "status": "ok", "fired_at": _iso(2)}])
    rows = {r["id"].split(":")[0]: r for r in W.read_monitors(NS(), ALLOWED)}
    assert reads == [500]                                        # once, not once a monitor
    assert rows["never"]["count"] == 2 and rows["never"]["title"] == "2 monitors have never been proven to fire"
    assert rows["silent"]["title"] == "Silent: its rule did not fire in a drill"
    assert rows["undelivered"]["title"] == "Undelivered: its test alert was not delivered"
    assert set(rows) == {"never", "silent", "undelivered"}       # m-real delivered; m-far not in view
    assert _opens(rows["never"]) == {"tab": "monitors"}


def test_proof_state_matches_the_page():
    assert W.proof_state(None) == "unknown"
    assert W.proof_state({"last_drill": None, "last_real_delivery": None}) == "never"
    assert W.proof_state({"last_drill": {"fired": True, "delivered": True}}) == "proven"
    assert W.proof_state({"last_drill": {"fired": True, "delivered": None}}) == "checked"
    assert W.proof_state({"last_drill": {"fired": False}, "last_real_delivery": {"fired_at": "x"}}) == "delivered"


# ── Semantic Layer ▸ Metrics ─────────────────────────────────────────────────────────────────────────────────────

def test_metric_needs_by_kind_per_connection_in_view(monkeypatch):
    import pramanyx.routers.metrics as R
    import pramanyx.semantic.metric_catalogue as cat
    import pramanyx.semantic.metric_time as mt
    import pramanyx.semantic.metrics as sm

    def entry(name, *, source="defined", state="defined", status="approved", sql="SELECT 1", **kw):
        d = {"name": name, "label": name.title(), "source": source, "state": state, "status": status, "sql": sql,
             "schema": "*", "pack_id": "", "missing_roles": [], **kw}
        return NS(as_dict=lambda: d)

    def stored(name, *, status="approved", sql="SELECT 1", tk="flow", tc="orders.created_at"):
        d = {"name": name, "status": status, "sql": sql, "time_kind": tk, "time_column": tc, "schema_name": None}
        return NS(model_dump=lambda: d, **d)
    catalogue = {"c1": [entry("revenue"), entry("margin", status="proposed"), entry("aov", sql=""),
                        entry("visits"), entry("churn", source="industry", state="needs_binding", pack_id="saas"),
                        entry("dupe")],
                 "c2": [entry("ok")], "c9": [entry("hidden", status="proposed")]}
    registry = {"c1": [stored("revenue"), stored("margin", status="proposed"), stored("aov", sql=""),
                       stored("visits", tk=None, tc=None), stored("dupe"), stored("dupe")],
                "c2": [stored("ok")]}
    read = []
    monkeypatch.setattr(cat, "catalogue_for", lambda cid, schema=None: read.append(cid) or catalogue.get(cid, []))
    monkeypatch.setattr(R, "declared_schema", lambda cid: None)
    monkeypatch.setattr(R, "figure_check", lambda m: None)
    monkeypatch.setattr(sm, "list_metrics", lambda connection_id=None, **k: registry.get(connection_id, []))
    monkeypatch.setattr(sm, "home_schema", lambda m: "*")
    monkeypatch.setattr(mt, "measurable", lambda m: (True, ""))
    rows = W.read_metrics(NS(), ALLOWED)
    assert "c9" not in read
    kinds = {r["id"].split(":")[1]: r for r in rows}
    assert set(kinds) == {"review", "no_sql", "no_date", "not_bound", "duplicate"}
    assert kinds["review"]["title"] == "Margin is waiting for review"
    assert kinds["no_date"]["title"] == "Visits can't be measured for a period"
    assert {r["connection_id"] for r in rows} == {"c1"}
    assert _opens(kinds["review"]) == {"tab": "semantic", "conn": "c1"}


def test_metric_standing_matches_the_page_rule():
    approved = {"status": "approved", "sql": "SELECT 1", "time_kind": "flow", "time_column": "d"}
    row = {"source": "defined", "state": "defined", "status": "approved", "sql": "SELECT 1"}
    assert W.standing_of(row, approved) == "measured"
    assert W.standing_of(row, {**approved, "measurable": False}) == "date_unread"
    assert W.standing_of(row, {**approved, "figure_check": {"ok": False, "reason": "no_figures"}}) == "no_figure"
    assert W.standing_of(row, None) == "unchecked"
    assert W.standing_of({"source": "explorer", "state": "needs_formula"}, None) == "needs_sql"


# ── Ontology ▸ an entity type ────────────────────────────────────────────────────────────────────────────────────

GRAPH = Path(__file__).resolve().parents[2] / "evals" / "ablation_samples_ecommerce_ontology_measured.json"


def _panel_needs(d: dict) -> list[str]:
    """`EntityTypePanel.needsOf`, over `describe_object_type`'s dict — the rule as the page applies it."""
    out = []
    if d["origin"] == "model":
        out.append("type")
    shown = d["display_property"]
    if not d["platform"] and shown["source"] != "key" and shown["verified"] is not True:
        out.append("title")
    if not d["platform"] and d["key"]["verified"] is not True and d["key"]["property"]:
        out.append("key")
    waiting = (sum(1 for b in d["bindings"] if b.get("source") == "model") + len(d["proposed_bindings"] or [])
               + sum(1 for x in d["links"] if x["origin"] == "model") + sum(1 for p in d["parts"] if p["origin"] == "model"))
    if waiting:
        out.append("proposals")
    return out


def test_entity_needs_agree_with_the_panel_on_every_type_of_a_real_graph():
    from pramanyx.ontology.models import OntologyGraph
    from pramanyx.semantic.object_types import describe_object_type
    graph = OntologyGraph.model_validate(json.loads(GRAPH.read_text()))
    graph.entities["Customer"].origin = "model"                       # one proposed by a model, as the explorer does
    seen = 0
    for e in graph.entities.values():
        panel = _panel_needs(describe_object_type(graph, e))
        mine = W.entity_needs(graph, e)
        assert len(mine) == len(panel), (e.id, mine, panel)
        seen += bool(panel)
    assert seen > 0                                                    # the graph has something to say, not a vacuous pass
    assert W.entity_needs(graph, graph.entities["Customer"])[0] == "proposed, not confirmed"


def test_entity_types_are_read_only_on_connections_in_view_and_never_built(monkeypatch):
    import pramanyx.routers.ontology as O
    from pramanyx.ontology.models import OntologyGraph
    graph = OntologyGraph.model_validate(json.loads(GRAPH.read_text()))
    asked = []
    monkeypatch.setattr(O, "served_ontology_graph", lambda cid, schema=None: asked.append(cid) or (graph if cid == "c1" else None))
    rows = W.read_entities(NS(), ALLOWED)
    assert sorted(asked) == ["c1", "c2"]
    assert rows and {r["connection_id"] for r in rows} == {"c1"}
    assert all(_opens(r) == {"tab": "ontology", "conn": "c1"} for r in rows)


# ── Ontology ▸ Relationships: the knowledge graph's review queue ─────────────────────────────────────────────────

def test_graph_review_reads_the_committed_graph_without_drift(monkeypatch):
    import pramanyx.ontology.context_graph_store as cgs
    import pramanyx.ontology.graph_questions as gq
    from pramanyx.ontology.graph_questions import ReviewItem
    asked, drifts = [], []
    monkeypatch.setattr(cgs, "committed_graph", lambda org, cid, schema=None: asked.append(cid) or (NS(cid=cid) if cid == "c1" else None))

    def queue(cg, *, drift=None, limit=50):
        assert limit >= 1000                                      # every item, so the kinds add up to the count
        drifts.append(drift)
        items = [ReviewItem(id=f"i{n}", type=t, question="?", why="", subject_id="s", subject_label="s", check="ask")
                 for n, t in enumerate(["unprobed_join", "unprobed_join", "isolated_table"])]
        return items, 3
    monkeypatch.setattr(gq, "review_queue_with_total", queue)
    [one] = W.read_graph(NS(), ALLOWED)
    assert sorted(asked) == ["c1", "c2"] and drifts == [None]
    assert (one["count"], one["line"]) == (3, "2 unprobed joins · 1 isolated table")
    assert _opens(one) == {"tab": "graph", "conn": "c1"}


# ── Memory: trusted queries proposed or drafted ──────────────────────────────────────────────────────────────────

def test_trusted_queries_waiting_proposals_first(monkeypatch):
    from pramanyx.semantic import trusted_queries as T

    def tq(qid, status, conn="c1", passed=None):
        return T.TrustedQuery(id=qid, connection_id=conn, question=f"Question {qid}", sql="SELECT 1", status=status,
                              proposed_at=_iso(1), verification={"passed": passed} if passed is not None else {})
    monkeypatch.setattr(T, "list_trusted", lambda cid="", **k: [tq("d", "draft", passed=False), tq("p", "proposed"),
                                                                  tq("a", "approved"), tq("far", "proposed", "c9")])
    rows = W.read_trusted(NS(), ALLOWED)
    assert [r["id"] for r in rows] == ["p", "d"]
    assert rows[1]["line"] == "Verification failed — it stays a draft"
    assert _opens(rows[0]) == {"tab": "memory"}


@pytest.mark.parametrize("n", [W.FEW, W.FEW + 1])
def test_few_are_named_and_many_are_one_row(n):
    got = W._few_or_one(list(range(n)), lambda x: {"one": x}, lambda xs: {"many": len(xs)})
    assert got == ([{"one": x} for x in range(n)] if n <= W.FEW else [{"many": n}])
