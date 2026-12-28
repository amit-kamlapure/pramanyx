from contextlib import nullcontext
from datetime import datetime, timezone
from functools import partial
from types import SimpleNamespace

from pramanyx.automations import operational


def test_stopped_pipeline_resolves_to_its_owner_and_checkpoint(monkeypatch):
    from pramanyx.pipeline import incremental
    from pramanyx.record import needs_you_pages

    # Compare the two incident reads at the same instant, one second after the check.
    now = datetime.fromtimestamp(124, timezone.utc)
    monkeypatch.setattr(needs_you_pages, "waited_ms", partial(needs_you_pages.waited_ms, now=now))
    scope = SimpleNamespace(connections={"w1": "Source"})
    monkeypatch.setattr(incremental, "_owner", lambda req, cid: req + cid)
    monkeypatch.setattr(incremental, "_store", lambda: nullcontext("db"))
    monkeypatch.setattr(incremental, "pipelines", lambda cid, owner: [
        {"id": "a1", "cursor": 0, "batches": 1, "name": "Import", "status": "Stopped"}])
    clock = dict(generation=1, enabled=False, minutes=5, error="capacity", checked=123)
    def status(db, owner, key):
        assert (db, owner, key) == ("db", "alexw1", "a1")
        return clock

    monkeypatch.setattr(incremental.runner, "status", status)
    def inventory(req, scope):
        return [dict(item, connection_name="Source") for item in operational._pipelines(req, scope)], []
    monkeypatch.setattr(operational, "inventory", inventory)
    item = inventory("alex", scope)[0][0]
    assert "checkpoint 0" in item["last_status"]
    assert "pipeline=a1" in item["edit"]
    task, = operational.incidents("alex", scope)
    assert task["waiting_ms"] == 1000
    assert "id=a1" in task["resolve"]["href"]
    assert operational.incidents("alex", scope) == [task]
    clock.update(enabled=True, error="", checked=124)
    assert operational.incidents("alex", scope) == []
