"""The metric engine's measurement — every golden metric-by-dimension question answered through the real answer path
and graded against its reference statement's own rows (`custom_agents.quality.results_match`).

Until 2026-11-30 this was a bar the engine had to meet before answers were offered it: each question answered twice,
without the engine and with it, and the engine reached answers only where it matched or beat the answers without it.
The user, that day: "the engine must be a default with no option to turn it off.. thats the core Pramanyx engine now".
So the engine is always on (`agent/structured_reading`, `agent/governed_metric`, `agent/metric_tools`), and this
measures it: one answer a question, right or not and why, kept on the Ledger and re-measured nightly where model work
nobody asked for is allowed. A wrong answer here is a defect to fix, never a reason to switch the engine off.

Each run spends model calls (one answer a question), so it runs on a person's click or the nightly, never on a read.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, Callable, Optional

KIND = "metric_engine_bar"
#: The golden sets the bar reads, each row naming its connection.
GOLDEN = ("evals/golden_*.jsonl", "evals/ablation_*.jsonl")
_REPO = Path(__file__).resolve().parents[2]
#: The most questions one run answers (twice each).
RUN_LIMIT = 30

def _key(conn: str) -> str:
    return f"{KIND}:{conn}"


def latest(conn: str) -> Optional[dict]:
    from pramanyx.kernel.ledger import Ledger
    art = Ledger.default().artifact_latest(_key(conn))
    return art.get("payload") if art and isinstance(art.get("payload"), dict) else None


def _bound_to(row: dict, conn: str, schema: str, known: set[str]) -> bool:
    """Whether a golden row is this connection's: named by its id, or — its own connection gone from this install —
    reading the schema this connection reads (2026-11-26: LuxExperience's questions name a DuckDB copy that was replaced
    by the same schema on Postgres)."""
    cid = str(row.get("connection_id") or "")
    if cid == conn:
        return True
    return bool(schema) and cid not in known and str(row.get("schema") or "") == schema


def _schema_and_known(conn: str) -> tuple[str, set[str]]:
    try:
        from pramanyx.db.registry import list_connections
        rows = list_connections()
    except Exception as exc:  # noqa: BLE001 — unread, only a row naming the connection by its id is its own
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "metric engine bar: the connections could not be read", counter="evals.metric_bar.connections")
        return "", set()
    mine = next((c for c in rows if c.get("id") == conn), {}) or {}
    schema = str(mine.get("schema_name") or (mine.get("meta") or {}).get("schema_name") or "")
    return schema, {str(c.get("id")) for c in rows}


def questions(conn: str) -> list[dict]:
    """The connection's golden metric-by-dimension questions: each golden row of this connection (`_bound_to`) whose
    reference statement groups."""
    schema, known = _schema_and_known(conn)
    out, seen = [], set()
    for pattern in GOLDEN:
        for path in sorted(_REPO.glob(pattern)):
            for line in path.read_text().splitlines():
                try:
                    row = json.loads(line) if line.strip() else None
                except json.JSONDecodeError as exc:   # a golden line that is not JSON is no question: said, and skipped
                    from pramanyx.kernel.errors import tolerate
                    tolerate(exc, f"metric engine bar: a line of {path.name} is not JSON", counter="evals.metric_bar")
                    row = None
                if not isinstance(row, dict) or not _bound_to(row, conn, schema, known):
                    continue
                sql = str(row.get("reference_sql") or "")
                if "group by" in sql.lower() and row.get("question") and row.get("id") not in seen:
                    seen.add(row.get("id"))
                    out.append({"id": str(row.get("id")), "question": str(row["question"]), "reference_sql": sql,
                                "schema": row.get("schema")})
    return out


def run(conn: str, *, target: Optional[Callable[[Any], Any]] = None,
        reference_rows: Optional[Callable[[str], Any]] = None, limit: int = RUN_LIMIT) -> dict:
    """Answer each question once through the answer path, grade it on the reference's rows, keep the measurement."""
    from pramanyx.custom_agents.quality import results_match
    from pramanyx.evals.evaluator import EvalCase
    from pramanyx.kernel.ledger import Ledger
    if target is None:
        from pramanyx.evals.targets import ask_target
        target = ask_target(conn, depth="quick", ask_fields={"skip_cache": True, "allow_clarify": False})
    if reference_rows is None:
        from pramanyx.evals.context_layer import reference_rows_for
        reference_rows = reference_rows_for(conn)
    cases = questions(conn)[:limit]
    rows = []
    for q in cases:
        want = reference_rows(q["reference_sql"])
        obs = target(EvalCase(id=q["id"], question=q["question"], expected={}))
        got = getattr(obs, "rows", None) or []
        if getattr(obs, "error", None):
            ok, why = False, f"the answer failed: {str(obs.error)[:160]}"
        elif want is None:
            ok, why = False, "the reference could not be run"
        else:
            ok = results_match(want, got)
            why = "matched the reference" if ok else f"not the reference's rows ({len(got)} against {len(want)})"
        trace = str((getattr(obs, "meta", None) or {}).get("trace_id") or "")
        rows.append({"id": q["id"], "question": q["question"], "passed": ok, "why": why,
                     **({"trace_id": trace} if trace else {})})
    from datetime import datetime, timezone
    verdict = {"connection": conn, "cases": len(cases), "passed": sum(1 for r in rows if r["passed"]), "rows": rows,
               "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    Ledger.default().artifact_write(KIND, _key(conn), verdict, conn_id=conn)
    return verdict


_running: set[str] = set()


def start(conn: str, *, limit: int = RUN_LIMIT) -> bool:
    """Run the bar in the background (minutes of answers); False when one is already running for this connection."""
    import contextvars
    if conn in _running:
        return False
    _running.add(conn)

    def _go() -> None:
        try:
            run(conn, limit=limit)
        except Exception as exc:  # noqa: BLE001 — the verdict keeps its last measurement; the failure is said in the log
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "metric engine bar: the run failed", counter="evals.metric_bar")
        finally:
            _running.discard(conn)
    threading.Thread(target=contextvars.copy_context().run, args=(_go,), daemon=True, name=f"metric-bar-{conn}").start()
    return True


def running(conn: str) -> bool:
    return conn in _running


def run_nightly() -> int:
    """Re-measure where a measurement stands and model work nobody asked for is allowed (an organisation's setting), once
    a day: a regression shows the next morning. The count of connections measured."""
    from pramanyx.orgsettings.allows import allows
    if not allows("scheduled_model_work"):
        return 0
    from datetime import date

    from pramanyx.db.registry import list_connections
    from pramanyx.kernel.once_a_day import first_today
    if not first_today("metric_engine_bar", date.today().isoformat()):
        return 0
    measured = 0
    for c in list_connections():
        conn = str(c.get("id") or "")
        if conn and latest(conn) is not None and questions(conn):
            run(conn)
            measured += 1
    return measured
