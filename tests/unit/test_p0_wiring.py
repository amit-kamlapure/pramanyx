"""Production confidence regressions for scoped records and governed counts."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from pramanyx.kernel.ledger import ClaimExpired, Ledger
from pramanyx.org.context import using_org
from pramanyx.semantic.enforcement import check_metric_enforcement
from pramanyx.semantic.metrics import MetricDefinition


@pytest.mark.parametrize("clause,used", [
    ("", False), (" WHERE status = 'Returned'", True),
    (" AS t WHERE t.status = 'Returned' AND t.id > 0", True),
    (" WHERE status <> 'Returned'", False), (" WHERE status = 'returned'", False),
    (" WHERE status = 'Returned' OR TRUE", False), (" /* WHERE status = 'Returned' */", False),
    (" WHERE EXISTS (SELECT 1 FROM other WHERE status='Returned')", False),
    (" JOIN users ON users.id=items.user_id WHERE status='Returned'", False),
    ("; SELECT * FROM retail.items WHERE status='Returned'", False),
])
def test_inline_metric_is_bound_to_its_source_and_filter(clause, used):
    query = "SELECT COUNT(*) AS returned_items FROM retail.items"
    metric = MetricDefinition(name="returned_items", label="Returned items", status="approved",
                              sql=query + " WHERE status = 'Returned'")

    def credited(sql):
        return check_metric_enforcement("Use the approved returned_items metric", sql, [metric])[0]["status"] == "used"

    assert credited(query + clause) is used
    assert not credited(query.replace("retail.", "other.") + clause)


def test_ledger_isolates_identical_names_and_version_history(tmp_path):
    ledger = Ledger(tmp_path / "test.db")
    barrier = Barrier(2)

    def writer(org):
        with using_org(org):
            ids = []
            for i in range(25):
                barrier.wait(timeout=10)
                ids.append(ledger.artifact_write("example", "same", {"tenant": org},
                                                 lineage=[("source", org, "")]))
                assert ledger.artifact_latest("same")["id"] == ids[-1]
                assert ledger.receipt("same")["artifact"]["version"] == i + 1
            return ids

    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = pool.map(writer, ["a", "b"])
    for org, own, other in [("a", a, b), ("b", b, a)]:
        with using_org(org):
            assert [a["id"] for a in ledger.artifact_versions("same")] == own[::-1]
            assert ledger.artifact_by_id(other[-1]) is None
            assert ledger.receipt_by_id(other[-1]) is None
            assert {r[0] for r in ledger.lineage_of_many(own + other)} == set(own)
            assert ledger.receipt("same")["artifact"]["superseded_by"] is None


def test_expired_worker_cannot_overwrite_recovered_reply(tmp_path):
    ledger = Ledger(tmp_path / "test.db")
    assert ledger.try_claim("ask", "old", -1)
    assert ledger.try_claim("ask", "new", 20)
    ledger.artifact_write("test", "answer", {}, claim=("ask", "new"))
    with pytest.raises(ClaimExpired):
        ledger.artifact_write("test", "answer", {}, claim=("ask", "old"))
    assert len(ledger.artifact_versions("answer")) == 1
