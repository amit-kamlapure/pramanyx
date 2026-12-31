"""The tools a converse turn may choose — and the inversion they enforce.

The point of these tests is not that the tools return data. It is that the model
cannot reach the warehouse EXCEPT through the guarded chokepoint, that the guard
receipts arrive with the rows rather than being reconstructed afterwards, and that a
tool asked about something that does not exist answers rather than raises.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from pramanyx.agent import converse_tools as ct


class _Result:
    def __init__(self, **kw):
        self.sql = kw.get("sql", "")
        self.columns = kw.get("columns", ["n"])
        self.rows = kw.get("rows", [[412]])
        self.row_count = kw.get("row_count", 1)
        self.error = kw.get("error")
        self.caveats = kw.get("caveats", [])


@pytest.fixture
def fake_conn(monkeypatch):
    # The real schema-render format: `TABLE: name` then two-space-indented columns.
    schema = "TABLE: analytics.orders\n  order_id  BIGINT\n  total  DOUBLE\n"
    conn = SimpleNamespace(get_schema=lambda: schema)
    monkeypatch.setattr(ct, "_connection", lambda cid, **kw: conn)
    return conn


def test_run_sql_goes_through_the_guarded_chokepoint(monkeypatch, fake_conn):
    """The inversion. The model picks the tool; the guards are not optional and not
    the model's to skip — so the tool must call `execute_guarded`, never a raw cursor."""
    seen = {}

    def _guarded(conn, sql, *, query_id, **kw):
        seen["sql"] = sql
        seen["query_id"] = query_id
        return _Result()

    monkeypatch.setattr("pramanyx.sql.executor.execute_guarded", _guarded)

    out = ct.run_sql("c1", {"sql": "SELECT count(*) FROM orders"})

    assert seen["sql"] == "SELECT count(*) FROM orders"
    assert out["row_count"] == 1


def test_guard_receipts_ride_back_with_the_rows(monkeypatch, fake_conn):
    """#279 shipped the collector with no consumer; this is it. A number handed over
    without the guard record is the thing this product exists not to do."""
    from pramanyx.kernel.registries import execution_hooks

    def _guarded(conn, sql, *, query_id, **kw):
        execution_hooks.emit_guard_receipt(
            "defan", "rewrote", "collapsed a fan-out join")
        return _Result()

    monkeypatch.setattr("pramanyx.sql.executor.execute_guarded", _guarded)

    out = ct.run_sql("c1", {"sql": "SELECT 1"})

    assert out["guard_receipts"], "the guards did something and the model was not told"
    assert out["guard_receipts"][0]["guard"] == "defan"


def test_caveats_reach_the_model(monkeypatch, fake_conn):
    """A query that ran without error can still be silently wrong — that knowledge has
    to arrive with the number, not be dropped at the boundary."""
    monkeypatch.setattr("pramanyx.sql.executor.execute_guarded",
                        lambda *a, **k: _Result(caveats=["value-disjoint join"]))

    assert ct.run_sql("c1", {"sql": "SELECT 1"})["caveats"] == ["value-disjoint join"]


def test_large_results_are_truncated_and_say_so(monkeypatch, fake_conn):
    """The model reasons about a shape. A 10k-row answer spends the context the rest of
    the conversation needs — but silently truncating would make it miscount."""
    monkeypatch.setattr("pramanyx.sql.executor.execute_guarded",
                        lambda *a, **k: _Result(rows=[[i] for i in range(500)],
                                                row_count=500))

    out = ct.run_sql("c1", {"sql": "SELECT 1"})

    assert len(out["rows"]) == ct._MAX_PREVIEW_ROWS
    assert out["truncated"] is True
    assert out["row_count"] == 500, "the true count must survive the preview"


def test_empty_sql_is_an_answer_not_a_crash(fake_conn):
    assert "error" in ct.run_sql("c1", {"sql": "   "})


# ── a primitive run_sql answer streams like a core answer, receipt included ───
# Found by the Superstore accuracy suite (2026-08-14): the model chose run_sql, answered
# "3.96 days" CORRECTLY, and the turn shipped no sql/rows frame and has_receipt=false —
# the observation was empty, the case scored wrong, and the user had no receipt.

def test_run_sql_with_emit_streams_the_core_frame_shapes(monkeypatch, fake_conn):
    monkeypatch.setattr("pramanyx.sql.executor.execute_guarded",
                        lambda *a, **k: _Result(columns=["avg_days"], rows=[[3.96]], row_count=1))
    monkeypatch.setattr("pramanyx.routers.investigations.write_answer_receipt",
                        lambda **kw: {"receipt_id": "rcpt-1", "learning": None, "activations": None})
    frames: list[tuple[str, dict]] = []
    ct.run_sql("c1", {"sql": "SELECT AVG(ship_date - order_date) FROM orders"},
               emit=lambda t, p: frames.append((t, p)), user_question="avg days?")
    kinds = [t for t, _ in frames]
    assert kinds[:3] == ["sql", "columns", "rows"], kinds
    assert ("receipt_id", {"receipt_id": "rcpt-1"}) in frames
    done = dict(frames)["done"]
    assert done["has_receipt"] is True and done["inv_id"]
    assert dict(frames)["rows"]["rows"] == [[3.96]]


def test_run_sql_receipt_carries_the_users_question_and_the_sql(monkeypatch, fake_conn):
    monkeypatch.setattr("pramanyx.sql.executor.execute_guarded", lambda *a, **k: _Result())
    seen: dict = {}

    def _write(**kw):
        seen.update(kw)
        return {"receipt_id": "r", "learning": None, "activations": None}

    monkeypatch.setattr("pramanyx.routers.investigations.write_answer_receipt", _write)
    ct.run_sql("c1", {"sql": "SELECT 1"}, emit=lambda t, p: None, user_question="how many?")
    assert seen["kind"] == "chat_answer"
    assert seen["question"] == "how many?"
    assert seen["sqls"] == ["SELECT 1"]
    assert seen["payload_extra"]["body"] == "converse.run_sql"


def test_run_sql_without_emit_streams_nothing(monkeypatch, fake_conn):
    # A bare sync caller (tests, scripts) is not a streamed turn — no frames, no receipt.
    monkeypatch.setattr("pramanyx.sql.executor.execute_guarded", lambda *a, **k: _Result())
    called = []
    monkeypatch.setattr("pramanyx.routers.investigations.write_answer_receipt",
                        lambda **kw: called.append(1) or {})
    ct.run_sql("c1", {"sql": "SELECT 1"})
    assert not called


def test_run_sql_failure_streams_no_result_frames(monkeypatch, fake_conn):
    monkeypatch.setattr("pramanyx.sql.executor.execute_guarded",
                        lambda *a, **k: _Result(rows=[], row_count=0, error="Binder Error: x"))
    frames: list = []
    out = ct.run_sql("c1", {"sql": "SELECT x"}, emit=lambda t, p: frames.append(t))
    assert frames == [], "a failed query must not render as an answer"
    assert out["repair"]["retryable"] is True


def test_run_sql_receipt_failure_does_not_fail_the_query(monkeypatch, fake_conn):
    monkeypatch.setattr("pramanyx.sql.executor.execute_guarded", lambda *a, **k: _Result())

    def _boom(**kw):
        raise RuntimeError("ledger down")

    monkeypatch.setattr("pramanyx.routers.investigations.write_answer_receipt", _boom)
    frames: list = []
    out = ct.run_sql("c1", {"sql": "SELECT 1"}, emit=lambda t, p: frames.append(t))
    assert out["row_count"] == 1
    assert frames[:3] == ["sql", "columns", "rows"], "the frames streamed before the receipt failed"
    assert "done" not in frames, "no has_receipt=True claim when the receipt was not written"


# ── error routing: the failure names the next tool, and says whether to retry ─
# The compiled answer path already routed by error class; the converse loop got the
# raw driver string. Same classifier, one more consumer (2026-08-14).

def test_a_failed_query_carries_a_repair_instruction(monkeypatch, fake_conn):
    monkeypatch.setattr(
        "pramanyx.sql.executor.execute_guarded",
        lambda *a, **k: _Result(rows=[], row_count=0,
                                error='Binder Error: Referenced column "totl" not found'))
    out = ct.run_sql("c1", {"sql": "SELECT SUM(totl) FROM orders"})
    repair = out["repair"]
    assert repair["retryable"] is True
    assert repair["kind"] == "binder"
    assert repair["next_tool"] == "describe_table", "a name error routes to the schema, not a blind retry"
    assert "describe_table" in repair["instruction"]


def test_a_successful_query_carries_no_repair(monkeypatch, fake_conn):
    monkeypatch.setattr("pramanyx.sql.executor.execute_guarded", lambda *a, **k: _Result())
    assert "repair" not in ct.run_sql("c1", {"sql": "SELECT 1"})


def test_a_guard_block_is_not_retryable(monkeypatch, fake_conn):
    # The statement is DISALLOWED, not mistyped — rewriting cannot help, and a model
    # that keeps retrying a blocked statement burns budget on a wall.
    monkeypatch.setattr(
        "pramanyx.sql.executor.execute_guarded",
        lambda *a, **k: _Result(rows=[], row_count=0,
                                error="[BLOCKED] disallowed function(s): READ_CSV"))
    repair = ct.run_sql("c1", {"sql": "SELECT * FROM read_csv('/etc/passwd')"})["repair"]
    assert repair["retryable"] is False
    assert repair["kind"] == "blocked"


def test_a_warehouse_fault_is_not_retryable(fake_conn):
    for err in ("could not connect to server", "permission denied for table orders",
                "canceling statement due to statement timeout"):
        repair = ct.route_error(err, "SELECT 1", "postgres")
        assert repair["retryable"] is False, err
        assert repair["kind"] == "warehouse", err


def test_every_class_names_a_next_tool_and_the_tool_exists(fake_conn):
    tool_names = {t.name for t in ct.converse_tools("c1")}
    for err in ("Parser Error: syntax error at or near 'FORM'",
                'Binder Error: Referenced column "x" not found',
                "Conversion Error: Could not convert string 'abc' to INT32",
                "Out of Range Error: division by zero"):
        repair = ct.route_error(err, "SELECT 1", "duckdb")
        assert repair["retryable"] is True, err
        assert repair["next_tool"] in tool_names, (
            f"{err!r} routes to {repair['next_tool']!r}, which is not a tool the model has")


def test_repair_instructions_do_not_hedge():
    # A lesson made a gate: soft phrasing ("if helpful", "when useful",
    # "consider") was read by models as permission to skip. An instruction the
    # model may ignore is not an instruction.
    for kind, (_tool, step) in ct._NEXT_TOOL.items():
        low = step.lower()
        for hedge in ("if helpful", "when useful", "consider ", "you may", "optionally",
                      "if needed", "might want"):
            assert hedge not in low, f"{kind}: {step!r} hedges with {hedge!r}"


def test_answer_question_runs_the_real_core_with_a_noop_emit(monkeypatch):
    """The tool is a second CALLER of the answer path, never a second answer path: it
    hands `answer_core` a no-op emit and reads the terminal state — guard receipts
    included, because a headline without the guard record is the thing this product
    exists not to hand people. Rows deliberately stay behind (the headline is the
    answer; rows spend the window)."""
    from pramanyx.routers import investigations as inv

    got: dict = {}

    def fake_core(question, connection_id, history, *, emit, **kw):
        got.update(question=question, connection_id=connection_id, history=history)
        emit("headline", {"headline": "streamed"})   # must vanish, not crash or collect
        return inv._AnswerCoreResult(
            outcome="answered", headline="Total is **412**", sql="SELECT 412",
            columns=["n"], rows=[[412]], row_count=1,
            guard_receipts=[{"guard": "headline_grounding", "action": "rewrote_headline"}],
            caveats=["approximate"],
        )

    monkeypatch.setattr(inv, "answer_core", fake_core)

    out = ct.answer_question("c1", {"question": "how many?"})

    assert got == {"question": "how many?", "connection_id": "c1", "history": []}
    assert out["outcome"] == "answered"
    assert out["headline"] == "Total is **412**"
    assert out["sql"] == "SELECT 412"
    assert out["columns"] == ["n"] and out["row_count"] == 1
    assert out["guard_receipts"][0]["guard"] == "headline_grounding"
    assert out["caveats"] == ["approximate"]
    assert "rows" not in out
    assert "error" not in out, "a clean turn must not carry an empty error key"


def test_answer_question_reports_a_failed_turn_as_a_value(monkeypatch):
    """A deliberate terminal failure (`query_failed`) is a RESULT the model can narrate
    and recover from — outcome plus the error, never a raise."""
    from pramanyx.routers import investigations as inv

    monkeypatch.setattr(inv, "answer_core", lambda *a, **k: inv._AnswerCoreResult(
        outcome="query_failed", error="Binder Error: no such column"))

    out = ct.answer_question("c1", {"question": "q"})

    assert out["outcome"] == "query_failed"
    assert "Binder Error" in out["error"]
    # The pipeline already spent its automatic repair; re-asking is the one route
    # that cannot help, so the instruction sends the model to the primitives.
    repair = out["repair"]
    assert repair["retryable"] is True
    assert "do not call it again" in repair["instruction"]
    assert "run_sql" in repair["instruction"]


def test_answer_question_without_a_question_is_an_answer_not_a_crash():
    assert "error" in ct.answer_question("c1", {})


def test_converse_can_choose_answer_question_through_the_loop(monkeypatch, fake_conn):
    """The loop-level proof of the wiring: the model names the tool, the loop finds it
    in the registered set, the arguments parse, and the terminal state survives the
    JSON hop back into the conversation."""
    from pramanyx.llm.faux import FauxToolCall, set_responses
    from pramanyx.llm.provider import LLMProvider
    from pramanyx.routers import investigations as inv

    monkeypatch.delenv("PRAMANYX_MAX_OUTPUT_TOKENS", raising=False)
    monkeypatch.setattr(inv, "answer_core", lambda *a, **k: inv._AnswerCoreResult(
        outcome="answered", headline="Total is **412**", sql="SELECT 412",
        columns=["n"], rows=[[412]], row_count=1))
    set_responses([
        FauxToolCall(payload={"question": "how many orders?"}, name="answer_question"),
        "there are 412",
    ])

    result = ct.converse("c1", "how many orders?",
                         provider=LLMProvider(backend="faux", role="coder"))

    assert result.answer == "there are 412"
    assert [s.tool for s in result.steps] == ["answer_question"]
    assert result.steps[0].ok is True


def test_describe_table_finds_a_table_by_bare_name(fake_conn):
    """Models write `orders`, schemas store `analytics.orders`."""
    out = ct.describe_table("c1", {"table": "orders"})

    assert out["table"] == "analytics.orders"
    assert "order_id" in out["columns"]


def test_a_missing_table_answers_with_the_real_ones(fake_conn):
    """P2 again: the near-misses are what let the model recover instead of inventing
    a column list for a table that does not exist."""
    out = ct.describe_table("c1", {"table": "ordrs"})

    assert out["error"] == "no such table"
    assert "analytics.orders" in out["available"]


def test_the_connection_is_bound_not_model_supplied(fake_conn):
    """A tool that cannot express the wrong connection cannot be talked into it — so
    `connection_id` must not appear in any tool's parameter schema."""
    for spec in ct.converse_tools("c1"):
        props = spec.parameters.get("properties", {})
        assert "connection" not in props and "connection_id" not in props, spec.name


def test_every_tool_carries_a_description_that_can_route(fake_conn):
    """Descriptions ARE the routing policy (P3) — there is no intent classifier, so an
    empty or terse one is a tool the model cannot choose correctly."""
    for spec in ct.converse_tools("c1"):
        assert len(spec.description) > 60, f"{spec.name} cannot be routed on"


def test_the_system_prompt_states_rather_than_scripts(fake_conn):
    """It must name the warehouse and the guard contract without re-stating the routing
    policy, which would become a second, drifting copy of the tool descriptions."""
    prompt = ct.converse_system_prompt("superstore")

    assert "superstore" in prompt
    assert "caveat" in prompt.lower()
    assert "run_sql" not in prompt, "routing belongs in the tool descriptions, once"


def test_the_system_prompt_names_the_engine_its_rules_and_the_clock(monkeypatch):
    """Every `run_sql` statement is the model's own SQL, and this prompt told it neither the
    engine nor the date: on theLook (BigQuery) every `date_trunc('month', x)` and every `::`
    cast it wrote failed. It carries the quick path's writer rules and the clock now — and the
    clock even when the connection cannot be opened."""
    from pramanyx.db.dialects import writer_rules
    from pramanyx.kernel.clock import person_clock, today_for
    today_utc = lambda: f"{today_for(person_clock()):%A %Y-%m-%d}"   # noqa: E731 — the one definition's today

    bq = SimpleNamespace(dialect="bigquery", writes_native_sql=True)
    monkeypatch.setattr(ct, "_connection", lambda cid, **kw: bq)
    prompt = ct.converse_system_prompt("thelook")
    assert "SQL DIALECT: BigQuery" in prompt
    assert writer_rules(bq) in prompt
    assert f"TODAY: {today_utc()}" in prompt

    def _unopenable(cid, **kw):
        raise KeyError(cid)

    monkeypatch.setattr(ct, "_connection", _unopenable)
    prompt = ct.converse_system_prompt("gone")
    assert "SQL DIALECT" not in prompt and f"TODAY: {today_utc()}" in prompt


def test_the_identity_is_the_platform_not_one_warehouse(fake_conn):
    """CI-3. The old identity — 'you answer questions about warehouse X' — was the
    single-warehouse voice the roadmap diagnosed; the new one is the platform-wide
    analyst, with the warehouse as one of the things it knows."""
    prompt = ct.converse_system_prompt("superstore")

    assert "You are answering questions about the data warehouse" not in prompt
    assert "platform" in prompt
    assert "findings" in prompt and "briefings" in prompt


def test_latitude_is_granted_in_both_directions(fake_conn):
    """General knowledge is allowed AND data claims are bound to tools — the two
    halves of CI-3's latitude, stated in the same prompt so neither reads as the
    whole rule."""
    prompt = ct.converse_system_prompt("c1")

    assert "General knowledge and reasoning are yours" in prompt
    assert "tool result" in prompt, "the data-claims boundary must be stated"


def test_the_stated_gap_line_survives_the_rewrite(fake_conn):
    """The roadmap's parenthetical: keep that line — it's right."""
    assert ("A stated gap is worth more than a plausible number"
            in ct.converse_system_prompt("c1"))


def test_clarifying_in_prose_is_granted(fake_conn):
    """A conversation that may only clarify through the chip widget is not a
    conversation — the prompt grants the prose path without scripting it."""
    assert "clarifying question" in ct.converse_system_prompt("c1")


def test_converse_answers_end_to_end_through_the_loop(monkeypatch, fake_conn):
    """The body in one call: prompt + tools + loop, with the steps preserved so a route
    receipt can be built from them."""
    from pramanyx.llm.faux import FauxToolCall, set_responses
    from pramanyx.llm.provider import LLMProvider

    monkeypatch.delenv("PRAMANYX_MAX_OUTPUT_TOKENS", raising=False)
    monkeypatch.setattr("pramanyx.sql.executor.execute_guarded",
                        lambda *a, **k: _Result())
    set_responses([
        FauxToolCall(payload={"sql": "SELECT count(*) FROM analytics.orders"}, name="run_sql"),
        "there were 412 orders",
    ])

    result = ct.converse("c1", "how many orders?",
                         provider=LLMProvider(backend="faux", role="coder"))

    assert result.answer == "there were 412 orders"
    assert [s.tool for s in result.steps] == ["run_sql"]
    assert result.steps[0].ok is True


def test_a_join_that_over_counts_is_flagged_and_the_compiled_query_is_not(monkeypatch, tmp_path):
    """Measured before ON-2's receipt was written: the battery's fan-out detector rides
    `preflight_harden`, which needs a schema this door never passed, so a SUM of
    orders.total_amount across order_items came back 2.4x with no receipt and no caveat.
    The door now says so — and the object query compiled for the same question stays
    quiet, because a pre-aggregated link cannot fan out."""
    import json
    from pathlib import Path

    import duckdb

    from pramanyx.db.connection import open_connection
    from pramanyx.demo.setup import _seed_ecommerce
    from pramanyx.ontology.models import OntologyGraph
    from pramanyx.semantic.object_query import compile_object_query

    path = tmp_path / "samples.duckdb"
    con = duckdb.connect(str(path))
    _seed_ecommerce(con)
    con.close()
    conn = open_connection("duckdb", str(path), schema_name="ecommerce", connection_id="fanout-t")
    monkeypatch.setattr(ct, "_connection", lambda cid, **kw: conn)

    naive = ("SELECT o.payment_method, SUM(o.total_amount) AS revenue FROM orders o "
             "JOIN order_items i ON i.order_id = o.order_id GROUP BY 1")
    out = ct.run_sql("fanout-t", {"sql": naive})
    assert not out["error"]
    assert any(c.startswith("possible over-count") for c in out["caveats"]), out["caveats"]
    assert [r["guard"] for r in out["guard_receipts"]].count("fanout_detected") == 1

    graph = OntologyGraph.model_validate(json.loads(
        (Path(__file__).resolve().parents[2] / "evals" / "ablation_samples_ecommerce_ontology_measured.json").read_text()))
    compiled = compile_object_query({"object_type": "order", "by": ["payment_method"], "measures": [
        {"agg": "sum", "path": "total_amount"}, {"agg": "count", "path": "order_item"}]}, graph, fiscal_start_month=1)
    quiet = ct.run_sql("fanout-t", {"sql": compiled.sql})
    assert not quiet["error"]
    assert not any(r["guard"] == "fanout_detected" for r in quiet["guard_receipts"]), quiet["guard_receipts"]
    assert not any("over-count" in c for c in quiet["caveats"])


def test_run_sql_tells_the_model_when_its_rows_are_finer_than_the_turn_asked(monkeypatch, fake_conn):
    """The result gate at this door: the model's own step is not rewritten, but rows broken down further than the
    turn's question asked are said in `caveats` — where a query that ran and still misleads is said — and on the
    receipt. A step that answers as asked, or a call that names no question, carries neither."""
    per_order = _Result(columns=["order_id", "status", "total"], row_count=4,
                        rows=[[1, "shipped", 5.0], [2, "shipped", 7.0], [3, "returned", 2.0], [4, "returned", 9.0]])
    monkeypatch.setattr("pramanyx.sql.executor.execute_guarded", lambda conn, sql, **kw: per_order)
    sql = "SELECT order_id, status, SUM(total) FROM orders GROUP BY 1, 2"

    out = ct.run_sql("c1", {"sql": sql}, user_question="What is total GMV by order status?")
    said = [c for c in out["caveats"] if "asks for a total by order status" in c]
    assert len(said) == 1 and "also broken down by order_id" in said[0]
    assert any(r["guard"] == "result_shape" and r["action"] == "flagged" for r in out["guard_receipts"])
    assert out["rows"] == per_order.rows                       # the rows are the model's to read, unchanged

    assert not any(r.get("guard") == "result_shape" for r in ct.run_sql("c1", {"sql": sql})["guard_receipts"])
    by_status = _Result(columns=["status", "total"], row_count=2, rows=[["shipped", 12.0], ["returned", 11.0]])
    monkeypatch.setattr("pramanyx.sql.executor.execute_guarded", lambda conn, sql, **kw: by_status)
    right = ct.run_sql("c1", {"sql": "SELECT status, SUM(total) FROM orders GROUP BY 1"},
                       user_question="What is total GMV by order status?")
    assert not any(r.get("guard") == "result_shape" for r in right["guard_receipts"])


def test_the_conversation_is_told_its_tools_are_not_the_readers_words():
    # Seen live 2026-11-19: an answer quoted "get_table_health returns ..." to the person reading it.
    from pramanyx.agent.converse_tools import TOOLS_UNNAMED, converse_system_prompt

    prompt = converse_system_prompt("c1")
    assert TOOLS_UNNAMED in prompt
    assert "Never name one" in TOOLS_UNNAMED
    # 2026-11-20: a chart's answer offered "lineWidth: 6" — a setting is named as the screen names it
    assert "never by its field" in TOOLS_UNNAMED


def test_the_conversation_reads_what_the_person_asked_to_be_remembered(monkeypatch):
    # One record for both places (2026-11-20): the coworker's "remember for me" holds in the Ask panel's conversation too
    from types import SimpleNamespace

    import pramanyx.semantic.ambiguity_ledger as ledger
    from pramanyx.agent.converse_tools import converse_system_prompt

    # The full row the ledger returns: since R10b (7ce89a44) the memory is read through `memory.person`'s backend,
    # which keeps the row's id and dates — a stub carrying only the reading failed there and dropped the block.
    kept = SimpleNamespace(id="m1", resolved_reading="Figures in EUR, please", created_at="2026-11-20T00:00:00Z",
                           superseded_at=None, superseded_why=None)
    monkeypatch.setattr(ledger, "memories_of", lambda person, **k: [kept])
    prompt = converse_system_prompt("c1")
    assert "WHAT THE PERSON ASKING ASKED YOU TO REMEMBER" in prompt and "- Figures in EUR, please" in prompt
    monkeypatch.setattr(ledger, "memories_of", lambda person, **k: [])
    assert "ASKED YOU TO REMEMBER" not in converse_system_prompt("c1")


def test_a_follow_up_is_answered_with_the_conversations_last_turns(monkeypatch):
    """LuxExperience, 2026-11-27: "What share of fiscal year 2025 GMV came from the largest of those regions?" after a
    count of VIP customers by region dropped the VIP filter and re-ranked the regions, at every door — the pipeline was
    handed the conversation's rewording and no history. A follow-up gets the last turns; a fresh question none."""
    from pramanyx.routers import investigations as inv
    seen: list = []

    def fake_core(question, connection_id, history, *, emit, **kw):
        seen.append(list(history))
        return inv._AnswerCoreResult(outcome="answered", headline="h", sql="SELECT 1", columns=["n"], rows=[[1]],
                                     row_count=1, guard_receipts=[], caveats=[])

    monkeypatch.setattr(inv, "answer_core", fake_core)
    turns = [{"question": "How many VIP customers are there in each customer region?",
              "sql": "SELECT region, COUNT(*) FROM customers WHERE tier IN ('VIP') GROUP BY region"}]
    ct.answer_question("c1", {"question": "share of FY2025 GMV from the largest region"}, history=turns,
                       user_question="What share of fiscal year 2025 GMV came from the largest of those regions?")
    ct.answer_question("c1", {"question": "What is GMV?"}, history=turns, user_question="What is GMV?")
    assert seen == [turns, []]


def test_a_direct_lookup_is_answered_by_the_pipeline_before_the_conversation_looks_around():
    """LuxExperience, 2026-11-29: "How many orders were cancelled in fiscal year 2025?" spent two model calls on
    list_areas and get_table_health before the conversation called answer_question; it is looked up by code first."""
    sent: list = []
    answered = lambda emit: (emit("headline", {"headline": "801"}), {"outcome": "answered", "headline": "801"})[1]
    got = ct._looked_up("How many orders were cancelled in FY2025?", "describe", run=answered,
                        emit=lambda k, p: sent.append(k))
    assert got["headline"] == "801" and sent == ["headline"] and "Looked up for you" in ct._lookup_preface(got)

    sent.clear()
    abstained = lambda emit: (emit("headline", {"headline": "not present"}), {"outcome": "abstained"})[1]
    assert ct._looked_up("How many flights?", "describe", run=abstained, emit=lambda k, p: sent.append(k)) is None
    assert sent == [], "an abstention streams nothing: the conversation goes on as before"

    never = lambda emit: (_ for _ in ()).throw(AssertionError("no lookup for a definition"))
    assert ct._looked_up("What is GMV?", "describe", run=never) is None
    assert ct._looked_up("Why did GMV fall?", "diagnose", run=never) is None


def test_a_single_direct_lookup_the_pipeline_answered_is_the_turns_answer(monkeypatch):
    from pramanyx.routers import investigations as inv
    monkeypatch.setattr(inv, "answer_core", lambda *a, **k: inv._AnswerCoreResult(
        outcome="answered", headline="801 orders were cancelled.", sql="SELECT 801", columns=["n"], rows=[[801]],
        row_count=1, guard_receipts=[], caveats=[]))
    monkeypatch.setattr("pramanyx.llm.provider.get_provider", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("no model call for a looked-up answer")))
    steps: list = []
    out = ct.converse("c1", "How many orders were cancelled in fiscal year 2025?", shape="describe",
                      on_step=steps.append, provider=object())
    assert out.answer == "801 orders were cancelled." and [s.tool for s in steps] == ["answer_question"]


@pytest.mark.parametrize("issue", ["", "restricted", "caveat", "unreceipted", "partial", "warning"])
def test_guarded_comparison_can_finish_without_requerying(monkeypatch, issue):
    from pramanyx.agent import tool_loop
    from pramanyx.routers import investigations as inv

    def lookup(question, *args, emit, **kwargs):
        cols = ["subset_users", "total_users", "subset_cost_gbp", "total_cost_gbp",
                "subset_cost_per_user_gbp", "total_cost_per_user_gbp"]
        rows = [[8, 20, 48, 200, 6, 10]]
        emit("sql", {"sql": "SELECT ..."})
        emit("columns", {"columns": cols, "doors": ["row-policy"] if issue == "restricted" else []})
        emit("rows", {"rows": rows})
        if issue != "unreceipted":
            emit("receipt_id", {"receipt_id": "r1"})
        if issue == "warning":
            emit("inspect_warning", {"issues": ["scope"]})
        emit("narrative", {"narrative": "No comparison." if issue == "partial" else
                           "Cost averaged £6 per user versus £10 overall."})
        return inv._AnswerCoreResult(outcome="answered", headline="8 users generated £48 in costs.",
                                     sql="SELECT ...", columns=cols, rows=rows, row_count=1,
                                     guard_receipts=[], caveats=["check scope"] if issue == "caveat" else [])

    monkeypatch.setattr(inv, "answer_core", lookup)
    monkeypatch.setattr(ct, "converse_system_prompt", lambda *a, **k: "")
    monkeypatch.setattr(tool_loop, "run_tool_loop", lambda *a, **k: "continue")
    frames = []
    out = ct.converse("c1", "Compare cost per user with all users.", shape="describe",
                      tool_emit=lambda k, p: frames.append((k, p)), provider=object())
    cards = [p for k, p in frames if k == "answer_parts"]
    if issue:
        assert out == "continue" and not cards
    else:
        assert out.stop_reason == "answered" and len(out.steps) == 1
        assert cards[0]["parts"][0]["facts"][-1]["value"] == "40.00% lower"


def test_declined_lookup_is_not_executed_twice_in_one_turn(monkeypatch):
    from pramanyx.agent import tool_loop

    calls = []
    question = "How many flights have a missing departure gate?"

    def decline(conn, args, **kwargs):
        calls.append(args["question"])
        return {"outcome": "abstained", "headline": "internal reason"}

    def loop(provider, system, q, tools, **kwargs):
        assert "already abstained" in kwargs["preface"] and "internal reason" not in kwargs["preface"]
        ask = next(t for t in tools if t.name == "answer_question")
        assert "already abstained" in ask.run({"question": " " + question})["error"]
        assert ask.run({"question": "Count flights"})["outcome"] == "abstained"

    monkeypatch.setattr(ct, "answer_question", decline)
    monkeypatch.setattr(ct, "converse_system_prompt", lambda *args, **kwargs: "")
    monkeypatch.setattr(tool_loop, "run_tool_loop", loop)
    for _ in range(2):
        ct.converse("c1", question, shape="describe", provider=object())
    assert calls == [question, "Count flights"] * 2


def test_a_caption_is_not_an_answer_on_its_own():
    assert not ct._says_something("Order Count: 9,938")
    assert ct._says_something("9,938 orders were placed in the last 30 days.")
    assert ct._says_something("Mytheresa led fiscal year 2025 GMV at 2,850,890.61 EUR.")


def test_a_defined_word_is_said_in_one_call_with_no_query(monkeypatch):
    """2026-11-30: "What is a completed order?" took the conversation five tool steps, a query and 84k prompt tokens."""
    from pramanyx.agent import converse_tools as CT
    from pramanyx.agent import origin_tools as OT

    asked: list = []
    monkeypatch.setattr(OT, "explain_definition", lambda conn, a: asked.append(a["term"]) or (
        {"found": True, "term": a["term"], "definitions": [{"means": "an order whose status is Complete"}]}
        if a["term"] == "completed order" else {"found": False}))

    class _Model:
        calls = 0

        def complete(self, **k):
            _Model.calls += 1
            assert "an order whose status is Complete" in k["user"]
            return CT._DefinitionSaid(answer="A completed order is an order whose status is Complete.")

    assert CT.term_asked("What is a completed order?") == "completed order"
    assert CT.defined_answer("c1", "What is a completed order?", _Model()) == (
        "A completed order is an order whose status is Complete.", "completed order")
    assert _Model.calls == 1
    assert CT.defined_answer("c1", "What is a cancelled order?", _Model()) is None, "nothing defines it: the loop looks"
    assert CT.defined_answer("c1", "What is total revenue by status?", _Model()) is None, "figures, not a word"
    assert _Model.calls == 1


def test_run_sql_says_a_share_of_one_row_and_tells_the_model_how_to_total_first(monkeypatch, fake_conn):
    """LuxExperience, 2026-11-30: the coworker said Europe was "100.00% of FY2025 GMV" (the others, 32%)."""
    one = _Result(columns=["region", "gmv_share_pct"], row_count=1, rows=[["Europe", "100.00"]])
    monkeypatch.setattr("pramanyx.sql.executor.execute_guarded", lambda conn, sql, **kw: one)
    sql = ("WITH base AS (SELECT region, SUM(gmv_eur) AS gmv_eur FROM orders GROUP BY region) SELECT region, "
           "ROUND(gmv_eur * 100.0 / NULLIF(SUM(gmv_eur) OVER (), 0), 2) AS gmv_share_pct FROM base WHERE region = 'Europe'")
    out = ct.run_sql("c1", {"sql": sql}, user_question="What share of FY2025 GMV came from Europe?")
    assert any("100% only because its total was taken over the one row" in c for c in out["caveats"])
    assert any("SHARE OF ONE ROW" in w for w in out["what_to_change"]), "the fix is the model's, not the reader's"
    assert not any("CTE" in c for c in out["caveats"])


def test_a_turn_sends_its_tools_lean_and_adds_a_group_when_the_conversation_needs_it():
    """The user, 2026-11-30: "the prompt must be lean — just enough to give a direction". The conversation sent all 49
    tool definitions (~8,900 tokens) on every step; a data question now starts with the data tools, a group its words
    name, and `more_tools` for the rest, which adds a group from the next step."""
    from pramanyx.agent.tool_groups import GROUPS, lean_roster
    full = ct.converse_tools("c1")
    lean = lean_roster(list(full), "What was revenue by product category last month?")
    names = [t.name for t in lean]
    assert "answer_question" in names and "run_sql" in names and names[-1] == "more_tools"
    assert not {"draft_agent", "platform_audit", "draft_automation"} & set(names)
    assert len(lean) < len(full)
    more = lean[-1]
    got = more.run({"group": "automations"})
    assert "draft_automation" in got["added"] and "draft_automation" in [t.name for t in lean]
    assert [t.name for t in lean][-1] == "more_tools"
    weekly = [t.name for t in lean_roster(list(ct.converse_tools("c1")), "Email me revenue every Monday")]
    assert "draft_automation" in weekly                                   # named by its words: there from the first step
    every_grouped = {n for _p, ns in GROUPS.values() for n in ns}
    # every held-back tool is a real one, in the panel or the coworker (delegation is optional; the coworker's grounding
    # read is listed while the install has a custom agent)
    from pramanyx.mcp import server
    coworker = set(server.mcp._tool_manager._tools) | {server.GROUNDING_TOOL}
    assert every_grouped - {"delegate_task"} <= {t.name for t in full} | coworker


def test_primitive_measurement_cannot_be_a_message(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("A literal message must not open a connection")
    monkeypatch.setattr(ct, "_connection", unexpected)
    out = ct.run_sql("example", {"sql": "SELECT 'missing' AS result"}, user_question="How many meters?")
    assert out.get("error") and "rows" not in out


def test_partial_period_warning_follows_primitive_rows_into_receipt(monkeypatch):
    from datetime import date
    from unittest.mock import Mock
    from pramanyx.sql.periods import last_period_in_progress

    columns, rows = ["quarter", "count"], [["2023-Q1", 9], ["2023-Q2", 4]]
    caveat = last_period_in_progress(columns, rows, today=date(2023, 5, 1))
    result = _Result(columns=columns, rows=rows, row_count=2, caveats=[caveat])
    receipt = Mock(return_value={})
    monkeypatch.setattr("pramanyx.routers.investigations.write_answer_receipt", receipt)
    frames = []
    ct.surface_primitive_answer(lambda *args: frames.append(args), "example", "SELECT * FROM periods", result, [])
    assert frames[0][0] == "sql"
    assert [p["caveats"] for k, p in frames if k == "guard_receipt"] == [[caveat]]
    assert receipt.call_args.kwargs["payload_extra"]["caveats"] == [caveat]
