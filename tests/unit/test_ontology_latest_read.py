"""The ontology's shared read (`load_latest_ontology`) parses a cached graph once per write, not on every call
(2026-11-30: every call loaded EVERY cached graph to pick one — ~200 ms, many times per answer)."""
from pramanyx.ontology import store as S
from pramanyx.ontology.models import OntologyGraph


def _graph(conn: str, schema: str, fp: str) -> OntologyGraph:
    return OntologyGraph.model_validate({"connection_id": conn, "schema_name": schema, "schema_fingerprint": fp})


def test_the_newest_graph_is_parsed_once_per_write_and_each_caller_gets_its_own(monkeypatch):
    S._PARSED.clear()
    conn = "ont-latest-c1"
    S.save_ontology(conn, "shop", "fp1", _graph(conn, "shop", "fp1"))
    parsed: list = []
    real = S._graph_from
    monkeypatch.setattr(S, "_graph_from", lambda e, c: parsed.append(1) or real(e, c))
    monkeypatch.setattr(S, "overlay_human_overrides", lambda g, c, s: g)
    a = S.load_latest_ontology(conn, "shop")
    b = S.load_latest_ontology(conn, "shop")
    assert a is not None and b is not None and a is not b, "each caller gets its own copy"
    assert len(parsed) == 1, "parsed once while the row is unchanged"
    S.save_ontology(conn, "shop", "fp2", _graph(conn, "shop", "fp2"))
    newer = S.load_latest_ontology(conn, "shop")
    assert len(parsed) == 2 and newer.schema_fingerprint == "fp2", "a newer write is read"
    assert S.load_latest_ontology(conn, "nothing") is None
