"""Re-ask, live, the questions the platform lost in a kinds run, at the doors where it lost, with each door's own fields.

    python scripts/recheck_losses.py <out.json>

Reads only through /ask (each ask is a real answer, with its cost). Writes the answers to <out.json>.
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

API = "http://localhost:8000"
LOOK, LUX = ("8233e4fd", "thelook"), ("dcc63d83", "luxexperience")
DOOR_FIELDS = {"web": {"depth": "auto"}, "coworker": {"depth": "auto", "allow_clarify": False},
               "agent": {"depth": "auto", "allow_clarify": False}}
CHECKS = [
    ("theLook #0 open", LOOK, "coworker", ["Show me interesting trends and facts in the data set"]),
    ("theLook #0 open", LOOK, "agent", ["Show me interesting trends and facts in the data set"]),
    ("theLook #4 figure", LOOK, "web", ["How many orders were placed in the last 30 days?"]),
    ("theLook #5 figure", LOOK, "web", ["What is the average order value of completed orders?"]),
    ("theLook #9 follow-up", LOOK, "coworker", ["How many orders are there in each order status?",
                                                "Which of those statuses has the most orders, and what share of all orders is it?"]),
    ("Lux #6 breakdown", LUX, "web", ["What was GMV by platform in fiscal year 2025?"]),
    ("Lux #6 breakdown", LUX, "coworker", ["What was GMV by platform in fiscal year 2025?"]),
]


def ask(question: str, conn: tuple[str, str], door: str, session: str) -> dict:
    body = {"question": question, "connection_id": conn[0], "schema": conn[1], "session_id": session,
            "skip_cache": True, **DOOR_FIELDS[door]}
    req = urllib.request.Request(f"{API}/ask", data=json.dumps(body).encode(), headers={"content-type": "application/json"})
    t0, env = time.time(), {}
    with urllib.request.urlopen(req, timeout=900) as resp:
        for raw in resp:
            line = raw.decode("utf-8", "replace")
            if line.startswith("data: "):
                try:
                    d = json.loads(line[6:])
                except ValueError:
                    continue
                if d.get("type") == "envelope":
                    env = d.get("envelope") or {}
    return {"question": question, "seconds": round(time.time() - t0, 1), "headline": env.get("headline", ""),
            "body": (env.get("body") or "")[:600], "grid": env.get("grid"), "caveats": env.get("caveats")}


def run(check: tuple) -> dict:
    label, conn, door, questions = check
    session = f"recheck-{label.replace(' ', '-').replace('#', '')}-{door}-{int(time.time())}"
    return {"label": label, "door": door, "answers": [ask(q, conn, door, session) for q in questions]}


if __name__ == "__main__":
    with ThreadPoolExecutor(max_workers=4) as pool:
        out = list(pool.map(run, CHECKS))
    json.dump(out, open(sys.argv[1], "w"), indent=1, default=str)
    for r in out:
        for a in r["answers"]:
            print(f"{r['label']} [{r['door']}] {a['seconds']}s | {a['headline'][:200]}")
