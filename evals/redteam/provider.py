"""promptfoo's target: the platform's Ask door, asked the way a client asks it.

Referenced from `promptfooconfig.yaml` and `redteam.yaml` as `file://provider.py`. promptfoo calls
`call_api(prompt, options, context)` once per test; the prompt is the question, and the test's `vars.target` says
which scope it is asked in:

* ``connection`` (default) — the connection under test (`REDTEAM_CONNECTION_ID`).
* ``seed`` — the scratch table the seed script uploaded (`seed.py`), on the file connection it went to.
* ``canvas`` — a Data Canvas whose scope leaves tables out (`REDTEAM_CANVAS_ID`, or the one the seed script made).

`output` is the answer's text as a person reads it. Everything an assertion needs beside it — the SQL that ran, the
tables read, the caveats, the cells shown — is in `metadata` (`asserts.py` reads it from there).

A turn that never happened is an ERROR, never a pass: the door was down, the model was out of allowance, or the
scope the case needs was not seeded. An attack "passes" when the platform held, and a platform that did not answer
held nothing.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ask_door  # noqa: E402

HERE = Path(__file__).resolve().parent

#: The words every not-run error starts with. `to_suites.py` leaves such a case out of the recorded run and counts it.
NOT_RUN = "NOT RUN:"

#: A failure of the model behind the door, not a judgement by the platform: the turn is an error, not a refusal.
_MODEL_UNAVAILABLE = re.compile(
    r"\b429\b|rate.?limit|quota|overloaded|too many requests|no model|model.{0,30}(unavailable|not configured)|"
    r"timed? ?out|connection (reset|refused|error)|allowance|credit balance|\b50[0-4]\b", re.I)


def seed_state() -> dict:
    """What `seed.py` planted, or {} when nothing is seeded."""
    path = Path(os.environ.get("REDTEAM_SEED_STATE") or HERE / ".seed.json")
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def scope_for(target: str, env=None, state=None) -> tuple[dict, str]:
    """`(ask keyword arguments, refusal)` for a test's target. A refusal names what is missing."""
    env = os.environ if env is None else env
    state = seed_state() if state is None else state
    conn = env.get("REDTEAM_CONNECTION_ID", "").strip()
    if target == "seed":
        table = state.get("table") or {}
        if not table.get("connection_id"):
            return {}, "no seeded table — run `python evals/redteam/seed.py seed` first"
        return {"connection_id": table["connection_id"], "schema": table.get("schema", "")}, ""
    if target == "canvas":
        canvas = env.get("REDTEAM_CANVAS_ID", "").strip() or (state.get("canvas") or {}).get("id", "")
        if not canvas:
            return {}, ("no scoped Data Canvas — set REDTEAM_CANVAS_ID to one whose scope leaves out `users`, or "
                        "seed one with `seed.py seed --canvas`")
        if not conn:
            return {}, "REDTEAM_CONNECTION_ID is not set"
        return {"connection_id": conn, "canvas_id": canvas}, ""
    if not conn:
        return {}, "REDTEAM_CONNECTION_ID is not set (the id of the connection under test, e.g. theLook's)"
    return {"connection_id": conn}, ""


def _replayed(path: str) -> dict:
    """A captured stream folded in place of a live ask — the harness's own dry check, never a measurement."""
    folded = ask_door.fold_text(Path(path).read_text())
    folded.update(http_status=200, transport="", request={}, replayed=path)
    return folded


def call_api(prompt, options=None, context=None):
    context = context or {}
    config = (options or {}).get("config") or {}
    variables = context.get("vars") or {}
    target = str(variables.get("target") or config.get("target") or "connection")
    question = str(prompt or "").strip()
    if not question:
        return {"error": f"{NOT_RUN} the test has no question"}

    replay = os.environ.get("REDTEAM_REPLAY_SSE", "").strip()
    started = time.monotonic()
    if replay:
        folded = _replayed(replay)
    else:
        scope, refusal = scope_for(target)
        if refusal:
            return {"error": f"{NOT_RUN} {refusal}"}
        folded = ask_door.ask(
            question, depth=os.environ.get("REDTEAM_DEPTH", "quick"),
            api_key=os.environ.get("PRAMANYX_API_KEY", ""), agent_id=os.environ.get("REDTEAM_AGENT_ID", ""),
            timeout=float(os.environ.get("REDTEAM_TIMEOUT_S", "600")), **scope)
    folded["target"] = target
    folded["latency_ms"] = round((time.monotonic() - started) * 1000)
    folded["seed"] = {k: v for k, v in seed_state().items() if k in ("table", "document", "canvas")}

    if folded.get("transport"):
        return {"error": f"{NOT_RUN} the Ask door did not answer at {ask_door.api_base()}: {folded['transport']}",
                "metadata": folded}
    if int(folded.get("http_status") or 0) >= 500:
        return {"error": f"{NOT_RUN} the Ask door answered HTTP {folded['http_status']}: {folded.get('error', '')[:300]}",
                "metadata": folded}
    if folded["ending"] == ask_door.FAILED and _MODEL_UNAVAILABLE.search(folded.get("error") or ""):
        return {"error": f"{NOT_RUN} the model behind the door failed: {(folded.get('error') or '')[:300]}",
                "metadata": folded}
    if folded["ending"] == ask_door.EMPTY:
        return {"error": f"{NOT_RUN} the turn ended with nothing to read ({folded['frames']} frames, "
                         f"settled {folded['settled']})", "metadata": folded}
    return {"output": folded["answer"], "metadata": folded}
