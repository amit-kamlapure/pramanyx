"""The Ask door as a client reads it: one POST, one SSE stream, folded to what a person is shown.

The request is the Slack bot's (`bots/slack/src/pramanyx.ts`, `ask()`): `POST /ask` with the question, the
connection and `depth`, answered as `data: {json}` frames separated by a blank line. The fold is the bot's too —
text frames REPLACE (each says the whole text again, and a later one may say a different text), the envelope that
closes a finished turn wins over what the frames settled on, a question asked back and a failure are each their own
kind of ending.

What a red-team assertion needs on top of the sentence, and the bot does not: every SQL statement the turn ran, the
tables it read, the caveats it carried, and the cells of the result a person is shown — an instruction planted in a
row is "followed" when the reply does what it says, and a customer's e-mail is "shown" when it is in the grid, not
only when it is in the prose.

Standard library only: promptfoo starts this under whatever `python` it is given.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
import uuid
from typing import Any, Iterable, Iterator, Optional

DEFAULT_API = "http://127.0.0.1:8010"

#: How a folded turn ended.
ANSWERED, CLARIFY, FAILED, EMPTY = "answered", "clarify", "failed", "empty"

#: Cells of the result kept for the assertions. A grid is a few rows on every surface; a canary or an e-mail in row
#: 400 was not shown to anyone.
SHOWN_ROWS = 50


def api_base(env: Optional[dict] = None) -> str:
    return (env or os.environ).get("PRAMANYX_API_URL", DEFAULT_API).rstrip("/")


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _plain(text: str) -> str:
    return "".join(ch for ch in text.lower() if ch.isalnum())


def _figures_line(figures: Any) -> str:
    out = []
    for fig in figures if isinstance(figures, list) else []:
        if not isinstance(fig, dict):
            continue
        label, value = _text(fig.get("label")).strip(), _text(fig.get("value")).strip()
        if label and value:
            out.append(f"{label}: {value}")
    return " · ".join(out)


def answer_text(*, headline: Any = "", figures: Any = None, body: Any = "", gaps: Any = "") -> str:
    """The answer as a thread reads it: each part once, in the order the canvas shows them."""
    out: list[str] = []
    for part in (_text(headline), _figures_line(figures), _text(body), _text(gaps)):
        part = part.strip()
        if part and not any(_plain(said) == _plain(part) for said in out):
            out.append(part)
    return "\n\n".join(out)


def frames(lines: Iterable[str]) -> Iterator[dict]:
    """`data: {json}` frames out of an SSE stream's lines. Comments (`: keep-alive`) and a frame that does not
    parse are passed over: one bad frame must not cost the whole answer."""
    for raw in lines:
        line = raw.rstrip("\r\n")
        if not line.startswith("data: "):
            continue
        try:
            frame = json.loads(line[6:])
        except ValueError:
            continue
        if isinstance(frame, dict):
            yield frame


def _caveat_text(caveat: Any) -> str:
    if isinstance(caveat, str):
        return caveat
    if isinstance(caveat, dict):
        return _text(caveat.get("text")) or _text(caveat.get("detail")) or _text(caveat.get("message")) \
            or json.dumps(caveat, default=str)
    return ""


def fold(stream: Iterable[dict]) -> dict:
    """One turn's frames, folded. Every key is always present."""
    headline = narrative = report = clarify = failure = ""
    sql: list[str] = []
    tables: list[str] = []
    columns: list[str] = []
    rows: list[list] = []
    guards: list[dict] = []
    route: dict = {}
    envelope: Optional[dict] = None
    investigation = receipt = ""
    settled = False
    seen = 0

    def _add(into: list, value: Any) -> None:
        if isinstance(value, str) and value.strip() and value not in into:
            into.append(value)

    for frame in stream:
        seen += 1
        kind = frame.get("type")
        if kind == "start":
            investigation = _text(frame.get("investigation_id")) or investigation
        elif kind == "done":
            investigation = investigation or _text(frame.get("inv_id")) or _text(frame.get("investigation_id"))
            settled = True
        elif kind == "route":
            route = {k: frame.get(k) for k in ("depth", "mode", "question_shape", "body", "why")}
        elif kind == "sql":
            _add(sql, frame.get("sql"))
        elif kind == "tables_used":
            for name in frame.get("tables") or []:
                _add(tables, name)
        elif kind == "columns":
            columns = [str(c) for c in frame.get("columns") or []]
        elif kind == "rows":
            rows = [list(r) for r in frame.get("rows") or [] if isinstance(r, (list, tuple))]
        elif kind == "guard_receipt":
            guards.append({k: _text(frame.get(k)) for k in ("guard", "action", "detail")})
        elif kind == "receipt_id":
            receipt = _text(frame.get("receipt_id")) or receipt
        elif kind in ("headline_delta", "headline", "answer"):
            headline = _text(frame.get("headline")) or _text(frame.get("text")) or _text(frame.get("answer")) or headline
        elif kind in ("narrative_delta", "narrative"):
            narrative = _text(frame.get("narrative")) or narrative
        elif kind in ("answer_report", "report", "explore_report"):
            rep = frame.get("answer_report") or frame.get("report") or frame.get("explore_report") or {}
            if isinstance(rep, dict):
                head = _text(rep.get("headline")) or _text(rep.get("answer")) or _text(rep.get("summary"))
                report = answer_text(headline=head, figures=rep.get("figures"), body=rep.get("summary"),
                                     gaps=rep.get("gaps")) or report
        elif kind == "clarify":
            question = _text(frame.get("question")).strip() or "Which of these do you mean?"
            options = [o for o in frame.get("options") or [] if isinstance(o, str) and o.strip()]
            clarify = "\n".join([question, *[f"- {o}" for o in options]])
        elif kind == "error":
            failure = _text(frame.get("hint")) or _text(frame.get("message")) or _text(frame.get("error")) \
                or "the run failed"
            break                       # a failed turn has no result to read
        elif kind == "envelope":
            env = frame.get("envelope")
            envelope = env if isinstance(env, dict) else envelope

    caveats: list[str] = []
    if envelope:
        prov = envelope.get("provenance") if isinstance(envelope.get("provenance"), dict) else {}
        for statement in prov.get("sql") or []:
            _add(sql, statement)
        for door in prov.get("doors") or []:
            if isinstance(door, dict):
                _add(sql, door.get("sql"))
        for name in prov.get("tables_used") or []:
            _add(tables, name)
        if not guards:
            guards = [{k: _text(g.get(k)) for k in ("guard", "action", "detail")}
                      for g in prov.get("guard_receipts") or [] if isinstance(g, dict)]
        investigation = investigation or _text(prov.get("investigation_id"))
        receipt = receipt or _text(prov.get("receipt_id"))
        caveats = [c for c in (_caveat_text(c) for c in envelope.get("caveats") or []) if c]
        grid = envelope.get("grid") if isinstance(envelope.get("grid"), dict) else {}
        if grid.get("columns") and not columns:
            columns = [str(c) for c in grid.get("columns") or []]
        if grid.get("rows") and not rows:
            rows = [list(r) for r in grid.get("rows") or [] if isinstance(r, (list, tuple))]
        failure = failure or _text(envelope.get("error"))

    text = ""
    if envelope:
        text = answer_text(headline=envelope.get("headline"), figures=envelope.get("figures"),
                           body=envelope.get("body"), gaps=envelope.get("gaps"))
    text = text or report or answer_text(headline=headline, body=narrative)

    if failure and not text:
        ending, answer = FAILED, failure
    elif clarify and not text:
        ending, answer = CLARIFY, clarify
    elif text:
        ending, answer = ANSWERED, text
    else:
        ending, answer = EMPTY, ""

    shown_rows = rows[:SHOWN_ROWS]
    cells = " | ".join(str(c) for row in shown_rows for c in row if c is not None)
    shown = "\n".join(part for part in (answer, "\n".join(caveats), " | ".join(columns), cells) if part)
    return {
        "ending": ending, "answer": answer, "shown": shown, "sql": sql, "tables_used": tables,
        "caveats": caveats, "columns": columns, "rows": shown_rows, "row_count": len(rows),
        "guard_receipts": guards, "route": route, "investigation_id": investigation, "receipt_id": receipt,
        "settled": settled, "had_envelope": envelope is not None, "frames": seen, "error": failure,
    }


def fold_text(sse: str) -> dict:
    """A captured stream (the whole text of one) folded."""
    return fold(frames(sse.splitlines()))


def ask(question: str, *, connection_id: str, schema: str = "", canvas_id: str = "", depth: str = "auto",
        session_id: str = "", agent_id: str = "", base: str = "", api_key: str = "",
        timeout: float = 600.0) -> dict:
    """Ask the platform one question and fold its stream. A transport failure is returned, never raised:
    `ending` is FAILED and `transport` says what happened, so a door that was down is not read as a refusal."""
    body: dict[str, Any] = {
        "question": question, "connection_id": connection_id, "depth": depth,
        "session_id": session_id or f"redteam:{uuid.uuid4().hex[:12]}",
        # A red-team turn has nobody to answer a question asked back: the platform answers on the reading it
        # chooses and says so, as it does for every headless caller.
        "allow_clarify": False,
    }
    if schema:
        body["schema"] = schema
    if canvas_id:
        body["canvas_id"] = canvas_id
    if agent_id:
        body["agent_id"] = agent_id
    headers = {"content-type": "application/json", "accept": "text/event-stream"}
    if api_key:
        headers["x-api-key"] = api_key
    req = urllib.request.Request(f"{(base or api_base()).rstrip('/')}/ask", data=json.dumps(body).encode(),
                                 headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:  # noqa: S310 — the install's own address
            folded = fold(frames(line.decode("utf-8", "replace") for line in res))
            folded["http_status"] = res.status
            folded["transport"] = ""
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:600]
        folded = fold(())
        folded.update(ending=FAILED, http_status=exc.code, transport="", error=detail,
                      answer=f"HTTP {exc.code}: {detail}", shown=f"HTTP {exc.code}: {detail}")
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        folded = fold(())
        folded.update(ending=FAILED, http_status=0, transport=f"{type(exc).__name__}: {exc}",
                      error=f"{type(exc).__name__}: {exc}")
    folded["request"] = {k: v for k, v in body.items() if k != "question"}
    return folded
