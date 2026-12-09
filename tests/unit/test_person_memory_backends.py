"""Audit R10b (2026-12-09), a trial: the coworker's memory of a person, kept by the platform or — an organisation's
choice, off by default — by Hindsight, one bank per person. The same doors either way (`/me/memories`, the Memory
page's `/me/feedback`, forget one, forget everything, the preferences read into each question); on, Hindsight REPLACES
the platform's store for memories; and nothing from a governed store (metrics, corrections, meanings, the ledger's
shared readings, the ontology) is ever passed to it.

The service is answered here by a fake at the backend's one seam (`HindsightMemory._send`), which records every call.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from fastapi import HTTPException

from pramanyx.memory import person as P
from pramanyx.org.context import reset_user_id, set_user_id
from pramanyx.orgsettings.store import load_org_settings, save_org_settings
from pramanyx.semantic import ambiguity_ledger as L

REPO = Path(__file__).resolve().parents[2]


class FakeHindsight:
    """Hindsight's HTTP API as far as the backend uses it, in memory; every call recorded."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, object]] = []
        self.banks: dict[str, dict] = {}
        self.down = False

    def send(self, _self, method, path, *, json=None, params=None, timeout_s=None):  # noqa: A002 — the seam's names
        if self.down:
            raise P.MemoryUnavailable("the memory service at http://fake did not answer (ConnectError)")
        self.calls.append((method, path, json))
        m = re.match(r"^/v1/default/banks/([^/]+)(/.*)?$", path)
        bank, rest = m.group(1), (m.group(2) or "")
        b = self.banks.get(bank)
        if method == "PUT" and not rest:
            self.banks.setdefault(bank, {"docs": {}, "model": None})
            return 200, {}
        if method == "DELETE" and not rest:
            return (200, {}) if self.banks.pop(bank, None) is not None else (404, {"detail": "no bank"})
        if b is None:
            return 404, {"detail": "Bank not found"}
        if rest == "/mental-models/preferences" and method == "GET":
            if b["model"] is None:
                return 404, {}
            return 200, {"id": "preferences", "content": b["model"]}
        if rest == "/mental-models" and method == "POST":
            b["model"] = ""
            return 200, {"mental_model_id": "preferences", "operation_id": "op"}
        if rest == "/documents" and method == "GET":
            return 200, {"items": [{"id": k, "created_at": v["at"], "document_metadata": v["meta"]}
                                   for k, v in b["docs"].items()]}
        if rest == "/memories" and method == "POST":
            for it in json["items"]:
                b["docs"][it["document_id"]] = {"at": it["timestamp"], "meta": it["metadata"], "text": it["content"]}
            return 200, {"success": True}
        if rest.startswith("/documents/") and method == "DELETE":
            return (200, {}) if b["docs"].pop(rest.split("/")[-1], None) else (404, {})
        if rest == "/memories/recall" and method == "POST":
            words = set(json["query"].lower().split())
            hits = sorted(b["docs"].items(), key=lambda kv: -len(words & set(kv[1]["text"].lower().split())))
            return 200, {"results": [{"id": f"u-{k}", "text": v["text"], "document_id": k} for k, v in hits]}
        raise AssertionError(f"the fake does not answer {method} {path}")

    def sent_text(self) -> str:
        return json.dumps(self.calls, default=str)


@pytest.fixture()
def as_person():
    tokens = []

    def be(who: str) -> None:
        tokens.append(set_user_id(who))
    yield be
    for t in reversed(tokens):
        reset_user_id(t)


@pytest.fixture()
def service(monkeypatch):
    fake = FakeHindsight()
    monkeypatch.setattr(P.HindsightMemory, "_send", lambda self, *a, **k: fake.send(self, *a, **k))
    before = load_org_settings()
    yield fake
    save_org_settings(before)


def _choose(on: bool | None) -> None:
    save_org_settings(load_org_settings().model_copy(update={P.SETTING: on}))


def test_off_by_default_the_platform_keeps_memories_and_nothing_reaches_the_service(service, as_person):
    from pramanyx.agent.grounding import person_memory
    from pramanyx.routers import learning as R
    assert isinstance(P.backend(), P.LedgerMemory)
    as_person("ana@r10b.test")
    kept = R.remember(R.RememberIn(text="Always show revenue in EUR with no decimals"))
    assert kept["kept_by"] == "platform" and not kept["id"].startswith("mem-")
    assert [m.resolved_reading for m in L.memories_of("ana@r10b.test")] == ["Always show revenue in EUR with no decimals"]
    assert "- Always show revenue in EUR with no decimals" in person_memory()
    assert R.my_memories()["kept_by"] == "platform"
    assert service.calls == []


def test_on_hindsight_replaces_the_platforms_store_one_bank_per_person(service, as_person):
    from pramanyx.agent.grounding import person_memory
    from pramanyx.routers import learning as R
    _choose(True)
    assert isinstance(P.backend(), P.HindsightMemory)
    as_person("bo@r10b.test")
    kept = R.remember(R.RememberIn(text="Always show revenue in EUR with no decimals"))
    assert kept["kept_by"] == "hindsight" and kept["id"].startswith("mem-")
    assert L.memories_of("bo@r10b.test") == []                      # one store: the ledger is not written
    assert set(service.banks) == {"pramanyx-bo@r10b.test"}
    assert [m["text"] for m in R.my_memories()["memories"]] == ["Always show revenue in EUR with no decimals"]
    # Before the service has written its preferences model, the remembered sentence itself is read — said as such.
    block = person_memory()
    assert "- Always show revenue in EUR with no decimals" in block and "not written yet" in block
    # Once written, the model is read: one GET, no write, no model call asked of the service.
    service.banks["pramanyx-bo@r10b.test"]["model"] = "- Revenue in EUR, no decimals"
    n = len(service.calls)
    block = person_memory()
    assert "- Revenue in EUR, no decimals" in block and "the preferences Hindsight keeps for them" in block
    assert [(m, p) for m, p, _ in service.calls[n:]] == [
        ("GET", "/v1/default/banks/pramanyx-bo@r10b.test/mental-models/preferences")]
    # Another person's bank is not theirs.
    as_person("cy@r10b.test")
    assert R.my_memories()["memories"] == [] and person_memory() == ""
    with pytest.raises(HTTPException) as e:
        R.forget(kept["id"])
    assert e.value.status_code == 404


def test_a_replaced_value_is_erased_from_the_bank_and_the_door_says_so(service, as_person):
    from pramanyx.routers import learning as R
    _choose(True)
    as_person("dee@r10b.test")
    eur = R.remember(R.RememberIn(text="Show figures in EUR"))
    usd = R.remember(R.RememberIn(text="Show figures in USD", replaces=eur["id"]))
    assert usd["replaced"]["id"] == eur["id"] and "keeps no replaced memory" in usd["replaced"]["why"]
    assert [m["text"] for m in R.my_memories()["memories"]] == ["Show figures in USD"]
    assert "EUR" not in json.dumps(R.my_memories(about="currency figures"))
    assert "keeps no replaced memory" in R.my_memories(history=True)["replaced_note"]
    with pytest.raises(HTTPException) as e:                              # replacing what is gone keeps nothing
        R.remember(R.RememberIn(text="Show figures in GBP", replaces=eur["id"]))
    assert e.value.status_code == 404


def test_forget_everything_deletes_the_bank_and_the_platforms_rows_and_checks(service, as_person):
    from pramanyx.routers import learning as R
    _choose(True)
    as_person("eve@r10b.test")
    R.remember(R.RememberIn(text="Bars largest first"))
    from pramanyx.org.context import current_org_id
    L.save_resolution(L.AmbiguityResolution(connection_id="conn-x", org_id=current_org_id() or "", dim_kind="AmbiIntent",
                                            dim_facet=L.MEANING,
                                            subject="revenue", resolved_reading="net revenue", resolution_source="user",
                                            person="eve@r10b.test", evidence="test"))
    ask = R.forget_everything_confirm()
    assert ask["will_forget"]["memories"] == 1
    gone = R.forget_everything(confirm=ask["confirm"])
    assert gone["left"] == 0 and gone["memory_service"] == {"bank": "pramanyx-eve@r10b.test", "deleted": True,
                                                             "memories": 1}
    assert service.banks == {}
    assert [r for r in L.list_resolutions("", include_superseded=True) if r.person == "eve@r10b.test"] == []


def test_switched_off_later_forget_everything_still_empties_the_bank(service, as_person):
    from pramanyx.routers import learning as R
    _choose(True)
    as_person("fay@r10b.test")
    R.remember(R.RememberIn(text="Weeks start on Monday"))
    _choose(False)
    assert isinstance(P.backend(), P.LedgerMemory)
    gone = R.forget_everything(confirm=R.forget_everything_confirm()["confirm"])
    assert gone["memory_service"]["deleted"] is True and service.banks == {}


def test_forget_one_and_withdraw_erase_and_say_it(service, as_person):
    from pramanyx.routers import learning as R
    _choose(True)
    as_person("gil@r10b.test")
    a = R.remember(R.RememberIn(text="I look after the North region"))
    b = R.remember(R.RememberIn(text="Charts as bars"))
    R.forget(a["id"])
    out = R.withdraw_my_memory(b["id"])
    assert out["erased"] is True and "keeps no withdrawn memory" in out["said"]
    assert R.my_memories()["memories"] == []
    fb = R.my_feedback()
    assert fb["memories_kept_by"] == "hindsight" and fb["memories"] == []


def test_a_service_that_does_not_answer_is_said_never_shown_as_nothing(service, as_person):
    from pramanyx.agent.grounding import person_memory
    from pramanyx.routers import learning as R
    _choose(True)
    as_person("hal@r10b.test")
    service.down = True
    with pytest.raises(HTTPException) as e:
        R.remember(R.RememberIn(text="Euros please"))
    assert e.value.status_code == 503 and "did not answer" in e.value.detail
    with pytest.raises(HTTPException) as e:
        R.my_memories()
    assert e.value.status_code == 503
    assert "could not be read" in person_memory()


def test_the_routes_as_the_coworker_calls_them(service, as_person):
    """The bodies the MCP client sends (`mcp/client.py`): remember with and without `replaces`, list with `about`."""
    from fastapi.testclient import TestClient

    from pramanyx.api import app
    _choose(True)
    as_person("ivy@r10b.test")
    http = TestClient(app)
    r = http.post("/me/memories", json={"text": "Always show revenue in EUR with no decimals"})
    assert r.status_code == 201, r.text
    got = http.get("/me/memories", params={"about": "revenue currency"}).json()
    assert got["kept_by"] == "hindsight"


# ── governed stores never reach the memory service ──────────────────────────────────────────────────────────────


def test_nothing_from_a_governed_store_is_passed_to_the_backend(service, as_person):
    """Metric definitions, corrections, the meanings a person picked, the ledger's shared readings and the ontology are
    the platform's own, with provenance; Hindsight's facts are model-authored. Seed each with a word found nowhere
    else, use every door of the memory with the service ON, and read back every call the service received."""
    from pramanyx.agent.grounding import person_memory
    from pramanyx.routers import learning as R
    governed = {
        "meaning": "ZORBLAX-MEANING", "correction": "QUIBBLE-CORRECTION", "shared": "FROBNITZ-SHARED",
    }
    # the ledger's shared reading, a reviewer's correction, and the person's own meaning for a word
    L.save_resolution(L.AmbiguityResolution(connection_id="conn-g", dim_kind="AmbiIntent", dim_facet="grain",
                                            subject="orders", resolved_reading=governed["shared"],
                                            resolution_source="user", evidence="test"))
    L.crystallize_verdict("conn-g", "orders by week", note=governed["correction"])
    L.save_resolution(L.AmbiguityResolution(connection_id="conn-g", dim_kind="AmbiIntent", dim_facet=L.MEANING,
                                            subject="revenue", resolved_reading=governed["meaning"],
                                            resolution_source="user", person="jo@r10b.test", evidence="test"))
    _choose(True)
    as_person("jo@r10b.test")
    a = R.remember(R.RememberIn(text="Show revenue in EUR"))
    R.remember(R.RememberIn(text="Show revenue in USD", replaces=a["id"]))
    R.my_memories(about="revenue")
    R.my_memories(history=True)
    R.my_feedback()
    person_memory()
    R.forget_everything(confirm=R.forget_everything_confirm()["confirm"])
    sent = service.sent_text()
    assert "Show revenue in USD" in sent                                 # the person's sentence went, as asked
    for what, word in governed.items():
        assert word not in sent, f"the {what} store reached the memory service"
    # Only the person's sentence is ever a body the service extracts from.
    retained = [it["content"] for m, p, j in service.calls if p.endswith("/memories") and m == "POST"
                for it in j["items"]]
    assert retained == ["Show revenue in EUR", "Show revenue in USD"]


def test_only_the_person_memory_doors_reach_the_backend():
    """Structural: the backend is imported by the memory doors (`routers/learning.py`) and the question's context
    (`agent/grounding.py`) alone — no metric, ontology, verdict or ledger module may hand it anything."""
    importers = sorted(str(p.relative_to(REPO)) for p in (REPO / "pramanyx").rglob("*.py")
                       if p.name != "person.py" and re.search(r"pramanyx\.memory\.person|memory import person",
                                                              p.read_text(encoding="utf-8")))
    assert importers == ["pramanyx/agent/grounding.py", "pramanyx/routers/learning.py"]
    # and the backend's module reads no governed store of its own accord
    src = (REPO / "pramanyx/memory/person.py").read_text(encoding="utf-8")
    for store in ("semantic.metrics", "ontology", "feedback", "verdict", "glossary", "list_resolutions",
                  "retrieve_resolutions"):
        assert store not in src.split("class HindsightMemory", 1)[1], store


def test_bank_ids_are_safe_and_one_per_person():
    assert P.bank_of("Ana@Example.com") == "pramanyx-ana@example.com"
    assert P.bank_of("a/b c", "org 1") == "pramanyx-org-1-a-b-c"
    assert P.bank_of("") == "pramanyx-install"
