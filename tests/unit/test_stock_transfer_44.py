"""#44. Private preview and simulated approval only. The fake records receipts, never inventory."""

from contextlib import closing
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException, Request

from pramanyx.pipeline import fabric, stock_transfer as stock
from pramanyx.routers import fabric as api


@pytest.fixture
def scenario(tmp_path, monkeypatch):
    private_key = Fernet.generate_key().decode()
    monkeypatch.setenv("PRAMANYX_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("PRAMANYX_SECRET_KEY", private_key)
    monkeypatch.setattr(api, "caller", lambda: "synthetic")
    monkeypatch.setattr(api.fabric_refresh, "available", lambda: False)
    request = Request({"type": "http", "headers": []})
    owner = "private-test-44"
    created = api.change("new", api.Change(op="create", revision=0, name="Synthetic"), request, owner)
    key = created["id"]
    move = stock.StockMove(origin="W", destination="S", units=10)
    store = dict(id="S", kind="Store", sku="P", unit="box", balance=3, eligible=True,
                 unit_cost="0", currency="USD", promises=[dict(id="C", units=9)])
    depot = dict(store, id="W", kind="Warehouse", replenishes="S", balance=25,
                 unit_cost="2.35", promises=[dict(id="A", units=12), dict(id="B", units=10)])

    def history():
        return fabric.history(owner, key)

    def change(op, **args):
        body = api.Change(op=op, revision=len(history()), **args)
        return api.change(key, body, request, owner)

    def preview():
        return api.transfer_preview(key, move, request, owner)

    def pin(result):
        return change("pin_transfer", transfer=move, preview_token=result["preview_token"])

    change("stock_location", location=store)
    change("stock_location", location=depot)
    with closing(sqlite3.connect(tmp_path / "fake.db")) as db:
        db.execute("CREATE TABLE fake_receipts (ticket INTEGER PRIMARY KEY, evidence TEXT UNIQUE NOT NULL)")

    def tickets():
        with closing(sqlite3.connect(tmp_path / "fake.db")) as db:
            return db.execute("SELECT ticket, evidence FROM fake_receipts").fetchall()

    return SimpleNamespace(owner=owner, key=key, history=history, change=change, move=move,
                           preview=preview, pin=pin, store=store, depot=depot, tickets=tickets,
                           private_key=private_key, root=tmp_path)


def test_preview_is_detached_and_pin_only_saves_history(scenario, monkeypatch):
    c = scenario
    before = c.history()
    original = deepcopy(before)
    with monkeypatch.context() as patch:
        patch.setattr(fabric, "insert", lambda *a, **kw: pytest.fail("Preview wrote a receipt"))
        first = c.preview()
        assert first == c.preview()
    assert c.history() == original and c.tickets() == []
    assert not stock.simulation_approval_current(c.owner, c.key, before, first["preview_token"])
    result = stock.preview(before, {}, c.move)
    assert result == first["scenario"]
    result["origin"]["location"]["promises"][0]["units"] = 99
    result["destination"]["location"]["promises"].clear()
    assert before == original
    view = c.pin(first)
    assert view["approval"] is None and not view["background"]
    assert [loc["balance"] for loc in view["stock"]] == [3, 25]
    assert c.history()[:-1] == original and len(view["transfers"]) == 1
    assert not stock.simulation_approval_current(c.owner, c.key, c.history(), None)
    assert not stock.simulation_approval_current(c.owner, c.key, c.history(), first["preview_token"])
    assert c.tickets() == []


def _mock_approval(c):
    # The harness explicitly selects the saved evidence for this simulation.
    # Neither preview nor pin records an approval in the product.
    pin = c.pin(c.preview())["transfers"][-1]
    return stock.simulation_receipt_id(c.owner, c.key, pin)


@pytest.mark.parametrize("side", ["store", "depot"])
def test_balance_change_and_restoration_require_new_review(scenario, side):
    c = scenario
    selected = _mock_approval(c)

    def current():
        return stock.simulation_approval_current(c.owner, c.key, c.history(), selected)

    assert current()
    assert not stock.simulation_approval_current("other", c.key, c.history(), selected)
    assert not stock.simulation_approval_current(c.owner, "other", c.history(), selected)
    previous = c.preview()
    location = getattr(c, side)
    c.change("stock_location", location=dict(location, balance=location["balance"] + 1))
    assert not current()
    with pytest.raises(HTTPException, match="Preview"):
        c.pin(previous)
    c.change("stock_location", location=location)
    assert not current()
    replacement = _mock_approval(c)
    assert not current() and stock.simulation_approval_current(c.owner, c.key, c.history(), replacement)
    c.change("withdraw")
    assert not stock.simulation_approval_current(c.owner, c.key, c.history(), replacement)
    assert c.tickets() == []


def test_linked_balance_recomputed_even_without_new_revision(scenario):
    c = scenario
    events = c.history()
    events[-1]["location"].update(balance=None, balance_field="on_hand")
    now = datetime.now(timezone.utc)
    events.extend([
        dict(kind="Observed", revision=4, source={"record": "stock"}, field="on_hand",
             token="synthetic", value="25", received=now.isoformat()),
        dict(kind="Relationship", revision=5, record="stock", relation="Same object", reason="synthetic"),
    ])
    result = stock.preview(events, fabric.project(events)["fields"], c.move)
    events.append(dict(kind="Transfer preview", revision=6, scenario=result))
    selected = stock.simulation_receipt_id(c.owner, c.key, events[-1])

    def current():
        return stock.simulation_approval_current(c.owner, c.key, events, selected)

    assert current()
    # Controlled in-memory fault injection, never edit a stored receipt.
    for value in ("24", "9", None, "1.5"):
        events[3]["value"] = value
        assert not current()
    events[3].update(value="25", received=(now - timedelta(days=2)).isoformat())
    assert not current()


def _attempt(c, selected, *, lose_reply=False):
    # Every attempt reopens the disposable encrypted history in a fresh interpreter.
    env = dict(HOME=str(c.root), TMPDIR=str(c.root), PYTHONNOUSERSITE="1",
               PYTHONPATH=str(Path(__file__).resolve().parents[2]), PRAMANYX_SKIP_DOTENV="1",
               PRAMANYX_DISABLE_SCHEDULERS="1", PRAMANYX_EMBED_BACKEND="disabled",
               PRAMANYX_STATE_DIR=str(c.root), PRAMANYX_SECRET_KEY=c.private_key)
    return subprocess.run([sys.executable, "-B", "-c", """
import json, os, sqlite3, sys
def offline(event, args):
    if event in ("socket.connect", "socket.bind", "socket.sendto", "socket.getaddrinfo",
                 "subprocess.Popen", "os.system"):
        raise PermissionError("Private simulation")
sys.addaudithook(offline)
from pramanyx.pipeline import fabric, stock_transfer
owner, key, selected, lose_reply = json.load(sys.stdin)
events = fabric.history(owner, key)
if not stock_transfer.simulation_approval_current(owner, key, events, selected):
    sys.exit(44)
with sqlite3.connect("file:fake.db?mode=rw", uri=True) as db:
    db.execute("INSERT INTO fake_receipts(evidence) VALUES (?) ON CONFLICT(evidence) DO NOTHING", (selected,))
    ticket, = db.execute("SELECT ticket FROM fake_receipts WHERE evidence=?", (selected,)).fetchone()
if lose_reply:
    os._exit(45)
print(ticket)
"""], cwd=c.root, env=env, text=True, input=json.dumps([c.owner, c.key, selected, lose_reply]),
                          capture_output=True, timeout=30)


def test_lost_reply_restart_reuses_fake_ticket_and_rechecks_balance(scenario):
    c = scenario
    selected = _mock_approval(c)
    before = c.history()
    assert c.tickets() == []
    lost = _attempt(c, selected, lose_reply=True)
    assert lost.returncode == 45 and not lost.stdout, lost.stderr
    assert c.tickets() == [(1, selected)]
    retry = _attempt(c, selected)
    assert retry.returncode == 0 and retry.stdout.strip() == "1", retry.stderr
    assert c.tickets() == [(1, selected)] and c.history() == before
    c.change("stock_location", location=dict(c.depot, balance=24))
    stale = _attempt(c, selected)
    assert stale.returncode == 44 and not stale.stdout, stale.stderr
    assert c.tickets() == [(1, selected)]


def test_changed_receiving_balance_blocks_first_fake_ticket(scenario):
    c = scenario
    selected = _mock_approval(c)
    c.change("stock_location", location=dict(c.store, balance=4))
    stale = _attempt(c, selected)
    assert stale.returncode == 44 and not stale.stdout, stale.stderr
    assert c.tickets() == []
