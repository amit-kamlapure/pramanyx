"""Quick answer execution and persisted evidence with private synthetic data."""
from types import SimpleNamespace
from unittest.mock import Mock

import duckdb
import pytest

from pramanyx.control_plane.contracts.execution import QueryResult
from pramanyx.db import connection, history, registry
from pramanyx.kernel.ledger import Ledger
from pramanyx.org import context
from pramanyx.routers import investigations as inv
from pramanyx.sql import executor
from tests.unit.test_phase0_planner import CHANGES, FIXTURE, REFERENCE, plans  # noqa: F401 — parametrized fixture

SUM = "SELECT SUM(amount) AS total FROM sales"
DAY = SUM + " WHERE sold_at <= '2025-12-31'"


@pytest.fixture
def quick(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "REGISTRY_DB", tmp_path / "registry.db")
    monkeypatch.setenv("PRAMANYX_SYSTEM_DB", str(tmp_path / "ledger.db"))
    path = str(tmp_path / "sales.duckdb")
    with duckdb.connect(path) as db:
        db.execute("""CREATE TABLE sales AS SELECT * FROM (VALUES
            (11, 'West', TIMESTAMP '2025-12-31 18:30:00'),
            (52, 'East', TIMESTAMP '2025-12-31 00:00:00'),
            (76, 'West', TIMESTAMP '2026-01-01 00:00:00')) t(amount, region, sold_at)""")
    cid = registry.add_connection("Private sales", "duckdb", path)
    state = SimpleNamespace(cid=cid, sql=DAY, frames=[], calls=[], fixes=[], closes=[], repair=DAY)

    def open_db(*args, **kwargs):
        db = connection.DuckDBConnection(path, connection_id=cid)
        db.close = Mock(wraps=db.close)
        state.closes.append(db.close)
        return db

    class Model:
        model = "private-test"

        def complete(self, *args, response_model=None, **kwargs):
            if response_model is inv._ChatAnswer:
                return inv._ChatAnswer(sql=state.sql, headline=getattr(state, "headline", "Sales total."))
            if response_model is inv._PostAnswer:
                return inv._PostAnswer(narrative="", anomalies=[], trend="stable", confidence="high", questions=[])
            if "corrected_sql" in getattr(response_model, "model_fields", {}):
                state.fixes.append(kwargs.get("user"))
                return response_model(corrected_sql=state.repair, explanation="Use the requested period.")
            raise RuntimeError("No other model calls")

        complete_streaming = complete

    def ask(question="List sales figures"):
        return inv._answer_core(question, cid, [], skip_clarify=True,
                                emit=lambda kind, payload: state.frames.append((kind, payload)))

    def guarded(db, sql, **kwargs):
        state.calls.append((sql, kwargs))
        return state.execute(db, sql, **kwargs)

    state.ask, state.execute = ask, executor.execute_guarded
    monkeypatch.setattr(executor, "execute_guarded", guarded)
    monkeypatch.setattr("pramanyx.llm.provider.get_provider", lambda *a, **k: Model())
    monkeypatch.setattr("pramanyx.sql.writer.get_provider", lambda *a, **k: Model())
    monkeypatch.setattr("pramanyx.sql.inspect.inspect", lambda *a, **k: SimpleNamespace(valid=True, issues=[]))
    monkeypatch.setattr(connection, "open_connection_for", open_db)
    monkeypatch.setattr(connection, "open_connection_for_with_schema", open_db)
    monkeypatch.setattr("pramanyx.semantic.metrics.list_metrics", lambda *a, **k: [])
    yield state
    for close in state.closes:
        close.assert_called_once_with()


@pytest.mark.parametrize("mode", ["chat", "tool", "evaluation"])
def test_empty_statement_withholds_provisional_amounts_without_execution(quick, mode, monkeypatch):
    quick.sql = "   "
    quick.headline = "I cannot verify the amount. Estimate 781249."
    save = Mock(wraps=inv.save_chat_turn)
    monkeypatch.setattr(inv, "save_chat_turn", save)
    result = inv._answer_core("List sales figures", quick.cid, [], skip_clarify=True,
                              session_id="private35", frame_only=mode == "evaluation",
                              persist_question="List sales figures" if mode == "tool" else "",
                              emit=lambda kind, payload: quick.frames.append((kind, payload)))
    assert result.outcome == "abstained" and not result.receipt_id and not result.rows
    assert not quick.calls and not quick.fixes
    assert "781249" not in str(quick.frames) and "left out the estimate" in result.headline
    event, data = quick.frames[-1]
    assert event == "done" and not data["has_receipt"]
    if mode == "chat":
        save.assert_called_once()
        assert data["stored_report_id"] == result.inv_id and result.inv_id
        saved = history.get_chat_answer(result.inv_id)["report"]
        assert "781249" not in str(saved) and saved["headline"] == result.headline
    else:
        save.assert_not_called()
        assert not result.inv_id and "stored_report_id" not in data


def evidence(q, answer):
    assert answer.outcome == "answered" and answer.receipt_id, answer
    raw = Ledger.default().receipt_by_id(answer.receipt_id)
    assert raw["artifact"]["kind"] == "chat_answer"
    sql = raw["artifact"]["payload"]["sql"]
    assert [e["detail"] for e in raw["lineage"] if e["relation"] == "source_sql"] == [sql]
    stored = history.get_chat_answer(answer.inv_id)["report"]
    assert sql == answer.sql == stored["sql"] == [p["sql"] for k, p in q.frames if k == "sql"][-1]
    assert stored["rows"] == answer.rows
    return raw


@pytest.mark.parametrize("mode", ["first", "repair", "unit"])
def test_final_executed_statement_controls_history_frames_and_ledger(quick, monkeypatch, mode):
    if mode == "repair":
        quick.sql = SUM
        execute = quick.execute

        def first_error(db, sql, **kwargs):
            if sql == SUM:
                return QueryResult(hypothesis_id="chat", sql=sql, columns=[], rows=[], row_count=0, error="Bad window")
            return execute(db, sql, **kwargs)

        quick.execute = first_error
    if mode == "unit":
        quick.sql = SUM
        unit = SimpleNamespace(sql=DAY, action="removed", said="Checked the unit.",
                               receipt=lambda: {"guard": "unit_premise", "action": "removed"})
        monkeypatch.setattr("pramanyx.sql.unit_scale.guard", Mock(side_effect=[None, unit]))
    answer = quick.ask()
    raw = evidence(quick, answer)
    assert answer.rows == [["63"]] and "2026-01-01" in answer.sql
    assert "guarded:trust-gate" in answer.doors and "repaired:day-window" in answer.doors
    assert [kw for _, kw in quick.calls] == [{"query_id": label} for label in
        {"first": ["chat"], "repair": ["chat", "chat"], "unit": ["chat", "chat-unit"]}[mode]]
    assert len(quick.fixes) == int(mode == "repair")
    assert len([r for r in answer.guard_receipts if r["guard"] == "day_window"]) == 1
    assert any(e["ref"] == "guard:day_window" for e in raw["lineage"])
    if mode == "repair":
        [fix] = [r for r in answer.guard_receipts if r["guard"] == "sql_repair"]
        assert fix["after"] == answer.sql


def test_no_second_preflight_or_metric_rewrite(quick, monkeypatch):
    from pramanyx.sql import metric_filter_guard, safety
    from pramanyx.semantic import enforcement

    quick.sql = SUM
    preflight = Mock(wraps=safety.preflight_repair)
    apply = Mock(wraps=metric_filter_guard.enforce_metric_filters)
    metric = SimpleNamespace(name="sales", label="Sales", status="approved", tables=["sales"], filters=[],
                             sql=SUM + " WHERE region <> 'East'")
    rules = enforcement.declared_filter_rules("sales", [metric], "duckdb")
    assert rules
    monkeypatch.setattr(safety, "preflight_repair", preflight)
    monkeypatch.setattr(metric_filter_guard, "enforce_metric_filters", apply)
    monkeypatch.setattr(enforcement, "rules_for_statement", lambda *args, **kwargs: rules)
    answer = quick.ask()
    evidence(quick, answer)
    assert answer.rows == [["87"]] and answer.sql.count("'East'") == 1
    apply.assert_called_once()
    preflight.assert_called_once()
    assert len(quick.calls) == 1 and "repaired:declared-filter" in answer.doors


@pytest.mark.parametrize("why", ["blocked", "missing", "changed"])
def test_refusal_or_unconfirmed_statement_releases_nothing(quick, monkeypatch, why):
    token = ["west"]
    monkeypatch.setattr(connection, "result_cache_tenancy", lambda: token[0])
    save = Mock()
    monkeypatch.setattr(inv, "save_chat_turn", save)

    def fail(db, sql, **kw):
        if why == "changed":
            token[0] = "east"
        return QueryResult(hypothesis_id="chat", sql="" if why == "missing" else sql, columns=["x"],
                           rows=[["private"]], row_count=1, error="[ROW POLICY] refused" if why == "blocked" else None)

    quick.execute = fail
    answer = quick.ask()
    assert answer.outcome == "query_failed" and not answer.rows and not answer.receipt_id
    assert "private" not in str(quick.frames) and not quick.fixes
    save.assert_not_called()


def test_signed_reader_gets_only_policy_scoped_rows_and_no_internal_value_hints(quick, monkeypatch):
    quick.sql = SUM + " WHERE region <> 'Other'"
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    monkeypatch.setattr("pramanyx.rbac.resolver.resolve_roles", lambda *_: ["analyst"])
    monkeypatch.setattr("pramanyx.rbac.row_policy.resolve_row_filters", lambda *a: {"sales": "region = 'West'"})
    sample = Mock(side_effect=AssertionError("unfiltered probe"))
    monkeypatch.setattr("pramanyx.sql.join_guard.filter_domain_check", sample)
    user = context.set_user_id("reader")
    try:
        answer = quick.ask()
        payload = evidence(quick, answer)["artifact"]["payload"]
        assert payload["answer_policy"] == connection.result_cache_tenancy()
        assert payload["answer_policy"].startswith("rp:")
        assert answer.rows == [["87"]] and "West" in answer.sql and "East" not in str(quick.frames)
        assert "row-policy" in answer.doors and "unchecked:filter-domain" in answer.doors
        assert "guarded:filter-domain" not in answer.doors
        assert not quick.fixes
        sample.assert_not_called()
    finally:
        context.reset_user_id(user)


def test_narrowed_empty_answer_does_not_probe_other_dates_or_column_profiles(quick, monkeypatch):
    quick.sql = ("SELECT SUM(amount) / 100 AS dollars FROM sales "
                 "WHERE sold_at >= '2025-12-31' AND sold_at < '2026-01-01'")
    monkeypatch.setattr(connection, "_row_policy_principal", lambda: ("default", "reader", ["analyst"]))
    monkeypatch.setattr("pramanyx.rbac.row_policy.resolve_row_filters", lambda *a: {"sales": "region = 'North'"})
    profile = Mock(side_effect=AssertionError("unfiltered profile"))
    latest = Mock(side_effect=AssertionError("unfiltered date probe"))
    monkeypatch.setattr("pramanyx.tools.profile_cache.column_profile", profile)
    monkeypatch.setattr("pramanyx.answer.empty_period.explain", latest)
    answer = quick.ask("List sales figures, divide cents by 100")
    assert not answer.rows and "current access" in answer.headline
    assert any(r["guard"] == "unit_premise" and r["action"] == "flagged" for r in answer.guard_receipts)
    profile.assert_not_called()
    latest.assert_not_called()


def test_unattested_filter_replacement_is_withheld(monkeypatch):
    result = QueryResult(hypothesis_id="chat", sql=SUM, columns=["total"], rows=[[999]], row_count=1,
                         doors=["repaired:deterministic"])
    monkeypatch.setattr(executor, "execute_guarded", lambda *a, **k: result)
    out = inv._execute_chat_sql(SimpleNamespace(dialect="duckdb"), SUM + " WHERE region = 'Weest'")
    assert out.error and not out.rows and not out.row_count


def test_native_engine_and_label_survive_the_guard(monkeypatch):
    query = "SELECT `gross sales` FROM `weekly`"
    db = SimpleNamespace(dialect="bigquery", writes_native_sql=True)
    seen = []

    def run(label, sql):
        seen.append((label, sql))
        return QueryResult(hypothesis_id=label, sql=sql + " /* pramanyx asked_by=reader */",
                           columns=["gross sales"], rows=[[5]], row_count=1)

    db.execute = run
    answer = inv._execute_chat_sql(db, query, label="chat-whole")
    assert seen == [("chat-whole", query)] and answer.sql == query
    assert "guarded:trust-gate" in answer.doors and not any(d.startswith("translated:") for d in answer.doors)


@pytest.mark.parametrize("binds", [False, True])
def test_model_repair_requires_its_own_metric_filter(quick, monkeypatch, binds):
    from pramanyx.semantic import enforcement
    from pramanyx.sql import metric_filter_guard

    quick.sql = SUM
    metric = SimpleNamespace(name="sales", label="Sales", status="approved", tables=["sales"], filters=[],
                             sql=SUM + " WHERE region <> 'East'")
    rules = enforcement.declared_filter_rules("sales", [metric], "duckdb")
    apply = Mock(wraps=metric_filter_guard.enforce_metric_filters)
    monkeypatch.setattr(metric_filter_guard, "enforce_metric_filters", apply)
    monkeypatch.setattr(enforcement, "rules_for_statement", lambda *a, **k: rules)
    dry_run = connection.DuckDBConnection.dry_run
    execute = quick.execute

    def dry(db, sql):
        if not binds and "sold_at" in sql and "'East'" in sql:
            return False, "Filter cannot bind"
        return dry_run(db, sql)

    def fail_first(db, sql, **kwargs):
        if len(quick.calls) == 1:
            return QueryResult(hypothesis_id="chat", sql=sql, columns=[], rows=[], row_count=0, error="Bad window")
        return execute(db, sql, **kwargs)

    monkeypatch.setattr(connection.DuckDBConnection, "dry_run", dry)
    quick.execute = fail_first
    answer = quick.ask()
    assert apply.call_count == 2  # one application per candidate
    assert all(sql.count("'East'") == 1 for sql, _ in quick.calls)
    if binds:
        evidence(quick, answer)
        assert answer.rows == [["11"]] and "repaired:declared-filter" in answer.doors
        assert len(quick.calls) == 2 and "2026-01-01" in answer.sql
    else:
        assert len(quick.calls) == 1 and not answer.rows and not answer.receipt_id
        assert any(r["guard"] == "repair_recheck" and "metric filter" in r["detail"] for r in answer.guard_receipts)


@pytest.mark.parametrize("statement,expected", [(SUM, True), (DAY, False)])
def test_plan_and_governed_badge_require_matching_sql(quick, monkeypatch, statement, expected):
    from pramanyx.agent import structured_reading
    from pramanyx.agent.governed_metric import Reference
    from pramanyx.semantic.execution_plan import bind
    from pramanyx.semantic.metrics import MetricDefinition

    metric = MetricDefinition(name="sales", label="Sales", connection=quick.cid, sql=statement,
                              status="approved", tables=["sales"])
    plan = bind(metric, quick.cid, "main", sql=statement)
    ref = Reference("sales", "Sales", statement, plain=True, measure="SUM(amount)", semantic_plan=plan)
    reading = structured_reading.Reading(structured_reading.COMPLETE, "metric", statement, "Sales", [], "auto",
                                         metric="sales", tables=["sales"], reference=ref)
    monkeypatch.setattr(structured_reading, "read", lambda *a, **k: reading)
    answer = quick.ask()
    raw = evidence(quick, answer)
    refs = {e["ref"] for e in raw["lineage"] if e["relation"] == "validated_by"}
    assert ("guard:semantic_plan" in refs) == ("guard:governed_metric" in refs) == expected
    assert ("semantic_plan" in raw["artifact"]["payload"]) == expected
    assert [p["adopted"] for k, p in quick.frames if k == "governed_metric"] == [expected]
    assert answer.receipt["governed"] == expected
    assert answer.rows == [["139" if expected else "63"]]


def test_share_denominator_uses_its_own_executed_sql(quick):
    quick.sql = SUM + " WHERE region = 'West'"
    run = quick.execute

    def translated(db, sql, **kwargs):
        if kwargs["query_id"] == "chat-whole":
            sql = sql.replace("AS total", "AS actual_grand_total")
        return run(db, sql, **kwargs)

    quick.execute = translated
    answer = quick.ask("Show West sales")
    evidence(quick, answer)
    assert answer.rows == [["87"]]
    assert [kw["query_id"] for _, kw in quick.calls] == ["chat", "chat-whole"]
    [whole] = [p for k, p in quick.frames if k == "narrative" and p.get("whole_sql")]
    assert "actual_grand_total" in whole["whole_sql"] and "62.6%" in whole["narrative"]


def test_warned_answer_keeps_executor_caveat_in_frames_and_ledger(quick):
    quick.sql = SUM + " WHERE region = 'Atlantis'"
    answer = quick.ask()
    payload = evidence(quick, answer)["artifact"]["payload"]
    warnings = [c for c in answer.caveats if "Atlantis" in c]
    assert len(warnings) == 1 and warnings[0] in payload["caveats"]
    said = [c for k, p in quick.frames if k == "guard_receipt" for c in p.get("caveats", [])]
    assert said.count(warnings[0]) == 1 and not quick.fixes


def test_placeholder_and_catalog_refused_before_the_warehouse():
    db = SimpleNamespace(dialect="duckdb", execute=Mock(side_effect=AssertionError("unexpected read")))
    for sql in ("SELECT NULL AS total FROM sales", "SELECT * FROM information_schema.tables"):
        result = inv._execute_chat_sql(db, sql)
        assert result.error and not result.rows
    db.execute.assert_not_called()


def test_planner_45_through_the_actual_quick_door(plans, tmp_path):  # noqa: F811
    """The historical planner test uses a bare cursor. Compare those same plans through the answering door."""
    def cells(rows):
        return sorted([(str(k).split(" 00:00")[0] if k not in (None, "NULL") else None,
                        round(float(v), 7) if v not in (None, "NULL") else None) for k, v in rows], key=repr)

    assert len(CHANGES) * len(REFERENCE) == 45
    for variant, change in CHANGES.items():
        path = str(tmp_path / f"{variant}.duckdb")
        with duckdb.connect(path) as source:
            source.execute(FIXTURE)
            if change:
                source.execute(change)
            expected = {key: cells(source.execute(sql).fetchall()) for key, sql in REFERENCE.items()}
        db = connection.DuckDBConnection(path, connection_id=f"private-{variant}")
        try:
            for name, reference in expected.items():
                result = inv._execute_chat_sql(db, plans[name])
                assert not result.error and "guarded:trust-gate" in result.doors, (variant, name, result)
                assert cells(result.rows) == reference, (variant, name, result.sql)
        finally:
            db.close()


def test_message_only_measurement_never_runs(quick):
    quick.sql = "SELECT 'I cannot verify this.' AS message"
    answer = quick.ask("What is the total amount of sales?")
    assert answer.outcome == "abstained" and not quick.calls and not answer.rows


def test_routed_count_has_one_read_no_catalog_resampling_or_model_calls(quick, monkeypatch):
    from pramanyx.agent import grounding, structured_reading as sr
    from pramanyx.tools import data_catalog

    reading = sr.Reading(path=sr.COMPLETE, source="object", sql="SELECT COUNT(*) AS n FROM sales",
                         caption="Sales count", steps=["Count sales"], chart_type="none",
                         count_followups=("How many sales are there by region?",))
    read = Mock(return_value=reading)
    resample = Mock(return_value="")
    model = Mock(model="private-test")
    provider = Mock(return_value=model)
    monkeypatch.setattr(grounding, "dialect_of", lambda c, db=None: "duckdb")
    monkeypatch.setattr(sr, "read", read)
    monkeypatch.setattr(data_catalog, "build_data_catalog", resample)
    monkeypatch.setattr("pramanyx.llm.provider.get_provider", provider)
    req = inv.AskRequest(question="How many sales are there?", connection_id=quick.cid)
    assert inv._read_completely(req, quick.cid) is True
    answer = inv._answer_core(req.question, quick.cid, [], emit=lambda *args: quick.frames.append(args),
                              question_plan=req._question_plan, skip_clarify=True)
    assert answer.outcome == "answered" and str(answer.rows[0][0]) == "3" and "3" in answer.headline
    assert answer.followups == list(reading.count_followups)
    read.assert_called_once()
    resample.assert_not_called()
    assert not model.method_calls


def test_incomplete_bucket_never_streams_or_saves_false_trend(quick, monkeypatch):
    from datetime import date
    from pramanyx.sql.periods import last_period_in_progress

    caveat = last_period_in_progress(["quarter", "n"], [["2025-Q4", 2], ["2026-Q1", 1]], date(2026, 1, 10))
    real = quick.execute

    def with_warning(*args, **kwargs):
        result = real(*args, **kwargs)
        result.caveats = [caveat]
        return result

    quick.execute = with_warning
    quick.sql = "SELECT DATE_TRUNC('quarter', sold_at) AS quarter, COUNT(*) AS n FROM sales GROUP BY 1 ORDER BY 1"
    quick.headline = "Sales dropped."
    model = inv._PostAnswer(headline="Sales dropped to 1.", narrative="Sales fell. The current quarter is incomplete.",
                            trend="down", anomalies=["A record low."])
    from pramanyx.llm import provider
    original = provider.get_provider

    def narrate(**kwargs):
        kwargs["on_text"]("Sales fell to a record low.")
        return model

    monkeypatch.setattr(provider, "get_provider", lambda role, *a, **kw: (
        SimpleNamespace(complete_streaming=narrate) if role == "narrator" else original(role, *a, **kw)))
    answer = quick.ask("Show sales by quarter")
    assert answer.outcome == "answered" and caveat in answer.caveats
    assert "dropped" not in answer.headline.lower()
    assert not [k for k, _ in quick.frames if k in ("narrative_delta", "insight_delta")]
    narrative = next(p for k, p in quick.frames if k == "narrative")
    assert "fell" not in narrative["narrative"] and not narrative["anomalies"] and not narrative["trend"]


@pytest.mark.parametrize("mode", ["chat", "tool", "evaluation"])
def test_missing_filter_does_not_file_a_tool_attempt_as_a_reply(quick, mode, monkeypatch):
    save = Mock()
    monkeypatch.setattr(inv, "save_chat_turn", save)
    resolution = SimpleNamespace(feasibility="not_answerable", caveat="Unknown region", not_found=[])
    monkeypatch.setattr("pramanyx.semantic.answer_resolution.resolve", lambda *a, **k: resolution)
    result = inv._answer_core("List sales in North", quick.cid, [], skip_clarify=True,
                              session_id="private35", frame_only=mode == "evaluation",
                              persist_question="Which regions had sales?" if mode == "tool" else "",
                              emit=lambda kind, payload: quick.frames.append((kind, payload)))
    assert result.outcome == "abstained" and result.headline == "Unknown region"
    assert not quick.calls
    if mode == "chat":
        save.assert_called_once()
        assert save.call_args.kwargs["headline"] == result.headline
    else:
        save.assert_not_called()


def test_comparison_is_in_the_live_narrative_and_saved_turn(quick):
    quick.sql = """SELECT count(*) FILTER (WHERE region='West') AS subset_orders, count(*) AS total_orders,
        sum(amount) FILTER (WHERE region='West') AS subset_sales_usd, sum(amount) AS total_sales_usd FROM sales"""
    answer = quick.ask("How many West orders and how much in sales?")
    assert answer.outcome == "answered" and answer.inv_id
    narrative = next(data["narrative"] for kind, data in quick.frames if kind == "narrative")
    assert "66.7% of orders" in narrative and "62.6% of sales" in narrative
    assert "$43.50" in narrative and "$52.00" in narrative
    assert history.get_chat_answer(answer.inv_id)["report"]["insight"]["narrative"] == narrative
    assert len(quick.calls) == 1
