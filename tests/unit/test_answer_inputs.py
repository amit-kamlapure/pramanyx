"""What an answer was given, recorded as it is made (2026-11-25, the Atlas-by-Area plan's A1). Nothing recorded what
an answer was given, so no Definition, document or trusted query could say how many answers drew on it — the figure
the ontology study of 2026-11-25 found on every governed thing elsewhere. The answer path starts a record, each retriever that picks for the
question notes what it put in front of the model, and the receipt carries it and counts the uses."""
from __future__ import annotations

import contextvars
import uuid
from types import SimpleNamespace as NS

from pramanyx.trust import answer_inputs as AI


def test_nothing_is_noted_when_no_answer_is_recording():
    AI._GIVEN.set(None)
    AI.note_given("definition", "c1/Revenue/")
    assert AI.consume() == {}


def test_a_record_keeps_each_thing_once_and_is_emptied_when_consumed():
    AI.start_recording()
    AI.note_given("definition", "c1/Revenue/", "Revenue")
    AI.note_given("definition", "c1/Revenue/", "Revenue")
    AI.note_given("document", "doc-1", "Returns policy")
    AI.note_given("", "x")
    got = AI.consume()
    assert got == {"definition": {"c1/Revenue/": "Revenue"}, "document": {"doc-1": "Returns policy"}}
    assert AI.consume() == {}, "a later answer in this context is never credited with this one's"
    assert AI.lineage_rows(got) == [("given", "definition:c1/Revenue/", "Revenue"), ("given", "document:doc-1", "Returns policy")]
    assert AI.summary(got) == {"definition": ["Revenue"], "document": ["Returns policy"]}


def test_a_retriever_on_a_worker_thread_is_heard_by_the_answer_that_started_the_record():
    """The answer path fans its retrievals out on a pool that copies the context: the copy holds the same record, so
    its notes reach the receipt — where a ContextVar.set in a worker never would."""
    from pramanyx.kernel.concurrency import ContextThreadPoolExecutor
    AI.start_recording()
    with ContextThreadPoolExecutor(max_workers=2) as pool:
        pool.submit(AI.note_given, "trusted_query", "c1/tq1", "Revenue by month").result()
    contextvars.copy_context().run(AI.note_given, "definition", "c1/AOV/", "AOV")
    assert set(AI.consume()) == {"trusted_query", "definition"}


def test_the_definitions_picked_for_a_question_are_noted_as_discover_names_them(monkeypatch):
    from pramanyx.semantic import connection_kb as K
    entries = [NS(id="revenue", title="Revenue", area="orders_sales", body="Net of returns", kind="note", tags=[],
                  standing={"tier": "approved"}, connection_id="c1"),
               NS(id="aov", title="AOV", area="", body="Revenue over orders", kind="note", tags=[],
                  standing={"tier": "declared"}, connection_id="c1")]
    monkeypatch.setattr(K, "_relevant_entries", lambda q, c, k=None: list(entries))
    monkeypatch.setattr(K, "_behind", lambda e, c: (0, 0))
    monkeypatch.setattr(K, "_render_block", lambda es, header=None, home="": "BLOCK")
    monkeypatch.setattr("pramanyx.semantic.areas.rival_meanings", lambda q, c: [])
    AI.start_recording()
    K.retrieve_for_question("what is revenue", "c1")
    assert AI.consume()["definition"] == {"c1/Revenue/orders_sales": "Revenue", "c1/AOV/": "AOV"}
    # one an Area gives this connection from another (A8) is noted under the connection it was written on
    entries.append(NS(id="repeat", title="Repeat buyer", area="orders_sales", body="Two orders or more", kind="note",
                      tags=[], standing={"tier": "approved"}, connection_id="c2"))
    AI.start_recording()
    K.retrieve_for_question("who is a repeat buyer", "c1")
    assert AI.consume()["definition"]["c2/Repeat buyer/orders_sales"] == "Repeat buyer"


def test_the_trusted_queries_put_in_front_of_the_model_are_noted_on_either_answer_path():
    from pramanyx.discover.items import trusted_query_id
    from pramanyx.semantic.trusted_queries import TrustedQuery, build_trusted_block
    tq = TrustedQuery(id="tq1", connection_id="c1", question="Revenue by month", sql="SELECT 1", tables=["orders"],
                      status="approved", source="api", verified_by="user:bo")
    AI.start_recording()
    build_trusted_block([(tq, 0.9)])
    assert AI.consume() == {"trusted_query": {f"c1/{trusted_query_id('c1', tq)}": "Revenue by month"}}


def test_the_documents_whose_passages_reach_the_prompt_are_noted(monkeypatch):
    from pramanyx.knowledge import indexer as X
    monkeypatch.setattr("pramanyx.custom_agents.context.agent_doc_ids", lambda: None)
    monkeypatch.setattr(X, "canvas_doc_ids", lambda canvas_id: [])
    monkeypatch.setattr(X, "_document_marks", lambda: {"old": {"status": "deprecated"}})
    monkeypatch.setattr(X, "search_documents", lambda q, top_k, connection_id=None: [
        {"doc_id": "d1", "title": "Returns policy", "text": "Returns within 30 days", "chunk_index": 0, "filename": "r.pdf"},
        {"doc_id": "old", "title": "Old policy", "text": "Returns within 14 days", "chunk_index": 0, "filename": "o.pdf"}])
    AI.start_recording()
    assert X.build_external_context_section("returns policy", top_k=2, connection_id="c1")
    assert AI.consume() == {"document": {"d1": "Returns policy"}}, "a deprecated document is not handed over, nor noted"


def test_the_receipt_carries_what_the_answer_was_given_and_counts_each_use(monkeypatch):
    from pramanyx.discover.usage import USED, opens
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.routers.investigations import _write_answer_receipt
    conn = "c" + uuid.uuid4().hex[:8]
    AI.start_recording()
    AI.note_given("definition", f"{conn}/Revenue/", "Revenue")
    AI.note_given("trusted_query", f"{conn}/tq1", "Revenue by month")
    AI.note_given("finding", "f1", "Orders peak on Mondays")
    out = _write_answer_receipt(kind="chat_answer", natural_key=f"chat:{conn}:inv1", question="revenue by month",
                                sqls=["SELECT SUM(amount) FROM orders"], headline="Revenue rose", schema="",
                                connection_id=conn)
    rcpt = Ledger.default().receipt_by_id(out["receipt_id"])
    art = rcpt["artifact"]
    rows = {(r["relation"], r["ref"]) for r in rcpt["lineage"]}
    assert {("given", f"definition:{conn}/Revenue/"), ("given", f"trusted_query:{conn}/tq1"), ("given", "finding:f1")} <= rows
    assert art["payload"]["given"]["definition"] == ["Revenue"]
    used = {(u["kind"], u["ref"]) for u in opens(kind=USED)}
    assert {("definition", f"{conn}/Revenue/"), ("trusted_query", f"{conn}/tq1")} <= used
    assert not any(k == "finding" for k, _ in used), "what every answer is given alike is not counted as a use"
    assert AI.consume() == {}


def test_discover_says_the_answers_that_drew_on_a_thing_apart_from_its_opens():
    from pramanyx.discover.usage import OPENED, USED, score, use_of
    from pramanyx.kernel.ledger import Ledger
    ref = "c1/" + uuid.uuid4().hex[:6] + "/"
    Ledger.default().emit(OPENED, {"kind": "definition", "ref": ref, "connection_id": "c1", "by": "user:ana"}, conn_id="c1")
    for _ in range(2):
        Ledger.default().emit(USED, {"kind": "definition", "ref": ref, "connection_id": "c1", "by": "user:bo"}, conn_id="c1")
    item = NS(kind="definition", id=ref, name="Revenue", connection_id="c1")
    use, _said = use_of([item])
    assert (use[ref]["measured"], use[ref]["count"], use[ref]["answers"]) == ("opens", 1, 2)
    assert score(use[ref]) == 3


def test_every_answer_path_starts_its_record_before_it_fans_out():
    """A path that never starts a record notes nothing, silently — its empty receipt looks just like an answer given
    nothing. Each one that writes a user-facing answer starts it ahead of its retrievals: the quick answer before its
    prelude pool, the deep run and its resume before the graph's copied context."""
    import inspect

    from pramanyx.routers import investigations as I
    core = inspect.getsource(I._answer_core)
    assert 0 <= core.index("start_recording()") < core.index("ContextThreadPoolExecutor(")
    # the analyst (the one deep engine since 2026-11-27) starts its record before it builds its context
    from pramanyx.agent import analyst
    src = inspect.getsource(analyst._run_analyst)
    assert 0 <= src.index("start_recording()") < src.index("build_grounding_context(")


def test_every_receipt_of_a_conversation_turn_says_what_the_turn_was_given_and_counts_it_once():
    """theLook, 2026-11-26: "Repeat buyer" was given to the turn's first answer; that answer was held, the model ran
    run_sql, and the receipt shown — the second — said it was given nothing."""
    from pramanyx.discover.usage import USED, opens
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.routers.investigations import _write_answer_receipt
    conn = "c" + uuid.uuid4().hex[:8]

    def receipt(key: str) -> set:
        out = _write_answer_receipt(kind="chat_answer", natural_key=f"chat:{conn}:{key}", question="repeat buyers",
                                    sqls=["SELECT 1"], headline="h", schema="", connection_id=conn)
        return {(r["relation"], r["ref"]) for r in Ledger.default().receipt_by_id(out["receipt_id"])["lineage"]}

    def run() -> tuple[set, set]:
        AI.start_turn()
        AI.note_given("document", f"{conn}/d0", "noted before the first answer began")
        AI.start_recording()                              # the answer core, as answer_question runs it
        AI.note_given("definition", f"{conn}/Repeat buyer/", "Repeat buyer")
        first = receipt("a")
        second = receipt("b")                             # run_sql's, after the first answer was held
        return first, second

    first, second = contextvars.copy_context().run(run)
    want = {("given", f"definition:{conn}/Repeat buyer/"), ("given", f"document:{conn}/d0")}
    assert want <= first and want <= second
    used = [(u["kind"], u["ref"]) for u in opens(kind=USED) if u["ref"].startswith(conn)]
    assert sorted(used) == sorted([("definition", f"{conn}/Repeat buyer/"), ("document", f"{conn}/d0")]), \
        "named on two receipts of one turn, each is one use"


def test_outside_a_conversation_turn_each_receipt_says_only_its_own_answer():
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.routers.investigations import _write_answer_receipt
    conn = "c" + uuid.uuid4().hex[:8]

    def run() -> set:
        AI.start_recording()
        AI.note_given("definition", f"{conn}/Revenue/", "Revenue")
        _write_answer_receipt(kind="chat_answer", natural_key=f"chat:{conn}:a", question="q", sqls=["SELECT 1"],
                              headline="h", schema="", connection_id=conn)
        out = _write_answer_receipt(kind="chat_answer", natural_key=f"chat:{conn}:b", question="q", sqls=["SELECT 1"],
                                    headline="h", schema="", connection_id=conn)
        return {(r["relation"], r["ref"]) for r in Ledger.default().receipt_by_id(out["receipt_id"])["lineage"]}

    assert not any(rel == "given" for rel, _ in contextvars.copy_context().run(run))


def test_the_conversation_starts_its_turn_before_it_converses():
    import inspect

    from pramanyx.routers import investigations as I
    src = inspect.getsource(I._stream_converse)
    assert 0 <= src.index("start_turn()") < src.index("result = converse(")


def test_the_public_receipt_says_what_was_given_the_path_taken_and_the_caveats():
    """The plan-of-record audit (2026-11-27): "given" on 0 of 230 public receipts, caveats empty on all, the route on none —
    what touched an answer could not be read after it."""
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.routers.investigations import _write_answer_receipt
    from pramanyx.trust.receipt import build_public_receipt
    conn = "c" + uuid.uuid4().hex[:8]

    def run() -> dict:
        AI.set_path({"kind": "open", "depth": "deep", "engine": "analyst", "why": "an open question"})
        AI.start_recording()
        AI.note_given("definition", f"{conn}/Revenue/", "Revenue")
        out = _write_answer_receipt(kind="chat_answer", natural_key=f"chat:{conn}:p1", question="what stands out?",
                                    sqls=["SELECT 1"], headline="Returns rose", schema="", connection_id=conn,
                                    payload_extra={"caveats": ["figures after 25 Nov are provisional"]})
        return build_public_receipt(Ledger.default().receipt_by_id(out["receipt_id"]), signed=False)

    pub = contextvars.copy_context().run(run)
    assert pub["given"] == {"definition": ["Revenue"]}
    assert pub["path"] == {"kind": "open", "depth": "deep", "engine": "analyst", "why": "an open question"}
    assert "figures after 25 Nov are provisional" in pub["caveats"]


def test_a_definition_the_question_names_outright_is_given_whatever_a_vector_says(monkeypatch):
    """theLook, 2026-12-01: "How did “Repeat buyer” change over the last 30 days?" cleared no similarity threshold, the
    vector search returned nothing, and the answer was given no definition of the word it was asked about."""
    from types import SimpleNamespace as NS

    from pramanyx.semantic import connection_kb as K
    repeat = NS(id="e1", title="Repeat buyer", connection_id="c1", area="customers")
    other = NS(id="e2", title="Active customer", connection_id="c1", area="customers")
    monkeypatch.setattr(K, "load_entries", lambda c: [repeat, other])
    monkeypatch.setattr(K, "_area_entries_or_none", lambda c, own: [])
    monkeypatch.setattr(K, "_ranked_entries", lambda q, c, entries, k: [])          # the vector cleared nothing
    assert K._relevant_entries("How did “Repeat buyer” change over the last 30 days?", "c1") == [repeat]
    assert K._relevant_entries("How did repeat buyers change?", "c1") == [], "a plural is the ranker's to find"
    monkeypatch.setattr(K, "_ranked_entries", lambda q, c, entries, k: [other, repeat])
    assert K._relevant_entries("Is a Repeat buyer an active customer?", "c1", 3) == [repeat, other], "named first"
