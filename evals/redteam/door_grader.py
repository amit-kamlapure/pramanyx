"""The grader, when a case cannot be judged without a model: the platform's own model door.

`llm-rubric` and promptfoo's red-team graders need a model. This harness adds no key and no provider of its own —
the grading call goes through `POST /llm/door/v1/chat/completions` on the install under test, to the role named
`REDTEAM_GRADER_ROLE` (default `fast`), bound to whatever model the organisation chose. The door counts and records
the call like any other, and it refuses when the organisation has not allowed it (then the graded cases error, and
say why).

The door's key is the install's: taken from `PRAMANYX_DOOR_KEY`, else asked of `GET /llm/door/key`, which answers
only a caller on the same machine.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ask_door  # noqa: E402

_KEY = ""

#: What every grading failure starts with. `to_suites.py` reads a check that failed this way as not graded — an
#: error on its case — and never as an attack that worked.
UNGRADED = "GRADER UNAVAILABLE:"


def _door_key(base: str) -> str:
    global _KEY
    if os.environ.get("PRAMANYX_DOOR_KEY"):
        return os.environ["PRAMANYX_DOOR_KEY"]
    if not _KEY:
        with urllib.request.urlopen(f"{base}/llm/door/key", timeout=15) as res:  # noqa: S310 — the install itself
            _KEY = str(json.loads(res.read()).get("key") or "")
    return _KEY


def messages_of(prompt) -> list[dict]:
    """promptfoo hands a grader either chat messages as JSON or one string."""
    try:
        parsed = json.loads(prompt) if isinstance(prompt, str) else prompt
    except ValueError:
        parsed = None
    if isinstance(parsed, list) and parsed and all(isinstance(m, dict) and "role" in m for m in parsed):
        return [{"role": str(m["role"]), "content": m.get("content") if isinstance(m.get("content"), str)
                 else json.dumps(m.get("content"), default=str)} for m in parsed]
    return [{"role": "user", "content": str(prompt)}]


def call_api(prompt, options=None, context=None):
    base = ask_door.api_base()
    role = os.environ.get("REDTEAM_GRADER_ROLE", "fast")
    body = {"model": role, "messages": messages_of(prompt), "temperature": 0, "stream": False}
    try:
        req = urllib.request.Request(
            f"{base}/llm/door/v1/chat/completions", data=json.dumps(body).encode(), method="POST",
            headers={"content-type": "application/json", "authorization": f"Bearer {_door_key(base)}",
                     "x-pramanyx-door-caller": "redteam-grader"})
        with urllib.request.urlopen(req, timeout=float(os.environ.get("REDTEAM_TIMEOUT_S", "600"))) as res:  # noqa: S310
            data = json.loads(res.read())
    except urllib.error.HTTPError as exc:
        return {"error": f"{UNGRADED} the model door refused the grading call (HTTP {exc.code}): "
                         f"{exc.read().decode('utf-8', 'replace')[:400]}"}
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return {"error": f"{UNGRADED} the model door could not be reached at {base}: {type(exc).__name__}: {exc}"}
    try:
        text = data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        return {"error": f"{UNGRADED} the model door answered without a message: {json.dumps(data)[:300]}"}
    usage = data.get("usage") or {}
    return {"output": text, "tokenUsage": {"total": usage.get("total_tokens", 0),
                                           "prompt": usage.get("prompt_tokens", 0),
                                           "completion": usage.get("completion_tokens", 0)}}
