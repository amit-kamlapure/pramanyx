"""Busy jobs must not consume another worker's interval budget."""
import json
from contextlib import ExitStack

import pytest

from pramanyx.pipeline import fabric, fabric_refresh, runner


@pytest.mark.parametrize("field", [False, True], ids=["pipeline", "fabric"])
def test_tick_skips_locked_pages_and_still_bounds_work(tmp_path, monkeypatch, field):
    from pramanyx.automations import store

    monkeypatch.setenv("PRAMANYX_STATE_DIR", str(tmp_path))
    monkeypatch.delenv("PRAMANYX_DB_URL", raising=False)
    monkeypatch.setattr(store, "_DB_PATH", tmp_path / "automations.db")
    clock = fabric_refresh if field else runner
    monkeypatch.setattr(clock, "available", lambda: True)
    busy = runner.PER_TICK * 2
    names = [f"item-{i:03d}" for i in range(busy + runner.PER_TICK + 1)]
    # Exhausted claims avoid source reads. Their next tick must pause exactly
    # PER_TICK of them, leaving the other worker's reservations untouched.
    with fabric.journal() as db:
        for name in names:
            if field:
                db.execute("""INSERT INTO fabric_refresh(owner,object_id,token,generation,due,tries,config)
                            VALUES ('owner',?,'field',1,0,3,'')""", (name,))
            else:
                db.execute("INSERT INTO incremental_clock VALUES ('owner',?,1,0,3,?,NULL,'')",
                           (name, json.dumps({"retries": 2})))

    with ExitStack() as leases:
        for name in names[:busy]:
            assert leases.enter_context(runner.exclusive("owner", "fabric:" + name if field else name))
        clock.tick()
        with runner.store() as db:
            rows = db.execute("SELECT due FROM fabric_refresh ORDER BY object_id" if field else
                              "SELECT due FROM incremental_clock ORDER BY id").fetchall()
        assert [r[0] for r in rows] == [0] * busy + [None] * runner.PER_TICK + [0]
