"""Isolated arithmetic and refusal tests for the commercial rehearsal."""

import json
from itertools import product
import pytest
from scripts import audit_value_trial, render_value_trial, value_trial as trial


@pytest.fixture
def release(tmp_path, monkeypatch):
    root = tmp_path / "Competitive-roadmap" / "C7"
    root.mkdir(parents=True)
    ref = tmp_path / "Roadmap-evidence/phase-0/reference"
    (ref / "private").mkdir(parents=True)
    tmp_path = root
    cases = [
        dict(
            id=str(i),
            role="finance" if i else "unauthorized",
            as_of="2024-03-15",
            question="Report the gross sales in February 2024",
        )
        for i in range(54)
    ]
    answers = [
        dict(id=str(i), outcome="answer" if i else "refuse", value=i if i else None)
        for i in range(54)
    ]
    for name, data in (
        ("orders.csv", []),
        ("definitions.md", []),
        ("cases.json", cases),
        ("private/expected.json", answers),
    ):
        trial.document(ref / name, data)
    hashes = {
        name: trial.sha(ref / name)
        for name in (
            "orders.csv",
            "definitions.md",
            "cases.json",
            "private/expected.json",
        )
    }
    trial.document(ref / "LOCK.json", dict(version="orders-v1", sha256=hashes))
    runner = trial._runner()
    runner["LOCK"] = runner["inputs"].__globals__["LOCK"] = trial.sha(ref / "LOCK.json")
    monkeypatch.setattr(trial, "_runner", lambda: runner)
    (tmp_path / "orders").mkdir()
    (tmp_path / "upgrade7").mkdir()
    archive = tmp_path / "retail-pilot.zip"
    archive.write_bytes(b"fake release")
    trial.document(tmp_path / "pilot2.installed", {"sha256": trial.sha(archive)})
    trail = tmp_path / "orders/history.jsonl"
    runner_sha = trial.sha(trial.Path(trial.__file__).with_name("benchmark_retail.py"))
    trial.document(
        tmp_path / "build.json",
        dict(
            files={"scripts/benchmark_retail.py": runner_sha}, commit="test", web="web"
        ),
    )
    trial.document(
        tmp_path / "orders/manifest.json",
        dict(
            build="test",
            web="web",
            cases=cases,
            reference=runner["LOCK"],
            runner_sha256=runner_sha,
            input_hashes=hashes,
            version="orders-v1",
            mode="deterministic SQL only",
            timezone="UTC calendar dates",
            currency="USD integer cents, no rounding",
        ),
    )
    rows = []
    for i, c, e, p in product(
        range(54), runner["CYCLES"], runner["ENGINES"], runner["PATHS"]
    ):
        rows.append(
            dict(
                **answers[i],
                role=cases[i]["role"],
                cycle=c,
                engine=e,
                path=p,
                sql=runner["query"](cases[i], direct=p == "direct"),
                attempt=1,
                status=200,
                cached=False,
                position=i + 1,
                execution_ms=1,
                transfer_ms=1,
                display_ms=1,
                queue_ms=1,
                access_ms=1,
                elapsed_ms=5,
                wall_ms=10,
            )
        )
    trail.write_text("".join(json.dumps(r) + "\n" for r in rows))
    stats = runner["summarize"](
        rows, {r["id"]: r for r in answers}, {r["id"]: r for r in cases}
    )
    trial.document(
        tmp_path / "orders/summary.json", dict(stats, sha256=trial.sha(trail))
    )
    trial.document(
        tmp_path / "upgrade7/results.json",
        dict(
            lost_case_changes=0,
            receipts=list("abcd"),
            case_history_verified=["restart", "rollback", "upgrade"],
            readings=[
                dict(
                    net_sales=n,
                    gross_sales=max(n, 12000),
                    posted_refunds=max(12000 - n, 0),
                )
                for n in [15000, 12000, 9000, 9000]
            ],
        ),
    )
    return tmp_path


@pytest.fixture
def sample(release):
    folder = release / "trial"
    pin = trial.lock(folder, release)
    trial.simulate(folder, pin)
    return folder, pin


def replace(path, old, new):
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new, 1))


def test_negative_headroom_and_cash(sample):
    folder, pin = sample
    result = trial.score(*sample)
    trial.document(folder / "results.json", result)
    audit_value_trial.audit(folder)
    base, p, r = (result["scenarios"][s] for s in trial.SCENARIOS)
    assert base["outcome_cents"] == "39566.67"
    assert p["net_cents"] == "15750.00" and p["time_saved_minutes"] == 200
    assert p["cash_after_fee_cents"] == "-5000.00"
    assert p["failed_attempt_cents"] == 1900 and p["unallocated_cents"] == 900
    assert p["known_cents"]["committed"] == 30000
    assert r["headroom_cents"] == "-25750.00" and r["case_passes"] is False
    assert "-$357.50" in render_value_trial.render(*sample)
    with pytest.raises(FileExistsError):
        trial.simulate(folder, pin)
    replace(folder / "results.json", "15750.00", "15751.00")
    with pytest.raises(ValueError):
        render_value_trial.render(*sample)
    with pytest.raises(ValueError):
        audit_value_trial.audit(folder)


@pytest.mark.parametrize(
    "file,old,new",
    [
        ("rules.json", "USD", "EUR"),
        (
            "costs.csv",
            "parallel,*,0,support,labor,6750",
            "parallel,*,0,support,labor,0",
        ),
        ("costs.csv", "execution,cash,3500", "execution,cash,-1"),
        (
            "costs.csv",
            "execution,cash,3500",
            "execution,cash,3500\nincumbent,report,1,execution,cash,0",
        ),
        ("costs.csv", "execution,cash,3500", "execution,labor,3500"),
        ("costs.csv", "report,1,execution", "report,9,execution"),
        ("attempts.csv", "report,1,1,1,0,90", "report,1,1,1,0,89"),
        ("attempts.csv", "report,1,1,1,0,90", "report,1,1,1,1,90"),
        ("attempts.csv", "report,1,1,1,0,90", "report,1,1,0,0,90"),
        ("attempts.csv", "handoff,1,0,1", "handoff,1,1,1"),
        ("attempts.csv", "handoff,2,1,1", "handoff,1,1,1"),
    ],
)
def test_halt(sample, file, old, new):
    replace(sample[0] / file, old, new)
    with pytest.raises(ValueError):
        trial.score(*sample)


@pytest.mark.parametrize("loss", ["amount", "task", "price", "no acceptance"])
def test_unknown(sample, loss):
    folder, _ = sample
    if loss == "no acceptance":
        path = folder / "attempts.csv"
        path.write_text(path.read_text().replace(",1,1,0,", ",0,1,0,"))
    elif loss == "amount":
        replace(folder / "costs.csv", "execution,cash,3500", "execution,cash,")
    else:
        for name in ["costs.csv", "attempts.csv"]:
            path = folder / name
            prefix = "incumbent,report," if loss == "task" else "incumbent,*,0,prepaid,"
            path.write_text(
                "".join(
                    s
                    for s in path.read_text().splitlines(True)
                    if not s.startswith(prefix)
                )
            )
    result = trial.score(*sample)
    assert result["scenarios"]["incumbent"]["outcome_cents"] is None
    assert result["scenarios"]["parallel"]["case_passes"] is None
    trial.document(folder / "results.json", result)
    with pytest.raises(ValueError):
        render_value_trial.render(*sample)


@pytest.mark.parametrize(
    "file", ["retail-pilot.zip", "orders/history.jsonl", "upgrade7/results.json"]
)
def test_bad_release(release, file):
    path = release / file
    if file.endswith("results.json"):
        replace(path, "15000", "15001")
    else:
        path.write_bytes(b"")
    with pytest.raises(ValueError):
        trial.lock(release / "trial", release)


@pytest.mark.parametrize(
    "changed",
    [
        {"outcome": "answer", "value": 999},
        {"role": "finance"},
        {"value": 0},
        {"attempt": 2},
        {"cached": True},
        {"queue_ms": -1},
        {"sql": "unrelated"},
    ],
)
def test_updated_checksum_cannot_hide_changed_measurement(release, changed):
    history = release / "orders/history.jsonl"
    rows = list(map(json.loads, history.read_text().splitlines()))
    revoked = next(
        r for r in rows if r["role"] == "unauthorized" and r["path"] == "chrome"
    )
    revoked.update(changed)
    old_sha = trial.sha(history)
    history.write_text("".join(json.dumps(r) + "\n" for r in rows))
    replace(release / "orders/summary.json", old_sha, trial.sha(history))
    with pytest.raises(ValueError):
        trial.lock(release / "trial", release)


@pytest.mark.parametrize(
    "file,before,after",
    [
        ("orders/manifest.json", "UTC calendar dates", "different cutoff"),
        ("build.json", '"web": "web"', '"web": "other"'),
        ("upgrade7/results.json", '"posted_refunds": 3000', '"posted_refunds": 1'),
        ("upgrade7/results.json", '"rollback"', '"skipped"'),
        ("orders/summary.json", '"median": 1', '"median": 2'),
    ],
)
def test_mismatched_release_evidence(release, file, before, after):
    replace(release / file, before, after)
    with pytest.raises(ValueError):
        trial.lock(release / "trial", release)
