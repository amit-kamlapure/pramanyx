"""R5 — the feedback loops close (the 2026-12-08 audit, `docs/FEEDBACK_LOOPS.md`).

What a person tells the platform changes what it does next, and can be taken back:

* a 👎 with a written correction is APPLIED to the next answer to that question — on a statement the platform compiled
  too, which until 2026-12-09 never saw it — and the receipt says "applied" only when the statement changed;
* an answer a person said was wrong is never recalled as an "earlier answer";
* a verdict can be withdrawn by its person: kept, and read by nothing;
* only the queries of answers a person said were right are examples, each with its provenance;
* a shared reading is revoked by superseding it; "forget everything" needs the confirmation the door gave.
"""
from __future__ import annotations

import re
import uuid

import pytest
from fastapi.testclient import TestClient

from pramanyx.feedback import verdicts as V
from pramanyx.feedback.priors import correction_request, matched_corrections
from tests.unit.test_answer_deadline import _said
from tests.unit.test_few_shot_memory import _answer, memory  # noqa: F401 — fixture by name
from tests.unit.test_object_actions import CONN, _Borrowed, db, graph  # noqa: F401 — fixtures by name
from tests.unit.test_object_security_live_receipts import _Coder, _NoModel

ME = "user:local"


def _conn() -> str:
    return f"r5-{uuid.uuid4().hex[:8]}"


# ── a verdict, and taking it back ─────────────────────────────────────────────────────────────────────────────────

def test_a_withdrawn_correction_is_kept_and_read_by_nothing():
    conn = _conn()
    wrong = V.record_verdict(conn, "inv-1", "reject", note="exclude Cancelled items from the denominator",
                             headline="Return rate was 0.09.", sql_source="SELECT 1", by=ME)
    assert [r["id"] for r in V.list_corrections(conn)] == [wrong["id"]]
    assert "inv-1" in V.overruled(conn)[0]

    out = V.withdraw_verdict(wrong["id"], by=ME, why="it was a test")
    assert out["withdrawn_at"] and out["withdrawn_why"] == "it was a test"
    assert V.list_corrections(conn) == [], "a withdrawn correction is given to no prompt"
    assert "inv-1" not in V.overruled(conn)[0], "…and is no tombstone over its answer"
    assert V.verdict_stats(conn)["total"] == 0
    kept = V.verdicts_of(ME)
    assert any(r["id"] == wrong["id"] and r["withdrawn_at"] for r in kept), "the row is kept, with when"
    assert V.list_verdicts(conn) == [] and len(V.list_verdicts(conn, include_withdrawn=True)) == 1


def test_only_its_own_person_withdraws_a_verdict_and_only_once():
    conn = _conn()
    v = V.record_verdict(conn, "inv-2", "reject", note="wrong window", headline="h", by=ME)
    with pytest.raises(V.VerdictNotTheirs):
        V.withdraw_verdict(v["id"], by="user:someone-else")
    assert V.list_corrections(conn), "refused: it still stands"
    V.withdraw_verdict(v["id"], by=ME)
    with pytest.raises(V.VerdictNotTheirs):
        V.withdraw_verdict(v["id"], by=ME)


def test_withdrawing_a_correction_supersedes_the_reading_it_left_in_the_ledger():
    from pramanyx.semantic.ambiguity_ledger import list_resolutions
    conn = _conn()
    v = V.record_verdict(conn, "inv-3", "reject", note="count completed orders only",
                         headline="Order count by region last month", by=ME)
    live = [r for r in list_resolutions(conn) if r.resolution_source == "verdict"]
    assert [r.resolved_reading for r in live] == ["count completed orders only"]
    V.withdraw_verdict(v["id"], by=ME)
    assert [r for r in list_resolutions(conn) if r.resolution_source == "verdict"] == []
    gone = [r for r in list_resolutions(conn, include_superseded=True) if r.resolution_source == "verdict"]
    assert len(gone) == 1 and gone[0].superseded_at and "withdrawn" in gone[0].superseded_why


def test_a_later_verdicts_reading_is_not_superseded_by_an_earlier_ones_withdrawal():
    from pramanyx.semantic.ambiguity_ledger import list_resolutions
    conn = _conn()
    first = V.record_verdict(conn, "inv-4", "reject", note="first words", headline="Units sold by brand", by=ME)
    V.record_verdict(conn, "inv-4", "reject", note="second words", headline="Units sold by brand", by=ME)
    V.withdraw_verdict(first["id"], by=ME)
    assert [r.resolved_reading for r in list_resolutions(conn) if r.resolution_source == "verdict"] == ["second words"]


# ── a rejected answer is never an "earlier answer" ────────────────────────────────────────────────────────────────

def test_a_rejected_answer_is_not_recalled_as_an_earlier_answer_until_its_verdict_is_withdrawn():
    from pramanyx.db.history import find_prior_answers, save_chat_turn
    conn = _conn()
    turn = save_chat_turn(question="What is our item return rate?", connection_id=conn, headline="It was 0.1285.",
                          sql="SELECT 0.1285", columns=["r"], rows=[[0.1285]], session_id="s-old")
    assert [a["headline"] for a in find_prior_answers("What is our item return rate?", conn)] == ["It was 0.1285."]
    v = V.record_verdict(conn, turn, "reject", note="exclude Cancelled items", headline="It was 0.1285.", by=ME)
    assert find_prior_answers("What is our item return rate?", conn) == [], "the rejected figure is no baseline"
    V.withdraw_verdict(v["id"], by=ME)
    assert len(find_prior_answers("What is our item return rate?", conn)) == 1


def test_verdicts_that_cannot_be_read_recall_no_earlier_answer(monkeypatch):
    """The recall reads the verdicts through the platform's seam (`kernel.registries.verdicts`, registered by the
    agent's bootstrap — the platform does not import `feedback`). A reader that fails recalls nothing: an unchecked
    recall may be the rejected one."""
    from pramanyx.db.history import find_prior_answers, save_chat_turn
    from pramanyx.kernel.registries import verdicts as seam
    conn = _conn()
    save_chat_turn(question="What is our refund rate?", connection_id=conn, headline="It was 0.02.",
                   sql="SELECT 0.02", columns=["r"], rows=[[0.02]], session_id="s-old")
    assert seam.registered() and len(find_prior_answers("What is our refund rate?", conn)) == 1

    def unreadable(connection_id):
        raise OSError("verdicts.db is locked")
    monkeypatch.setattr(seam, "_reader", unreadable)
    assert find_prior_answers("What is our refund rate?", conn) == []


# ── which corrections are about a question ────────────────────────────────────────────────────────────────────────

def test_a_correction_is_matched_on_the_answer_it_judged_not_on_its_note():
    conn = _conn()
    V.record_verdict(conn, "", "reject", note="exclude Cancelled items from the denominator",
                     headline="Item return rate was 0.09.", by=ME)
    V.record_verdict(conn, "", "reject", note="", headline="Item return rate was 0.09.", by=ME)        # a bare 👎
    V.record_verdict(conn, "", "reject", note="return rate item wording", headline="Revenue by region", by=ME)
    got = matched_corrections("What is our item return rate?", conn)
    assert [c["note"] for c in got] == ["exclude Cancelled items from the denominator"]
    assert matched_corrections("How many customers signed up in May?", conn) == []
    said = correction_request(got)
    assert "exclude Cancelled items from the denominator" in said and "local" in said


# ── the receipt counts an applied correction only when the statement changed ─────────────────────────────────────

def test_the_learning_receipt_counts_applied_only_for_a_correction_that_changed_the_statement():
    from pramanyx.agent.learning_receipt import build_learning_receipt
    resolved = [{"subject": "s", "reading": "r", "source": "verdict"}]
    matched = build_learning_receipt(resolved, corrections=[{"id": 1, "note": "r", "state": "not_applied"}])
    assert (matched["corrections_applied"], matched["corrections_matched"]) == (0, 1)
    applied = build_learning_receipt(resolved, corrections=[{"id": 1, "note": "r", "state": "applied"}])
    assert (applied["corrections_applied"], applied["corrections_matched"]) == (1, 0)
    # an engine that says nothing about its corrections claims none applied
    assert build_learning_receipt(resolved)["corrections_applied"] == 0


# ── the quick answer applies it to a statement the platform compiled ─────────────────────────────────────────────

class _Echo(_Coder):
    """A writer that hands the platform's statement back as it was given."""

    def complete_streaming(self, *a, system="", user="", response_model=None, **k):
        from pramanyx.routers.investigations import _ChatAnswer
        if response_model is not _ChatAnswer:
            raise _NoModel("no model is called in tests")
        self.prompts.append(user)
        stated = re.search(r"THE PLATFORM'S STATEMENT[^\n]*\n(.+?)\n\n", user, re.S)
        return _ChatAnswer(sql=stated.group(1).strip(), headline="There are orders.")


@pytest.fixture
def core(db, graph, monkeypatch):  # noqa: F811
    monkeypatch.setattr("pramanyx.db.connection.open_connection_for", lambda conn, *a, **k: _Borrowed(db))
    monkeypatch.setattr("pramanyx.db.connection.open_connection_for_with_schema", lambda *a, **k: _Borrowed(db))
    monkeypatch.setattr("pramanyx.routers.ontology.served_ontology_graph", lambda conn, schema=None: graph)
    written: list = []
    monkeypatch.setattr("pramanyx.routers.investigations._write_answer_receipt",
                        lambda **kw: written.append(kw) or {})

    def run(question, coder, conn):
        from pramanyx.routers.investigations import _answer_core
        monkeypatch.setattr("pramanyx.llm.provider.get_provider", lambda role="coder", *a, **k: coder)
        frames: list = []
        try:
            _answer_core(question, conn, [], skip_clarify=True,
                         emit=lambda kind, payload: frames.append((kind, payload)))
        except _NoModel:
            pass
        return frames, written
    return run


QUESTION = "How many orders are there?"
CORRECTED = "SELECT COUNT(*) AS order_count FROM ecommerce.orders WHERE status <> 'cancelled'"


def _judged_wrong(conn: str, note: str = "exclude cancelled orders") -> dict:
    """An earlier answer to QUESTION on ``conn``, and the 👎 a person gave it with what was wrong — as the app does:
    the turn is on record, and the verdict names it."""
    from pramanyx.db.history import save_chat_turn
    turn = save_chat_turn(question=QUESTION, connection_id=conn, headline="Order count was 6.",
                          sql="SELECT COUNT(*) FROM ecommerce.orders", columns=["n"], rows=[[6]], session_id="s-old")
    return V.record_verdict(conn, turn, "reject", note=note, headline="Order count was 6.",
                            sql_source="SELECT COUNT(*) FROM ecommerce.orders", by=ME)


def _correction_receipts(frames) -> list[str]:
    """What the correction guard's receipt said it did, as the reader's receipt chain shows it."""
    return [p.get("action") for k, p in frames if k == "guard_receipt" and p.get("guard") == "correction"]


def _last_sql(frames) -> str:
    return [p["sql"] for k, p in frames if k == "sql"][-1]


def test_with_no_correction_the_platform_answers_and_no_model_writes(core):
    coder = _Coder(CORRECTED)
    frames, _ = core(QUESTION, coder, f"{CONN}-r5-{uuid.uuid4().hex[:6]}")
    assert coder.prompts == [], "the platform compiled the statement; nothing was handed to a model"
    assert "cancelled" not in _last_sql(frames)
    assert not any("correction" in c.lower() for c in _said(frames))


def test_a_correction_is_applied_to_the_statement_the_platform_compiled_and_said(core):
    conn = f"{CONN}-r5-{uuid.uuid4().hex[:6]}"
    _judged_wrong(conn)
    coder = _Coder(CORRECTED)
    frames, written = core(QUESTION, coder, conn)
    assert len(coder.prompts) == 1, "the compiled statement was handed to the writer, with the correction"
    assert "exclude cancelled orders" in coder.prompts[0] and "THE PLATFORM'S STATEMENT" in coder.prompts[0]
    assert _last_sql(frames) == CORRECTED, "the corrected statement is the one that ran"
    caveats = " ".join(_said(frames))
    assert "A correction was applied" in caveats and "exclude cancelled orders" in caveats and "Memory › Yours" in caveats
    assert _correction_receipts(frames) == ["applied"]
    extra = written[-1]["payload_extra"]["corrections"]
    assert [(c["note"], c["state"]) for c in extra] == [("exclude cancelled orders", "applied")]


def test_a_correction_that_changed_nothing_is_said_not_applied(core):
    conn = f"{CONN}-r5-{uuid.uuid4().hex[:6]}"
    _judged_wrong(conn)
    frames, written = core(QUESTION, _Echo(), conn)
    caveats = " ".join(_said(frames))
    assert "NOT applied" in caveats and "A correction was applied" not in caveats
    assert _correction_receipts(frames) == ["not_applied"]
    assert written[-1]["payload_extra"]["corrections"][0]["state"] == "not_applied"


def test_a_withdrawn_correction_changes_nothing(core):
    conn = f"{CONN}-r5-{uuid.uuid4().hex[:6]}"
    v = _judged_wrong(conn)
    V.withdraw_verdict(v["id"], by=ME)
    coder = _Coder(CORRECTED)
    frames, _ = core(QUESTION, coder, conn)
    assert coder.prompts == [] and "cancelled" not in _last_sql(frames)


def test_an_approved_metrics_own_statement_is_not_put_back_over_a_correction(core, tmp_path, monkeypatch):
    """The audit's own case: a question that names an approved metric and nothing else is run by the PLATFORM from the
    metric's definition, whatever a model wrote — so a correction that changes that definition was cited and never
    obeyed. Corrected, the statement that runs is the corrected one; the metric is shown as not used as approved, and
    the answer says the figure follows a person's correction and not the approved definition."""
    from pramanyx.db.history import save_chat_turn
    from pramanyx.semantic.metrics import MetricDefinition, save_metric
    path = tmp_path / "metrics.json"
    path.write_text("[]")
    monkeypatch.setenv("PRAMANYX_METRICS_PATH", str(path))
    conn = f"{CONN}-r5-{uuid.uuid4().hex[:6]}"
    save_metric(MetricDefinition(name="order_revenue", label="Order revenue", connection=conn, source="orders",
                                 measure="SUM(total_amount)", filters=["status <> 'cancelled'"],
                                 time_column="orders.order_date", sql="SELECT 1", status="approved"))
    question = "What is Order revenue?"
    as_approved, _ = core(question, _Coder(), conn)
    governed_sql = _last_sql(as_approved)
    assert "cancelled" in governed_sql, "the approved definition, compiled by the platform"

    turn = save_chat_turn(question=question, connection_id=conn, headline="Order revenue was 100.", sql=governed_sql,
                          columns=["order_revenue"], rows=[[100]], session_id="s-old")
    V.record_verdict(conn, turn, "reject", note="count cancelled orders too", headline="Order revenue was 100.",
                     sql_source=governed_sql, by=ME)
    corrected = "SELECT SUM(total_amount) AS order_revenue FROM ecommerce.orders"
    frames, written = core(question, _Coder(corrected), conn)
    assert _last_sql(frames) == corrected, "the metric's own statement was put back over the correction"
    governed = [p for k, p in frames if k == "governed_metric"][-1]
    assert governed["adopted"] is False and governed["ran_by"] == "model"
    caveats = " ".join(_said(frames))
    assert "not Order revenue's approved definition as it stands" in caveats and "change the metric" in caveats
    assert written[-1]["payload_extra"]["corrections"][0]["state"] == "applied"


def test_the_receipt_says_what_became_of_a_correction_never_applied_for_a_match():
    from pramanyx.routers.investigations import CORRECTION_STATE_SAID
    assert "APPLIED" in CORRECTION_STATE_SAID["applied"] and "changed the statement" in CORRECTION_STATE_SAID["applied"]
    for state in ("not_applied", "given", "shown"):
        assert "APPLIED" not in CORRECTION_STATE_SAID[state].replace("NOT applied", "")


# ── only accepted answers are examples ───────────────────────────────────────────────────────────────────────────

def test_only_an_answer_a_person_said_was_right_is_an_example_with_its_provenance(memory, monkeypatch):  # noqa: F811
    from pramanyx.tools import prior_analyses as pa
    sql = "SELECT COUNT(*) FROM orders WHERE ship_month = 5"
    turn = _answer(memory, "how many orders shipped in May?", sql)
    assert pa.index_answer(turn) is True
    assert pa.accepted_examples("how many orders shipped in May?", memory) == ("", "", []), "unjudged: remembered, unread"
    # …and stays unread when ANOTHER answer on the connection is accepted: it is the answer's own verdict that counts
    other = _answer(memory, "which suppliers ship late?", "SELECT name FROM suppliers WHERE late")
    assert pa.index_answer(other) is True
    V.record_verdict(memory, other, "accept", note="helpful (chat)", headline="h", by=ME)
    assert sql not in pa.accepted_examples("how many orders shipped in May?", memory)[0]

    v = V.record_verdict(memory, turn, "accept", note="helpful (chat)", headline="h", sql_source=sql, by=ME)
    block, note, used = pa.accepted_examples("how many orders shipped in May?", memory)
    assert sql in block and note == ""
    assert used[0]["inv_id"] == turn and used[0]["verdict_id"] == v["id"] and used[0]["by"] == "local"
    assert "said was right" in used[0]["why"]

    V.withdraw_verdict(v["id"], by=ME)
    assert pa.accepted_examples("how many orders shipped in May?", memory)[0] == "", "a withdrawn 👍 is no example"


def test_a_thumbs_up_remembers_the_query_whatever_its_guards_said(memory):  # noqa: F811
    from pramanyx.tools import prior_analyses as pa
    sql = "SELECT store, SUM(x) FROM a GROUP BY 1"
    turn = _answer(memory, "what is revenue by store?", sql, caveats=["an average of ratios"])
    assert pa.index_answer(turn) is False, "a caveated answer is not remembered on its own"
    V.record_verdict(memory, turn, "accept", note="helpful (chat)", headline="h", sql_source=sql, by=ME)
    assert pa.remember_accepted(turn) is True
    assert sql in pa.accepted_examples("what is revenue by store?", memory)[0]


# ── the doors ────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def http():
    from pramanyx.api import app
    return TestClient(app)


def test_my_feedback_lists_what_i_told_it_and_withdraw_takes_it_back(http):
    conn = _conn()
    posted = http.post("/verify/verdict", json={                    # the body FixItForm sends
        "connection_id": conn, "investigation_id": "", "verdict": "reject",
        "note": "exclude Cancelled items from the denominator", "headline": "Return rate was 0.09.",
        "sql_source": "SELECT 1", "corrected_sql": ""})
    assert posted.status_code == 200, posted.text
    vid = posted.json()["id"]
    mine = http.get("/me/feedback").json()
    row = next(c for c in mine["corrections"] if c["id"] == vid)
    assert row["note"].startswith("exclude Cancelled") and row["withdrawn_at"] == ""

    assert http.post(f"/me/verdicts/{vid}/withdraw", json={"why": ""}).status_code == 200   # the body the page sends
    again = next(c for c in http.get("/me/feedback").json()["corrections"] if c["id"] == vid)
    assert again["withdrawn_at"], "kept in the person's history, marked withdrawn"
    assert http.post(f"/me/verdicts/{vid}/withdraw", json={"why": ""}).status_code == 404
    assert http.post("/me/verdicts/99999999/withdraw", json={"why": ""}).status_code == 404


def test_revoking_a_shared_reading_supersedes_it_and_keeps_the_row(http):
    from pramanyx.semantic.ambiguity_ledger import crystallize_user_choice, list_resolutions
    conn = _conn()
    res = crystallize_user_choice(conn, "total runs by strikers", "career totals", org_id="default")
    assert http.delete(f"/learning/resolutions/{res.id}").status_code == 204
    assert [r.id for r in list_resolutions(conn)] == []
    kept = list_resolutions(conn, include_superseded=True)
    assert [r.id for r in kept] == [res.id] and kept[0].superseded_at and kept[0].superseded_why
    listed = http.get("/learning/resolutions", params={"connection_id": conn, "history": "true"}).json()
    assert [r["id"] for r in listed] == [res.id]
    assert http.get("/learning/resolutions", params={"connection_id": conn}).json() == []


def test_forget_everything_needs_the_confirmation_the_door_gave(http):
    made = http.post("/me/memories", json={"text": f"I prefer figures in EUR {uuid.uuid4().hex[:6]}"})
    assert made.status_code == 201
    bare = http.delete("/me/memories")
    assert bare.status_code == 428 and "confirmation" in bare.json()["detail"]
    assert http.delete("/me/memories", params={"confirm": "9999999999.deadbeef"}).status_code == 428
    assert http.get("/me/memories").json()["memories"], "nothing was erased by a call without it"

    ask = http.post("/me/memories/forget-everything/confirm").json()
    assert ask["will_forget"]["memories"] >= 1
    gone = http.delete("/me/memories", params={"confirm": ask["confirm"]})
    assert gone.status_code == 200 and gone.json()["left"] == 0
    assert http.get("/me/memories").json()["memories"] == []


def test_a_lapsed_confirmation_erases_nothing(http, monkeypatch):
    from pramanyx.db.history import person_now
    from pramanyx.routers import learning
    http.post("/me/memories", json={"text": f"I look after the North region {uuid.uuid4().hex[:6]}"})
    with http:                                                     # the token is made for the person the request is
        pass
    # a correctly signed confirmation whose time has passed
    import time
    who = http.get("/me/feedback").json()["person"] or person_now()
    stale = learning._forget_token(who, "default", int(time.time()) - 5)
    out = http.delete("/me/memories", params={"confirm": stale})
    assert out.status_code == 428 and "lapsed" in out.json()["detail"]
    assert http.get("/me/memories").json()["memories"]
    ask = http.post("/me/memories/forget-everything/confirm").json()
    http.delete("/me/memories", params={"confirm": ask["confirm"]})


def test_withdrawing_my_own_memory_keeps_it_as_history(http):
    made = http.post("/me/memories", json={"text": f"I prefer weekly figures {uuid.uuid4().hex[:6]}"}).json()
    assert http.post(f"/me/memories/{made['id']}/withdraw", json={"why": ""}).status_code == 200
    mine = http.get("/me/feedback").json()
    row = next(m for m in mine["memories"] if m["id"] == made["id"])
    assert row["withdrawn_at"] and row["read_in"] is False
    assert all(m["id"] != made["id"] for m in http.get("/me/memories").json()["memories"])
    assert http.post("/me/memories/not-a-row/withdraw", json={"why": ""}).status_code == 404
    ask = http.post("/me/memories/forget-everything/confirm").json()
    http.delete("/me/memories", params={"confirm": ask["confirm"]})


def test_passing_eval_cases_are_proposed_as_trusted_queries_never_approved(http, monkeypatch):
    from pramanyx.evals import promote_trusted as PT
    saved: list = []
    monkeypatch.setattr(PT, "promotable", lambda suite_id, min_runs=2: [
        {"case": {"id": "c1", "question": "how many stores are open?", "artifact": "SELECT 1", "expected": {}},
         "runs": 2}])
    monkeypatch.setattr("pramanyx.semantic.trusted_queries.list_trusted", lambda *a, **k: [])
    monkeypatch.setattr("pramanyx.semantic.trusted_queries.save_trusted", lambda tq: saved.append(tq))
    monkeypatch.setattr("pramanyx.routers.evals._suite_or_404", lambda sid: {"id": sid, "connection_id": "conn-x"})
    counted = http.post("/evals/suites/s1/promote-trusted", json={"dry_run": True}).json()
    assert counted["promoted"] == 1 and saved == []
    out = http.post("/evals/suites/s1/promote-trusted", json={"dry_run": False}).json()
    assert out["promoted"] == 1 and [t.status for t in saved] == ["proposed"]
