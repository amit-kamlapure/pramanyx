from types import SimpleNamespace
from pramanyx.kernel.ledger import Ledger
from pramanyx.org.context import current_org_id
from pramanyx.connectors.api.gsheets import GoogleSheetsConnector
from pramanyx.connectors.warehouse.bigquery import BigQueryConnection


def test_success_scoped_and_unchanged_on_failure():
    db = Ledger.default()
    for conn_id, ok in [("a", True), ("b", True), ("a", False)]:
        db.emit("connection.checked", {"ok": ok}, conn_id=conn_id)
    success = db.events(kind="connection.checked", conn_id="a")[1]["at"]
    assert db.last_connection_checks(current_org_id(), {"a"}) == {"a": success}
    assert not db.last_connection_checks("unrelated", {"a"})


def test_partial_sheet():
    table = SimpleNamespace(
        _load_errors=["unreadable"],
        _snapshot=1700000000000000000,
        get_schema=lambda: "id INT",
    )
    assert not GoogleSheetsConnector.readiness_check(table)[0]
    table._load_errors = []
    assert "2023" in GoogleSheetsConnector.readiness_check(table)[1]


def test_empty_dataset():
    db = SimpleNamespace(
        _project="p",
        _dataset="d",
        _client=SimpleNamespace(list_tables=lambda *a, **k: []),
    )
    assert not BigQueryConnection.readiness_check(db)[0]


def test_local_embedder_matches_chat_endpoint(monkeypatch):
    from pramanyx.semantic import embedder

    monkeypatch.setenv("PRAMANYX_EMBED_BACKEND", "ollama")
    for suffix in ("", "/", "/v1", "/v1/"):
        monkeypatch.setenv("OLLAMA_BASE_URL", "http://localhost:11434" + suffix)
        assert embedder.endpoint() == ("http://localhost:11434/v1", "")
