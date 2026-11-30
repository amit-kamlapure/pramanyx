"""The filter guard reads a real table column's values once in a while, not on every question (2026-11-30: a warehouse
round trip of ~1 s before every quick answer that filters, asked again at every door in turn)."""
import duckdb

from pramanyx.db.connection import DuckDBConnection
from pramanyx.sql.join_guard import filter_domain_check


def _conn():
    from pathlib import Path
    c = DuckDBConnection.__new__(DuckDBConnection)
    c._path, c._conn, c._schema_name = Path(":memory:"), duckdb.connect(":memory:"), None
    c._connection_id = "domain-cache"
    c._conn.execute("CREATE TABLE orders (id INT, status VARCHAR)")
    c._conn.execute("INSERT INTO orders VALUES (1, 'Complete'), (2, 'Cancelled')")
    return c


def test_a_columns_values_are_probed_once_and_a_typo_is_still_caught():
    conn = _conn()
    probes: list = []
    real = conn.execute
    conn.execute = lambda label, *a, **k: (probes.append(label) if label == "__filter_domain_probe__" else None) or real(label, *a, **k)
    first = filter_domain_check(conn, "SELECT COUNT(*) FROM orders WHERE status = 'Complete'")
    again = filter_domain_check(conn, "SELECT COUNT(*) FROM orders WHERE status = 'Cancelled'")
    typo = filter_domain_check(conn, "SELECT COUNT(*) FROM orders WHERE status = 'complete'")
    assert probes == ["__filter_domain_probe__"], "the column's values were read once"
    assert not first.findings and not again.findings
    assert typo.findings and typo.findings[0].suggestion == "Complete", "the held values still catch a near miss"
