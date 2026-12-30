
import duckdb
import pytest

from pramanyx.agent import contribution as C
from pramanyx.agent.analyst import AnalystTurn, _stop_reason, _measure_amounts, analyst_system_prompt
from pramanyx.agent.tool_loop import ToolSpec

ASK = ("How did sales change from March to April? Which region contributed most to the change? "
       "Show each region’s sales and its contribution in dollars.")
SCHEMA = """TABLE: sales  (7 rows)
  booked  date
  region  text
  value_usd  numeric
"""
SPEC = dict(metric_table="sales", date_column="sales.booked", metric_sql="SUM(value_usd)",
            metric_label="Sales USD", comparison_start="2026-03-01", comparison_end="2026-03-31",
            observation_start="2026-04-01", observation_end="2026-04-30",
            named_dimensions=["sales.region", "customers.region"])


def test_scopes_and_guards():
    for patch in [dict(metric_sql="AVG(value_usd)"), dict(metric_filters=["status = 'paid'"]),
                  dict(metric_is_ratio=True), dict(dimensions=[]), dict(named_dimensions=["customers.region"]),
                  dict(metric_sql="SUM(nonexistent)"), dict(date_column="customers.day"),
                  dict(comparison_end="2026-04-02"), dict(metric_table="bad;"), dict(no_prior_period=True)]:
        assert C.comparison({**SPEC, **patch}, SCHEMA, ASK) is None


def test_reduced_prompt_preserves_scope_and_binding():
    schema = SCHEMA + "  detail  text  ~ e.g. <data>sample</data>\nTABLE: other  (3 rows)\n"
    schema += "  item  text  ~ e.g. <data>unrelated</data>\n" * 400
    schema += ("METRICS CATALOG (use these exact SQL expressions — do not re-derive):\n"
               "  SALES (Sales USD): SELECT SUM(value_usd) FROM sales\n    Tables: sales\n    ⚠ Important\n"
               "  OTHER (Other): SELECT irrelevant FROM other\n  MORE (More): SELECT 1\n"
               "METRICS CATALOG — RETIRED: OLD\nJOIN INTEGRITY: caution")
    compact = C.intake_context(schema, ASK)
    assert "irrelevant" not in compact and "unrelated" not in compact
    assert all(x in compact for x in ("sample", "item  text", "Important", "SUM(value_usd)", "RETIRED", "JOIN INTEGRITY"))
    assert C.intake_context(schema, "Unrecognized") == schema


def test_reconciled_result_passes_once_with_warned_and_prose_backstops():
    turn = AnalystTurn("demo", None, {"_ada_intake": dict(SPEC, amount_comparison=C.comparison(SPEC, SCHEMA, ASK))})
    tools = [ToolSpec("conclude", "", {}, lambda _: {}, concludes=True)]
    assert _stop_reason(turn, tools)
    turn.conclusion = {"answer": "A leads"}
    assert _stop_reason(turn, tools) is None
    turn.state["investigation_phases"] = [{"findings": [{"rows": [[1]], "trust_caveat": "bad join"}]}]
    assert "bad join" in _stop_reason(turn, tools)
    with duckdb.connect() as db:
        db.execute("create table sales(booked timestamp, region varchar, value_usd decimal(14,2))")
        db.execute("""insert into sales values ('2026-03-31 23:59:59','A',120.43), ('2026-04-01','A',30.12),
                 ('2026-03-01','B',80), ('2026-04-30 23:59:59','C',10), ('2026-05-01','A',999)""")
        def run(args):
            cur = db.execute(args["sql"])
            rows = cur.fetchall()
            return dict(columns=[c[0] for c in cur.description], rows=rows, row_count=len(rows), result_id="r")
        assert _measure_amounts(turn, run)
        assert turn.intake["amount_result"] == "r"
        assert "reconciled" in analyst_system_prompt("demo", turn.intake, 12, shape="describe")
        result = run({"sql": turn.measured_by_code[0][0]})
        assert float(result["rows"][0][3]) == -160.31
        assert not C.reconciled({**result, "truncated": True})
        assert not C.reconciled({**result, "caveats": ["missing records"]})
        assert not C.reconciled({**result, "not_the_declared_measure": "different metric"})
        result["rows"].pop()
        result["row_count"] -= 1
        assert not C.reconciled(result)
        db.execute("delete from sales where booked < '2026-04-01'")
        assert not _measure_amounts(turn, run)


def test_complete_result_hides_repeat_queries_but_a_real_gap_reopens_investigation(monkeypatch, faux_llm):
    from pramanyx.agent.analyst import _amount_tools
    from pramanyx.agent.tool_loop import run_tool_loop
    from pramanyx.llm.faux import FauxToolCall
    from pramanyx.llm.provider import LLMProvider
    intake = dict(SPEC, amount_result="r", amount_comparison={}, question_shape="describe")
    turn = AnalystTurn("demo", None, {"_ada_intake": intake, "question_shape": "diagnose"})
    readings = []
    roster = [ToolSpec("run_sql", "", {}, lambda args: readings.append(args["sql"]) or "40"),
              ToolSpec("describe_table", "", {}, lambda _: {}),
              ToolSpec("conclude", "", {}, lambda _: {}, concludes=True)]
    monkeypatch.setattr("pramanyx.agent.explore.build_analysis_ledger", lambda *a, **kw: "restored")
    menu = _amount_tools(turn, roster)
    assert [t.name for t in menu] == ["conclude", "investigate_gap"]
    assert "refused" in menu[1].run({})
    stmt = "SELECT SUM(value_usd) FROM sales WHERE region = 'West'"
    faux_llm.set_responses([
        FauxToolCall(name="investigate_gap", payload={"missing": "Requested West region only"}),
        FauxToolCall(name="run_sql", payload={"sql": stmt}), "West recorded $40."])
    result = run_tool_loop(LLMProvider(backend="faux", role="coder"), "sys", ASK, menu)
    assert readings == [stmt] and result.answer == "West recorded $40."
    assert "run_sql" in {t["function"]["name"] for t in faux_llm.calls()[1].kwargs["tools"]}
    assert menu == roster and "amount_result" not in turn.intake
    assert turn.intake["question_shape"] == "diagnose" and turn.state["analysis_ledger"] == "restored"


def _approved(monkeypatch):
    from pramanyx.semantic import metrics
    sale = metrics.MetricDefinition(name="sales", label="Sales USD", unit="USD",
                                    sql="SELECT SUM(value_usd) AS sales FROM sales", tables=["sales"],
                                    dimensions=["region"], status="approved")
    monkeypatch.setattr(metrics, "list_metrics", lambda **k: [sale])
    return sale


def test_resolves_only_complete_unambiguous_comparisons(monkeypatch):
    sale = _approved(monkeypatch)
    ask = "In the retail schema, " + ASK.replace("April?", "April 2026?")
    def read(q=ask, schema=SCHEMA):
        plan = C.candidate(q, "test", "retail")
        return C.bind(q, schema, plan, "region") if plan else None
    resolved = read()
    assert resolved and resolved.observation_end == "2026-04-30"
    assert resolved.comparison_start == "2026-03-01" and resolved.yoy_start is None
    assert resolved.metric_table == "sales" and resolved.date_column == "sales.booked"
    for q in (ASK, ask.replace("dollars", "euros"), ask.replace("March", "April")):
        assert read(q) is None
    assert read(schema=SCHEMA + "  paid_at  timestamp\n") is None
    sale.time_column = "booked"
    assert read(schema=SCHEMA + "  paid_at  timestamp\n")
    sale.filters = ["region = 'East'"]
    assert read() is None
    sale.filters = []
    sale.sql = "SELECT SUM(value_usd) FROM sales WHERE region = 'East'"
    assert read() is None


def test_explicit_schema_and_months_bind_approved_metric(monkeypatch):
    from pramanyx.semantic import metrics
    metric = metrics.MetricDefinition(name="GMV", label="GMV (EUR)", unit="EUR", status="approved",
                sql="SELECT SUM(gmv_eur) AS gmv FROM orders", tables=["orders"],
                dimensions=["platform", "ship_country", "channel", "segment"])
    monkeypatch.setattr(metrics, "list_metrics", lambda **k: [metric])
    q = ("In the retail_demo schema, how did GMV change from October to November 2026? "
         "Which platform contributed most to the change? Show each platform’s GMV for both months "
         "and its contribution in euros.")
    schema = "TABLE: orders  (8 rows)\n  order_date  date\n  platform  text\n  gmv_eur  numeric\n"
    def resolve():
        plan = C.candidate(q, "demo", "retail_demo")
        return C.bind(q, schema, plan, "platform") if plan else None
    result = resolve()
    assert result.metric_sql == "SUM(gmv_eur)" and result.dimensions == ["orders.platform"]
    assert (result.comparison_start, result.observation_end) == ("2026-10-01", "2026-11-30")
    metric.time_kind = "stock"
    assert resolve() is None
    metric.time_kind = "flow"
    metric.sql = "SELECT SUM(gmv_eur) FROM unrelated.orders"
    assert resolve() is None


@pytest.mark.parametrize("with_preferences,question", [
    (False, "Rank the territories behind the March to April 2026 sales swing. Give both totals and dollar deltas."),
    (False, "How much did each territory add to or take away from sales between March and April 2026?"),
    (False, "Show sales by territory in 2026-03 and 2026-04 with the biggest contributor and dollar deltas."),
    (True, "What part of the March to April 2026 sales swing came from each territory?"),
])
def test_calls_from_intake_to_checked_answer(monkeypatch, tmp_path, faux_llm, with_preferences, question):
    """Exercise the full loop and synthesis with scripted model replies and real SQL."""
    import json
    from pramanyx.agent import analyst
    from pramanyx.db.connection import DuckDBConnection
    from pramanyx.llm.faux import FauxToolCall

    path = str(tmp_path / "reconcile.duckdb")
    with duckdb.connect(path) as db:
        db.execute("create table sales(booked date, region varchar, value_usd decimal(12,2))")
        db.execute("""insert into sales values ('2026-03-01','East',105.45), ('2026-04-02','East',140.57),
                    ('2026-03-01','West',95.12), ('2026-04-30','West',100.13), ('2026-05-01','West',800)""")
    conn = DuckDBConnection(path)
    from types import SimpleNamespace
    _approved(monkeypatch)
    scope = SimpleNamespace(open=lambda: conn, connection_id="sample", eff_schema="retail", schema_context="")
    monkeypatch.setattr("pramanyx.canvas.scope.resolve_execution_scope", lambda *a, **kw: scope)
    monkeypatch.setattr("pramanyx.routers._shared.get_schema_cached", lambda *a, **kw: SCHEMA)
    monkeypatch.setattr("pramanyx.tools.data_catalog.build_data_catalog",
                        lambda *a, **kw: pytest.fail("catalogue fetched for a complete binding"))
    if with_preferences:
        monkeypatch.setattr("pramanyx.agent.grounding.person_memory", lambda: "Use short sentences.")
    else:
        monkeypatch.setattr("pramanyx.feedback.priors._graph_prior_section",
                            lambda *a, **kw: pytest.fail("graph explored on an exact binding"))
        monkeypatch.setattr("pramanyx.agent.grounding.external_docs",
                            lambda *a, **kw: pytest.fail("writer context read on a complete comparison"))
    statements = []

    def query(cid, args, **kw):
        statements.append(args["sql"])
        with duckdb.connect(path, read_only=True) as reader:
            cur = reader.execute(args["sql"])
            rows = cur.fetchall()
            return dict(columns=[c[0] for c in cur.description], rows=rows, row_count=len(rows))
    monkeypatch.setattr("pramanyx.agent.converse_tools.run_sql", query)
    reading = json.dumps({"intent": "contribution", "dimension": "region", "restricted": False})
    faux_llm.set_responses([reading] + [FauxToolCall(name="conclude", payload={
        "headline": "Sales rose $40.13, led by the East",
        "answer": "Sales rose from $200.57 to $240.70 (+20.01%). East grew from $105.45 to $140.57, "
                  "adding $35.12 (87.52% of the gain).",
        "exhibits": [{"result": "adhoc_2_1", "claim": "East added $35.12 and West added $5.01."}],
        "figures": [], "gaps": ""})])
    try:
        answer = analyst.run_analyst("sample", question, persist=False)
        assert len(statements) == 1
        assert answer.stop_reason == "concluded"
        assert answer.report and "East" in answer.report["headline"]
        assert "87.52%" in answer.report["executive_summary"]
        if not with_preferences:
            assert answer.checked_comparison and len(faux_llm.calls()) == 1
            assert "region" in faux_llm.calls()[0].user and "SUM(" not in faux_llm.calls()[0].user
            assert "$200.57" in answer.answer and "$240.70" in answer.answer and "$40.13" in answer.answer
            assert "West" in answer.report["exhibits"][0]["claim"]
            return
        assert not answer.checked_comparison
        assert len(faux_llm.calls()) == 2
        if with_preferences:
            assert "Use short sentences." in faux_llm.calls()[-1].system
        last = faux_llm.calls()[-1]
        assert "WITH amounts AS" not in last.user
        assert "adhoc_2_1" in last.user
        assert "investigate_gap" in last.system
        assert {tool["function"]["name"] for tool in last.kwargs["tools"]} == {"conclude", "investigate_gap"}
    finally:
        conn.close()


def test_checked_answer_uses_signed_change_and_delegates_ambiguous_results():
    ask = ASK.replace("April?", "April 2026?")
    intake = dict(SPEC, amount_unit="usd", amount_result="r", amount_comparison={"dim": "region"})
    def render(rows):
        result = dict(result_id="r", columns=["region", "march", "april", "contribution_usd",
                                              "change_pct", "contribution_pct"], rows=rows, row_count=len(rows))
        return C.checked_conclusion(intake, result, ask)
    down = [["Total", 200, 150, -50, -25, 100], ["A", 100, 90, -10, -10, 20], ["B", 100, 60, -40, -40, 80]]
    draft = render(down)
    assert "fell 25.00%" in draft["headline"] and "B accounted for 80.00%" in draft["answer"]
    assert "-$40.00" in draft["answer"] and draft["exhibits"][0]["result"] == "r"
    for bad in (["B", 100, 60, -40, -40, 90], ["B", 100, 60, -40, None, 80],
                ["B", 100, 60, -39, -40, 80], ["Unassigned", 100, 60, -40, -40, 80]):
        assert render(down[:2]+[bad]) is None
    assert render([down[0], ["A", 100, 75, -25, -25, 50], ["B", 100, 75, -25, -25, 50]]) is None
    assert render([down[0], ["A", 100, 110, 10, 10, -20], ["B", 100, 40, -60, -60, 120]]) is None


def test_explicit_corrections_remain_separate_from_graph_context(monkeypatch):
    from pramanyx.feedback import priors
    monkeypatch.setattr(priors, "_graph_prior_section", lambda *a: "Graph")
    monkeypatch.setattr(priors, "_match_resolutions", lambda *a: [])
    monkeypatch.setattr(priors, "_match_corrections", lambda *a, **kw: [])
    assert priors.build_correction_rules(ASK, "demo") == ""
    assert priors.build_corrections_section(ASK, "demo") == "Graph\n"
    monkeypatch.setattr(priors, "_build_corrections_block", lambda rows: "A correction")
    assert priors.build_correction_rules(ASK, "demo") == "A correction\n"
    assert priors.build_corrections_section(ASK, "demo") == "A correction\nGraph\n"


@pytest.mark.parametrize("intent,group,restricted", [
    ("other", "region", False), ("contribution", "region", True),
    ("contribution", "unknown", False), ("contribution", "", False)])
def test_unresolved_semantics_never_authorize_a_query(monkeypatch, intent, group, restricted):
    from types import SimpleNamespace
    _approved(monkeypatch)
    question = "Which territory moved sales the furthest in 2026-04 vs 2026-03?"
    plan = C.candidate(question, "demo", "retail")
    assert [m.month for m in plan.months] == [3, 4]
    model = SimpleNamespace(complete=lambda **kw: C.Reading(intent=intent, dimension=group, restricted=restricted))
    assert C.recognize(question, plan, model) is None


def test_month_extraction_is_independent_of_wording():
    from datetime import date
    for q in ("Nov 2026 vs Oct 2026", "October to November 2026", "2026-10 vs 2026-11"):
        assert C.month_intent(q) == (date(2026, 10, 1), date(2026, 11, 1))
    assert C.month_intent("October or November") is None
    assert C.month_intent("2026-10-12 vs 2026-11-15") is None


def test_only_implicit_process_ambiguity_goes_to_the_comparison_classifier(monkeypatch):
    from pramanyx.ontology.framing import Frame, FrameOutcome, FrameTerm
    from pramanyx.agent import framing
    _approved(monkeypatch)
    question = "Break out March to April 2026 sales by territory with each dollar delta."
    frame = Frame(question=question, terms=[FrameTerm(kind="metric", text="sales", target="sales")],
                  outcomes=[FrameOutcome(kind="promise", name=n, label=n, entity=n, object_type=n, usable=True)
                            for n in ("Dispatch deadline", "Refund deadline")])
    monkeypatch.setattr(framing, "resolve_frame", lambda *a, **kw: frame)
    plan = C.candidate(question, "demo", "retail")
    assert plan.alternatives == ("Dispatch deadline", "Refund deadline")
    frame.terms.append(FrameTerm(kind="process", text="Refund", target="refund"))
    assert C.candidate(question, "demo", "retail") is None
    frame.terms.pop()
    frame.chosen = 0
    assert C.candidate(question, "demo", "retail") is None


def test_iso_month_is_not_a_claim_but_a_real_amount_still_is():
    from pramanyx.agent.report_checks import check_question_addressed
    question = "Compare sales for 2026-10 and 2026-11"
    assert not check_question_addressed(question, "Sales rose by $25.")
    assert check_question_addressed(question + ". Were sales $14?", "Sales rose by $25.")
