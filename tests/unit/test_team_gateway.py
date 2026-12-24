import time

import httpx
import pytest

from pramanyx.evals.enterprise import provider as enterprise


@pytest.mark.parametrize("code,delay,calls", [(503, "1", 2), (503, "90", 1), (401, "1", 1), (429, "1", 1)])
def test_native_planning_only_retries_temporary_gateway_refusals(monkeypatch, code, delay, calls):
    binding = enterprise.Binding("chatgpt", "model")
    monkeypatch.setattr(enterprise, "configured_binding", lambda: binding)
    monkeypatch.setattr(enterprise.chatgpt_plan, "access_token", lambda: "test")
    sent = []

    def complete(*args):
        sent.append(args)
        if len(sent) == 1:
            httpx.Response(code, request=httpx.Request("POST", "https://example.invalid"),
                           headers={"retry-after": delay}).raise_for_status()
        return "done", {}

    monkeypatch.setattr(enterprise, "_complete", complete)
    args = (binding, "system", "prompt", {}, False, "coworker_team", time.monotonic())
    if calls == 2:
        assert enterprise._respond(*args) == ("done", {}, 1)
        assert sent[0] == sent[1]
    else:
        with pytest.raises(httpx.HTTPStatusError):
            enterprise._respond(*args)
    assert len(sent) == calls


def test_team_reading_schema_is_scoped_and_cannot_leak_between_requests():
    from pramanyx.agent import goal_team as team

    catalog = [{"id": "retail.orders"}, {"id": "retail.returns"}]
    plan = team.reading_schema(catalog, team.Plan)
    analyst = team.reading_schema(catalog, team.Specialist)
    other = team.reading_schema([{"id": "other.orders"}], team.Plan)

    def field(model):
        return model.model_json_schema()["$defs"]["Reading"]["properties"]["metric_id"]

    assert field(plan)["enum"] == ["retail.orders", "retail.returns"]
    assert field(analyst)["enum"] == [*field(plan)["enum"], ""]
    assert "retail" not in str(field(other))
    assert "enum" not in field(team.Plan)
