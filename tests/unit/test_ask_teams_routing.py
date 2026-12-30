"""A complex query and a request for independent checks have different routes."""

from types import SimpleNamespace

import pytest

from pramanyx.agent import team_inference
from pramanyx.routers.ask_teams import qualifies

CATALOG = [
    {"id": "retail." + label.lower().replace(" ", "_"), "label": label, "fields": ["value"]}
    for label in ("Order freight", "Returned items", "Sales", "Net sales")
]


@pytest.mark.parametrize("question", [
    "Which three shipping countries have the highest total freight across all orders? "
    "Show each country, its freight total and the order count.",
    "Rank net sales by country last quarter",
    "Which category had the most returned items by month?",
    "Average order freight by region",
    "Show the highest number of orders by month",
    "Compare sales between May and June",
    "Show order freight for 2025",
    "Independently check an unknown measure",
])
def test_keep_one_query_on_the_normal_route(question):
    assert not qualifies(question, CATALOG)


@pytest.mark.parametrize("question", [
    "Show order freight and returned items",
    "Reconcile sales above 100 and below 50",
    "Show approved order freight by region",
    "Cross-check net sales independently",
    "Show sales under 10 and over 90",
])
def test_named_checks_use_the_bounded_team(question):
    assert qualifies(question, CATALOG)


def test_personal_inference_failure_has_actionable_guidance(monkeypatch):
    binding = SimpleNamespace(label="local", name="local", backend="local")
    monkeypatch.setattr(team_inference, "_binding", lambda: binding)

    def unavailable(*args, **kwargs):
        raise team_inference.provider.LocalInferenceError("Sign-in expired.")

    monkeypatch.setattr(team_inference.provider, "structured", unavailable)
    with pytest.raises(team_inference.TeamInferenceUnavailable, match="Sign-in expired.*CLI sign-in"):
        team_inference.ask("check", {}, dict, "local")


def scalar_plan():
    from pramanyx.agent import workflow

    scope = dict(connection="one", name="Sample", catalog=CATALOG)
    proposal = workflow.Plan(
        action="compare_values", clarification="",
        tasks=[workflow.Task(key=key, filters=[], dimension="", rank="all", limit=0, start="", end="")
               for key in ("s1m1", "s1m2")],
    )
    return scope, proposal


@pytest.mark.parametrize("second, unit, expected", [
    (20, "kg", "numbers match"), (21, "kg", "numbers differ"), (20, "g", "units differ"),
])
def test_comparison_uses_verified_readings(second, unit, expected):
    from pramanyx.agent import workflow

    scope, proposal = scalar_plan()
    workflow.validate(proposal, workflow.index([scope]), [scope])
    results = [dict(plan_id="first", value=20, unit="kg", tables=["a"]),
               dict(plan_id="next", value=second, unit=unit, tables=["b"])]
    title, rows, *_ = workflow.render(proposal, [scope], results)
    assert expected in title and len(rows) == 2
    with pytest.raises(workflow.Hold, match="same plan"):
        workflow.render(proposal, [scope], [results[0], results[0]])


def test_numeric_agreement_cannot_replace_a_cross_source_mapping():
    from pramanyx.agent import workflow

    scope, proposal = scalar_plan()
    scopes = [scope, dict(scope, connection="two")]
    proposal.tasks[1].key = "s2m1"
    with pytest.raises(workflow.Hold, match="one source"):
        workflow.validate(proposal, workflow.index(scopes), scopes)
    with pytest.raises(workflow.Hold):
        workflow.group_match.resolve("Match the totals for both sources", "", scopes)


def test_only_an_equivalent_explicit_registration_can_shadow_an_inferred_one():
    from pramanyx.agent.team_metrics import _unambiguous_metric
    from pramanyx.semantic.metrics import MetricDefinition

    legacy = MetricDefinition(name="quantity", label="Quantity", connection="sample",
                              status="approved", sql="SELECT COUNT(*) FROM sample.events")
    named = legacy.model_copy(update=dict(schema_name="sample", owner="Finance",
                                           quality_tests=["SELECT COUNT(*) > 0 FROM sample.events"]))
    assert _unambiguous_metric([legacy, named]) is named
    assert _unambiguous_metric([named, legacy]) is named
    assert _unambiguous_metric([named, named]) is None
    assert _unambiguous_metric([legacy, named, named]) is None
    for change in [dict(status="draft"), dict(connection="elsewhere"), dict(filters=["false"]),
                   dict(unit="days"), dict(sql="SELECT 1"), dict(schema_name="other")]:
        assert _unambiguous_metric([legacy, named.model_copy(update=change)]) is None
    restricted = legacy.model_copy(update={"wrong_usage_examples": ["Do not total quantities"]})
    assert _unambiguous_metric([restricted, named]) is None


@pytest.mark.parametrize("boundary", ["local", "expired", "explicit_off", "hosted", "identity", "network", "pinned"])
def test_signed_plan_scope(monkeypatch, boundary):
    t = team_inference
    monkeypatch.setattr(t, "allows", lambda _: False)
    monkeypatch.setattr(t, "allow_state", lambda _: {"set": boundary == "explicit_off"})
    monkeypatch.setattr(t, "current_org_id", lambda: "test")
    monkeypatch.setattr(t.org_config, "overlay_for", lambda _: {"backend": "other"} if boundary == "pinned" else {})
    monkeypatch.setattr(t, "hosted", lambda: boundary == "hosted")
    monkeypatch.setattr(t, "require_identity_enabled", lambda: boundary == "identity")
    monkeypatch.setattr(t, "bind_host", lambda: "0.0.0.0" if boundary == "network" else "127.0.0.1")
    monkeypatch.setattr(t.llm_provider, "active_backend", lambda: "chatgpt")
    monkeypatch.setattr(t.provider, "local_binding", lambda: pytest.fail("unexpected account switch"))
    plan = t.provider.Binding("chatgpt", "chosen")
    calls = []

    def configured():
        calls.append(True)
        return None if boundary == "expired" else plan

    monkeypatch.setattr(t.provider, "configured_binding", configured)
    assert t._binding() == (plan if boundary == "local" else None)
    assert bool(calls) == (boundary in ("local", "expired"))
    assert t.personal(plan.label)
    assert not t.personal("openai/chosen")


def test_no_join_stays_on_one_connection():
    from pramanyx.agent.group_match import requested

    assert not requested("Across all groups, with no group filter or platform join, group orders by platform")
    assert not requested("Count orders without joining anything")
    assert requested("No platform join. Join Sales and Refunds by calendar month")
    assert requested("Without joining rows, compare on A.region = B.region")


def test_join_cardinality_questions_stay_in_one_resolved_scope():
    from pramanyx.agent import group_match

    question = "Would a direct join to parts inflate the repair cost?"
    scopes = [{"name": "Maintenance", "catalog": []}]
    assert group_match.resolve(question, "", scopes) is None
    for extra in (" Match fields.", " Join A and B.", " On A.id = B.id.", " Across two sources."):
        with pytest.raises(group_match.Hold):
            group_match.resolve(question + extra, "", scopes)
    with pytest.raises(group_match.Hold):
        group_match.resolve(question, "", [*scopes, {"name": "Parts", "catalog": []}])
