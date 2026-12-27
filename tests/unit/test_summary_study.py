from dataclasses import replace
from types import SimpleNamespace

from pramanyx.semantic.summary_study import SummaryTrial, assess


def test_summary_study_fails_closed():
    logical = dict(strategy="aggregate", contribution=dict(expression="SUM(amount)"))
    binding = dict(
        id="original", policy="reader", logical_plan=logical, cut=dict(grain="month")
    )
    plan = SimpleNamespace(explain=lambda: binding)
    trial = SummaryTrial("original", 100, 10, 2, 20, 4, True, True)

    def check(authorized=True, **changes):
        return assess(
            plan, replace(trial, **changes), now=110, max_age=10, authorized=authorized
        )

    assert check() == {"candidate": True, "net_ms": 12, "reasons": []}
    assert check(False) == {"candidate": False, "reasons": ["permission"]}
    assert not check(target_id="stale")["candidate"]
    assert not check(refreshed_at=99)["candidate"]
    assert not check(refreshed_at=120)["candidate"]
    assert not check(same_results=False)["candidate"]
    assert not check(refresh_ms=32)["candidate"]
    assert not check(reads_per_refresh=1)["candidate"]
    logical["contribution"]["expression"] = "COUNT(DISTINCT buyer)"
    assert not check()["candidate"]
    logical.update(
        strategy="fused",
        inputs=[
            dict(
                metric="a", strategy="aggregate", contribution=dict(expression="SUM(a)")
            ),
            dict(
                metric="b",
                strategy="aggregate",
                contribution=dict(expression="COUNT(*)"),
            ),
        ],
    )
    binding["measure"] = "MEASURE(a)/MEASURE(b)"
    assert check()["candidate"]
    assert not check(disjoint_orders=False)["candidate"]
    binding["cut"]["by"] = ["country"]
    assert not check()["candidate"]
