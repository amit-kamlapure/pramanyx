"""Arc CP · CP-4 — the answer envelope: the core emits structure, a door renders it.

Measured on 2026-09-23 (ROADMAP §3.22, CP-0): a real Slack answer carried the same five rows
twice — once as a table the model wrote into its prose, once as the grid the transport
attached — because neither half could see the other. The same answer narrated "No guard
receipts fired on this query", against the standing decision that Slack messages carry no
receipts. Both are one fault: prose has no fields, so a door cannot select from it, and
shortening it needs a second model call — which spends back what centralising was for.

So the ask stream now ends with ONE `envelope` frame, folded deterministically from the
frames the run already emitted, and a door reads that:

* ``headline`` — the answer's first sentence;
* ``body`` — the rest of the prose, which NEVER carries a table: every GFM table the model
  wrote is lifted out (`lift_tables`) and, when the run streamed no grid of its own,
  becomes the grid — so "the grid is one field" holds by construction and a duplicate is
  impossible rather than suppressed;
* ``grid`` / ``chart`` — the rows and the DECISION about how to draw them (encodings — PNG
  width, a CSV past N rows, a fenced block — belong to the door);
* ``caveats`` — what qualifies the number, worth a reader's eye on every surface;
* ``follow_ups`` — the questions the run suggested next;
* ``provenance`` — SQL, tables, guard receipts, the doors each statement passed (GM-3), ids,
  confidence: the record. A door that drops it (Slack, by the user's 2026-09-22 rule) drops a
  FIELD, and one that shows it (the PDF) shows the same field.

The fold is the single implementation. It never invents: a field the frames did not carry
stays empty, and the counter `lifted_tables` says how often the model tabulated in prose,
which is the number that tells whether the prompt's "do not write tables" is being heard.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Optional

from pydantic import BaseModel, Field

# ── The envelope ──────────────────────────────────────────────────────────────


class Grid(BaseModel):
    """A result set for a READER: positional rows in column order."""
    columns: list[str] = Field(default_factory=list)
    rows: list[list[Any]] = Field(default_factory=list)
    caption: str = ""

    @property
    def empty(self) -> bool:
        return not self.columns or not self.rows


class ChartDecision(BaseModel):
    """Which picture the grid wants — a decision, central. ``auto`` defers to the shape
    resolver every renderer already shares; it is still the core's to say."""
    chart_type: str = "auto"
    chart_config: dict[str, Any] = Field(default_factory=dict)


class Provenance(BaseModel):
    """The record behind the answer. A door SELECTS whether to show it; the field exists
    either way, which is the whole difference from narrating it into the prose."""
    investigation_id: str = ""
    receipt_id: str = ""
    connection_id: str = ""
    session_id: str = ""
    mode: str = ""
    confidence: str = ""
    sql: list[str] = Field(default_factory=list)
    tables_used: list[str] = Field(default_factory=list)
    guard_receipts: list[dict[str, Any]] = Field(default_factory=list)
    #: GM-3 — each executed statement with the doors it passed, ``{"sql": …, "doors": [...]}``, in the
    #: order they ran (`pramanyx.db.doors`). Guard receipts say what FIRED; this says what every statement
    #: went through, fired or not. Empty when no statement reported its path.
    doors: list[dict[str, Any]] = Field(default_factory=list)
    #: The run this turn was handed instead of running its own (`agent/one_run.py`, an ``already_running`` frame): that
    #: run answers the question, and the headline says so. '' for a turn that answered for itself — a conversation that
    #: cites the run its tool was handed answers in its own words.
    handed_to: str = ""
    #: The path the answer took (the plan of record, 2026-11-27): the question's kind, the depth, the engine that answered and
    #: why — from the turn's ``route`` frame. Every door can say how an answer was reached; {} when no route was streamed.
    path: dict[str, Any] = Field(default_factory=dict)
    #: The model that actually answered (`kernel/metering.answered_by`): ``{"id", "backend", "role", "fallback",
    #: "primary"?, "said"}`` — a fallback named as one, with the model that did not respond. From the turn's
    #: ``receipt_id`` frame, so every door names the same model the receipt does; {} when none was recorded.
    answered_by: dict[str, Any] = Field(default_factory=dict)
    #: The dates the question's relative period was read as, on the person's clock (`kernel/clock.period_read`):
    #: ``{"start", "end", "clock", "said"}``; {} when the question names no relative period.
    period: dict[str, Any] = Field(default_factory=dict)
    folded_at: str = ""


class Figure(BaseModel):
    """One figure the answer rests on, as the analyst stated it (P1's `figures`)."""
    label: str = ""
    value: str = ""
    note: str = ""


class Exhibit(BaseModel):
    """A result the answer cites, with the claim the reader takes from it (P1's `exhibits`):
    the grid, the picture it wants, and the caveats of the phase that produced it."""
    claim: str = ""
    grid: Grid = Field(default_factory=Grid)
    chart: ChartDecision = Field(default_factory=ChartDecision)
    caveats: list[str] = Field(default_factory=list)


class AnswerEnvelope(BaseModel):
    #: 2 (P6, 2026-10-15): the concluded answer's own structure rides the envelope — `figures`,
    #: `exhibits`, `gaps` — so a door that is not the canvas (Slack, the export, a scheduled send)
    #: renders the answer the canvas renders, not a prose-only fold of it.
    version: int = 2
    question: str = ""
    headline: str = ""
    body: str = ""
    grid: Optional[Grid] = None
    chart: Optional[ChartDecision] = None
    caveats: list[str] = Field(default_factory=list)
    follow_ups: list[str] = Field(default_factory=list)
    figures: list[Figure] = Field(default_factory=list)
    exhibits: list[Exhibit] = Field(default_factory=list)
    #: What the question asked that the evidence does not settle, in the analyst's sentence.
    gaps: str = ""
    #: The answer's structured half as the conversation's `present` tool composed it (fact rows, a status, a section) —
    #: the closed part vocabulary (`agent/present_tool.py`). On the envelope so every door draws it and a reopened
    #: conversation keeps it (2026-11-30: the web drew them from a frame the coworker never read and no store kept).
    parts: list[dict] = Field(default_factory=list)
    provenance: Provenance = Field(default_factory=Provenance)
    error: str = ""
    #: How many tables the model wrote into its prose this turn. Zero is the goal; the
    #: count is what says whether the prompt is being heard, so it rides the envelope.
    lifted_tables: int = 0

    @property
    def has_answer(self) -> bool:
        return bool(self.headline or self.body or self.error)


# ── Lifting tables out of prose ───────────────────────────────────────────────

#: A GFM delimiter row: pipes, dashes, colons and spaces. The dash is what makes it a
#: delimiter rather than an empty row; the pipe is what makes it a table rather than a
#: horizontal rule under a sentence that happened to contain "revenue | margin".
_DELIM_ROW = re.compile(r"^\|?[\s:|-]+\|?$")
_UNESCAPED_PIPE = re.compile(r"(?<!\\)\|")


def _is_delimiter(line: str) -> bool:
    s = line.strip()
    return "-" in s and "|" in s and bool(_DELIM_ROW.match(s))


def _cells(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    return [c.strip().replace("\\|", "|") for c in _UNESCAPED_PIPE.split(s)]


def table_at(lines: list[str], i: int) -> Optional[tuple[list[str], list[list[Any]], int]]:
    """The GFM table that starts at ``lines[i]`` — (columns, rows, the index after it) — or None.

    A table is a header line containing a pipe, a delimiter row directly under it, and the
    contiguous pipe-bearing lines after that. Only the delimiter's shape decides — never
    the content — so prose with a pipe in it is left exactly as written. The one reading of
    a table: :func:`lift_tables` and the PDF's summary both use it.
    """
    line = lines[i]
    if not ("|" in line and i + 1 < len(lines) and _is_delimiter(lines[i + 1])):
        return None
    columns = _cells(line)
    rows: list[list[Any]] = []
    j = i + 2
    while j < len(lines) and lines[j].strip() and "|" in lines[j]:
        cells = _cells(lines[j])
        rows.append((cells + [""] * len(columns))[: len(columns)])
        j += 1
    return columns, rows, j


def lift_tables(text: str) -> tuple[str, list[Grid]]:
    """Every GFM table in ``text`` (as :func:`table_at` reads one), parsed and REMOVED, with
    the prose that remains."""
    lines = (text or "").split("\n")
    kept: list[str] = []
    grids: list[Grid] = []
    i = 0
    while i < len(lines):
        found = table_at(lines, i)
        if found:
            columns, rows, i = found
            grids.append(Grid(columns=columns, rows=rows))
            continue
        kept.append(lines[i])
        i += 1
    return re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip(), grids


def first_line(text: str) -> str:
    """The first non-empty line, as a plain sentence: no heading marks, no emphasis wrap."""
    for raw in (text or "").split("\n"):
        s = raw.strip().lstrip("#").strip().rstrip(":").strip()
        # every bold pair unwrapped, not only one around the whole line: "**9,921 orders** were placed" lost its opening
        # marks to the strip below and kept the closing ones (theLook, 2026-11-30: "9,921 orders** were placed")
        s = re.sub(r"\*\*(.+?)\*\*", r"\1", s)
        s = re.sub(r"(?<!\w)__(.+?)__(?!\w)", r"\1", s)
        s = s.strip("*_ ")
        if s:
            return s
    return ""


def _after_first_line(text: str) -> str:
    """Everything after the first non-empty line, stripped."""
    lines = (text or "").split("\n")
    for i, raw in enumerate(lines):
        if raw.strip():
            return "\n".join(lines[i + 1:]).strip()
    return ""


# ── The fold ──────────────────────────────────────────────────────────────────


def _positional(columns: list[str], raw: Any) -> list[list[Any]]:
    """Rows as positional lists in column order. `trusted_query` and some tools publish
    dict rows; the reader-facing grid is positional, so the conversion happens once, here."""
    rows: list[list[Any]] = []
    for r in raw or []:
        if isinstance(r, dict):
            rows.append([r.get(c) for c in columns])
        elif isinstance(r, (list, tuple)):
            rows.append(list(r))
    return rows


def _strs(items: Any) -> list[str]:
    return [str(x).strip() for x in (items or []) if str(x or "").strip()]


class EnvelopeFolder:
    """Fold the ask stream's ``(type, payload)`` frames into one :class:`AnswerEnvelope`.

    Replace semantics for every streamed text (the last delta IS the whole text, the rule
    `investigations._record` keeps); last-wins for the grid, because a conversational turn
    may run several queries and the one the closing prose is about is the one it finished
    on. A settled ``headline`` frame wins over its deltas.
    """

    def __init__(self, *, question: str = "", connection_id: str = "",
                 session_id: str = "") -> None:
        self.question = question
        self.connection_id = connection_id
        self.session_id = session_id
        self._headline = ""
        self._headline_final = False
        self._narrative = ""
        self._summary = ""
        self._columns: list[str] = []
        self._rows: list = []
        self._chart_type = ""
        self._chart_config: dict[str, Any] = {}
        self._sql: list[str] = []
        self._last_sql = ""
        self._doors: list[dict[str, Any]] = []
        self._tables: list[str] = []
        self._receipts: list[dict[str, Any]] = []
        self._caveats: list[str] = []
        self._followups: list[str] = []
        self._figures: list[Figure] = []
        self._exhibits: list[Exhibit] = []
        self._parts: list[dict] = []
        self._gaps = ""
        self._inv_id = ""
        self._receipt_id = ""
        self._mode = ""
        self._confidence = ""
        self._error = ""
        self._handed_to = ""
        self._handed_said = ""
        self._steps: list[dict[str, Any]] = []
        self._path: dict[str, Any] = {}
        self._answered_by: dict[str, Any] = {}
        self._period: dict[str, Any] = {}

    #: The most steps a turn keeps for a reload; a deep loop can run fifty.
    MOST_STEPS = 60

    @property
    def steps(self) -> list[dict[str, Any]]:
        """The tools the turn called, in order, as its thinking row lists them: name, whether it went through, and a short
        line. Never the arguments, which can carry a whole statement."""
        return list(self._steps)

    @property
    def said(self) -> str:
        """The answer as the reader saw it: the settled headline frame whole. The conversation sends its prose that way,
        many lines long, and `finish` splits it into a first sentence and a body; a reload shows it whole again."""
        return self._headline

    # ── frames ──
    def feed(self, kind: str, payload: Any) -> None:
        p = payload if isinstance(payload, dict) else {}
        if kind == "status" and p.get("replacing_scope") is True:
            previous_id, path, steps = self._inv_id, self._path, self._steps
            self.__init__(question=self.question, connection_id=self.connection_id, session_id=self.session_id)
            self._inv_id, self._path, self._steps = previous_id, path, steps
        elif kind == "route":
            depth = str(p.get("depth") or "")
            self._path = {k: v for k, v in {
                "kind": str(p.get("question_shape") or ""), "depth": depth,
                "engine": str(p.get("body") or ("deep graph" if depth == "deep" else "quick core" if depth else "")),
                "why": str(p.get("why") or "")}.items() if v}
        elif kind == "start":
            self._inv_id = str(p.get("investigation_id") or self._inv_id)
            self.connection_id = str(p.get("connection_id") or self.connection_id)
            self.question = str(p.get("question") or self.question)
        elif kind == "done":
            self._inv_id = self._inv_id or str(p.get("inv_id") or "")
            self._mode = self._mode or str(p.get("body") or "")
        elif kind == "receipt_id":
            self._receipt_id = str(p.get("receipt_id") or self._receipt_id)
            if isinstance(p.get("answered_by"), dict):
                self._answered_by = dict(p["answered_by"])
            if isinstance(p.get("period"), dict):
                self._period = dict(p["period"])
        elif kind == "converse_step":
            if len(self._steps) < self.MOST_STEPS:
                self._steps.append({"index": int(p.get("index") or len(self._steps) + 1), "tool": str(p.get("tool") or ""),
                                    "ok": p.get("ok") is not False, "detail": str(p.get("detail") or "")[:200],
                                    "result_chars": int(p.get("result_chars") or 0)})
        elif kind == "sql":
            sql = str(p.get("sql") or "").strip()
            if sql and sql not in self._sql:
                self._sql.append(sql)
            self._last_sql = sql or self._last_sql
        elif kind == "columns":
            self._columns = [str(c) for c in (p.get("columns") or [])]
            if p.get("doors"):
                # the statement that just ran is the last one a `sql` frame named; a re-run replaces its entry
                self._doors = [e for e in self._doors if e["sql"] != self._last_sql]
                self._doors.append({"sql": self._last_sql, "doors": _strs(p.get("doors"))})
        elif kind == "rows":
            self._rows = list(p.get("rows") or [])
        elif kind == "chart_type":
            self._chart_type = str(p.get("chart_type") or "")
        elif kind == "chart_config":
            cfg = p.get("chart_config")
            self._chart_config = dict(cfg) if isinstance(cfg, dict) else {}
        elif kind == "headline":
            text = str(p.get("headline") or "")
            if text:
                self._headline, self._headline_final = text, True
        elif kind == "headline_delta":
            if not self._headline_final:
                self._headline = str(p.get("headline") or self._headline)
        elif kind == "narrative":
            # Deltas are display-only. The final answer can legitimately omit
            # a draft after grounding or removing a repetition of the title.
            self._narrative = str(p.get("narrative") or "")
        elif kind == "answer_parts":
            self._parts = [x for x in (p.get("parts") or []) if isinstance(x, dict) and x.get("kind")]
        elif kind == "answer_report":
            self._report(p.get("answer_report"))
        elif kind == "report":
            rep = p.get("report")
            if isinstance(rep, dict) and rep.get("headline") and not self._headline_final:
                self._headline, self._headline_final = str(rep["headline"]), True
        elif kind == "explore_report":
            rep = p.get("explore_report")
            if isinstance(rep, dict):
                if rep.get("headline") and not self._headline_final:
                    self._headline, self._headline_final = str(rep["headline"]), True
                self._summary = str(rep.get("conclusion") or rep.get("narrative") or self._summary)
        elif kind == "guard_receipt":
            receipt = {k: v for k, v in p.items() if k != "type"}
            if receipt:
                self._receipts.append(receipt)
                self._caveats.extend(_strs(receipt.get("caveats")))
                if receipt.get("caveat"):
                    self._caveats.append(str(receipt["caveat"]))
                self._caveats.extend(_strs(receipt.get("e1_messages")))
        elif kind == "tables_used":
            self._tables = _strs(p.get("tables") or p.get("tables_used"))
        elif kind == "followups":
            self._followups = _strs(p.get("questions") or p.get("followups"))
        elif kind == "mode":
            self._mode = self._mode or str(p.get("query_mode") or "")
        elif kind == "error":
            self._error = str(p.get("hint") or p.get("message") or p.get("error") or "the run failed")
        elif kind == "already_running":
            # Handed the run of this question already under way: that run's id — never this turn's own, which the
            # start frame named — and what the reader was told. The turn's answer only while nothing else answers it: a
            # conversation whose tool was handed the run goes on to answer in its own words, which replace it.
            self._handed_to = str(p.get("investigation_id") or self._handed_to)
            self._handed_said = str(p.get("already_running") or self._handed_said)
            if self._handed_said and not self._headline:
                self._headline = self._handed_said

    def _report(self, rep: Any) -> None:
        """A deep run's ``answer_report``: the finished sentence, its summary, and every
        caveat the phases and findings carried — the report's own words, never a summary
        this fold invented."""
        if not isinstance(rep, dict):
            return
        if isinstance(rep.get("follow_ups"), list):
            self._followups = _strs(rep["follow_ups"])[:3]
        if rep.get("headline"):
            self._headline, self._headline_final = str(rep["headline"]), True
        if rep.get("executive_summary"):
            self._summary = str(rep["executive_summary"])
        if rep.get("confidence"):
            self._confidence = str(rep["confidence"])
        self._caveats.extend(_strs(rep.get("data_gaps")))
        # A concluded answer's caveats are those of the results it cites — what the canvas shows
        # as chips — never a note on a result the answer did not draw ("every value in this
        # result is identical…" on an uncited one-row probe, the live Lux export, 2026-10-15).
        # A report that cites nothing (the phase script) keeps every phase's and finding's.
        cited = {str(e.get("finding_id")) for e in (rep.get("exhibits") or [])
                 if isinstance(e, dict) and e.get("finding_id")}
        for phase in rep.get("phases") or []:
            if not isinstance(phase, dict):
                continue
            findings = [f for f in (phase.get("findings") or []) if isinstance(f, dict)]
            if cited and not any(str(f.get("finding_id")) in cited for f in findings):
                continue
            self._caveats.extend(_strs(phase.get("caveats")))
            for finding in findings:
                if finding.get("trust_caveat") and (not cited or str(finding.get("finding_id")) in cited):
                    self._caveats.append(str(finding["trust_caveat"]))
        # P6 — the concluded answer's structure (P1): the figures it rests on, the results it
        # cites with their claims, and what it could not answer. A report without them (an
        # older run, the phase script) folds as before.
        self._figures = [Figure(label=str(f.get("label") or ""), value=str(f.get("value") or ""),
                                note=str(f.get("note") or ""))
                         for f in (rep.get("figures") or []) if isinstance(f, dict) and str(f.get("value") or "").strip()]
        self._gaps = " ".join(str(rep.get("gaps") or "").split())
        self._exhibits = _exhibits_of(rep, connection_id=self.connection_id)

    # ── the envelope ──
    def _named_main(self, grid: Grid) -> dict:
        """The main result's chart config with the names its cryptic columns read as: the cited
        result's with the same columns when there is one, else read from the statements that ran."""
        config = dict(self._chart_config or {})
        if "names" in config:
            return config
        same = next((e for e in self._exhibits if e.grid.columns == grid.columns
                     and "names" in (e.chart.chart_config or {})), None)
        if same is not None:
            config["names"] = same.chart.chart_config["names"]
            return config
        from pramanyx.answer.series_names import connection_metrics, cryptic, names_for
        if any(cryptic(c) for c in grid.columns) and self._sql:
            names = names_for(grid.columns, self._sql, metrics=connection_metrics(self.connection_id))
            if names:
                config["names"] = names
        return config

    def finish(self) -> AnswerEnvelope:
        from pramanyx.answer import disclosure
        # A refusal and its unsupported estimate can arrive in separate text fields.
        # Hold the prose before Markdown extraction, independently of measured rows.
        lead, narrative = self._headline, self._narrative or self._summary
        if disclosure.mixed_refusal(lead + "\n" + narrative):
            lead, narrative = disclosure.refusal_text(), ""
        head_text, lifted_h = lift_tables(lead)
        body, lifted_b = lift_tables(narrative)
        if "\n" in head_text:
            # The whole answer arrived as the headline (the converse path emits its prose
            # that way). The first line is the sentence; the REST is the body — never the
            # whole text again, or every door would open by saying the sentence twice
            # (measured on the first live receipt, 2026-09-23).
            headline = first_line(head_text)
            rest = _after_first_line(head_text)
            body = rest if not body else f"{rest}\n\n{body}".strip()
        else:
            headline = head_text
        lifted = lifted_h + lifted_b

        grid: Optional[Grid] = None
        if self._columns and self._rows:
            rows = _positional(self._columns, self._rows)
            if rows:
                grid = Grid(columns=self._columns, rows=rows)
        if grid is None:
            grid = next((g for g in lifted if not g.empty), None)

        chart = None
        if grid is not None:
            chart = ChartDecision(chart_type=self._chart_type or "auto",
                                  chart_config=self._named_main(grid))
        elif self._exhibits:
            # A door that takes "the grid once" (Slack) takes the first result the answer
            # rests on, captioned by its claim — the exhibit the canvas draws first.
            grid, chart = self._exhibits[0].grid, self._exhibits[0].chart

        caveats: list[str] = []
        for c in self._caveats:
            if c and c not in caveats:
                caveats.append(c)

        return AnswerEnvelope(
            question=self.question,
            headline=headline,
            body=body if body != headline else "",
            grid=grid,
            chart=chart,
            caveats=caveats,
            follow_ups=list(self._followups),
            figures=list(self._figures),
            exhibits=list(self._exhibits),
            gaps=self._gaps,
            parts=list(self._parts),
            provenance=Provenance(
                investigation_id=self._inv_id, receipt_id=self._receipt_id,
                connection_id=self.connection_id, session_id=self.session_id,
                mode=self._mode,
                confidence=self._confidence, sql=list(self._sql),
                tables_used=list(self._tables), guard_receipts=list(self._receipts),
                doors=list(self._doors),
                handed_to=self._handed_to if self._handed_said and self._headline == self._handed_said else "",
                path=dict(self._path),
                answered_by=dict(self._answered_by), period=dict(self._period),
                folded_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            ),
            error=self._error,
            lifted_tables=len(lifted),
        )


#: How many rows an exhibit carries on the envelope — the canvas's own cap for a finding.
EXHIBIT_ROWS = 50


def _named_config(finding: dict, columns: list[str], connection_id: str) -> dict:
    """The names a result's cryptic columns read as (`answer/series_names.py`): the finding's own
    when the analyst recorded them, else read now from its SQL — a run from before 2026-11-06.
    And what each column is (`column_units`, "currency:USD"), as a quick answer's chart carries it:
    an exhibit on a door that draws the envelope (the coworker) wrote a run's dollars as bare
    numbers the canvas, reading the finding, wrote with their sign (run 66d1a99a, 2026-12-10)."""
    config = dict(finding.get("chart_config") or {}) if isinstance(finding.get("chart_config"), dict) else {}
    units = finding.get("column_units")
    if isinstance(units, dict) and units and "column_units" not in config:
        config["column_units"] = {str(k): str(v) for k, v in units.items() if k in columns and v}
    if "names" not in config:
        from pramanyx.answer.series_names import connection_metrics, cryptic, names_for
        if any(cryptic(c) for c in columns) and finding.get("sql"):
            names = names_for(columns, [str(finding["sql"])],
                              metrics=connection_metrics(connection_id))
            if names:
                config["names"] = names
    return config


def _exhibits_of(rep: dict, *, connection_id: str = "") -> list[Exhibit]:
    """The results a concluded report cites (`exhibits`), in the order the answer reaches them,
    each with its claim, its rows (capped as the canvas caps them), the picture the finding
    wants, and the caveats of the phase that produced it. A cited id the report no longer holds
    (pruned) is left out, as the canvas leaves it out."""
    cited = [e for e in (rep.get("exhibits") or []) if isinstance(e, dict) and e.get("finding_id")]
    if not cited:
        return []
    by_id: dict[str, tuple[dict, dict]] = {}
    for phase in rep.get("phases") or []:
        if not isinstance(phase, dict) or phase.get("_hidden") or phase.get("phase_id") == "intake":
            continue
        for f in phase.get("findings") or []:
            if isinstance(f, dict) and f.get("finding_id") and str(f["finding_id"]) not in by_id:
                by_id[str(f["finding_id"])] = (f, phase)
    out: list[Exhibit] = []
    for e in cited:
        hit = by_id.get(str(e["finding_id"]))
        if not hit:
            continue
        f, phase = hit
        columns = [str(c) for c in (f.get("columns") or [])]
        rows = _positional(columns, list(f.get("rows") or [])[:EXHIBIT_ROWS]) if columns else []
        if not columns or not rows:
            continue
        claim = " ".join(str(e.get("claim") or "").split())
        out.append(Exhibit(claim=claim, grid=Grid(columns=columns, rows=rows, caption=claim),
                           chart=ChartDecision(chart_type=str(f.get("chart_type") or "auto"),
                                               chart_config=_named_config(f, columns, connection_id or str(rep.get("connection_id") or ""))),
                           caveats=[c for c in _strs(phase.get("caveats")) if c]))
    return out


def envelope_of_report(rep: Any, *, question: str = "") -> dict:
    """The envelope a reader of a STORED answer selects from: the one folded at the run's end,
    brought up to the report's own structure when the fold predates it.

    A run before P6 stored a version-1 envelope — no figures, no exhibits, no gaps — under a
    concluded report that carries all three (`2f8ad418`, 2026-10-15). The report is the
    record; the envelope is a projection of it, so a reader folds the projection the report
    supports today instead of serving the one made yesterday. The stream's provenance (its
    SQL, receipts, ids) is kept from the stored fold, which the report alone cannot supply.
    Nothing is written: a read never rewrites the row. ``{}`` for a report with no envelope
    and no structure to fold one from."""
    rep = rep if isinstance(rep, dict) else {}
    stored = rep.get("envelope") if isinstance(rep.get("envelope"), dict) else {}
    if not rep.get("exhibits"):
        return dict(stored)
    if stored.get("exhibits"):
        return _with_exhibit_units(stored, rep)
    folded = fold_frames([{"type": "answer_report", "answer_report": rep}],
                         question=question or str(stored.get("question") or "")).model_dump()
    if not stored:
        return folded
    out = dict(stored)
    # the structure AND the caveats are projections of the report; the provenance is the stream's
    for key in ("version", "figures", "exhibits", "gaps", "caveats"):
        out[key] = folded[key]
    if not out.get("grid"):
        out["grid"], out["chart"] = folded["grid"], folded["chart"]
    return out


def _with_exhibit_units(stored: dict, rep: dict) -> dict:
    """A stored envelope's exhibits, each with what its columns are (`column_units`) read from the
    report's finding of the same columns, when the fold predates carrying them. Nothing is
    written; an exhibit that already says, or has no finding to read, is left as stored."""
    units_of: dict[tuple, dict] = {}
    for phase in rep.get("phases") or []:
        for f in (phase.get("findings") or []) if isinstance(phase, dict) else []:
            if isinstance(f, dict) and isinstance(f.get("column_units"), dict) and f["column_units"]:
                units_of.setdefault(tuple(str(c) for c in f.get("columns") or []), f["column_units"])
    if not units_of:
        return dict(stored)
    out = dict(stored)
    exhibits = []
    for ex in stored.get("exhibits") or []:
        if not isinstance(ex, dict):
            exhibits.append(ex)
            continue
        chart = dict(ex.get("chart") or {}) if isinstance(ex.get("chart"), dict) else {}
        config = dict(chart.get("chart_config") or {}) if isinstance(chart.get("chart_config"), dict) else {}
        cols = tuple(str(c) for c in ((ex.get("grid") or {}).get("columns") or []))
        if "column_units" not in config and cols in units_of:
            config["column_units"] = dict(units_of[cols])
            chart["chart_config"] = config
            ex = {**ex, "chart": chart}
        exhibits.append(ex)
    out["exhibits"] = exhibits
    return out


def capped(envelope: Any, most: int) -> Any:
    """The envelope as a door that carries rows a few at a time hands it on (the MCP tools, an agent's door): the
    grid's first ``most`` rows, and — only when that is fewer than it had — ``grid.row_count``, the rows it had in all,
    so the reader is told the rest exist rather than left to think the grid ends there. The exhibits are already capped
    at the fold (`EXHIBIT_ROWS`). Anything that is not an envelope dict comes back as it was; nothing is changed in
    place."""
    if not isinstance(envelope, dict):
        return envelope
    grid = envelope.get("grid")
    rows = grid.get("rows") if isinstance(grid, dict) else None
    if not isinstance(rows, list) or len(rows) <= most:
        return envelope
    return {**envelope, "grid": {**grid, "rows": rows[:most], "row_count": len(rows)}}


def fold_frames(frames: Any, *, question: str = "", connection_id: str = "",
                session_id: str = "") -> AnswerEnvelope:
    """Fold an iterable of ``{"type": …, …}`` frame dicts — the test-facing entry."""
    folder = EnvelopeFolder(question=question, connection_id=connection_id,
                            session_id=session_id)
    for frame in frames:
        if isinstance(frame, dict) and frame.get("type"):
            folder.feed(str(frame["type"]), frame)
    return folder.finish()


# ── Whether an answer's guards were clean ──────────────────────────────────────

#: A receipt with one of these actions told the reader something was wrong or unproven with the query — a check fired
#: and no rewrite cleared it. The quick path's own vocabulary (routers/investigations.py `_receipt`). A rewrite
#: (`rewrote_sql`, `repaired_sql`) is not a warning: the query that ran is the one that passed.
WARNING_ACTIONS = frozenset({"flagged", "caveated", "caveated_headline", "hinted", "kept_original"})


def guards_clean(envelope: Any) -> bool:
    """Provably clean: an envelope is there, and it carries no caveat and no warning receipt. An answer filed before
    envelopes were cannot be vouched for, so it is not. ONE definition, read by every consumer that must not learn
    from a query the reader was warned about — the training corpus's bronze tier and the few-shot memory
    (PENDING items 23, 24)."""
    if not isinstance(envelope, dict):
        return False
    receipts = ((envelope.get("provenance") or {}).get("guard_receipts") or [])
    return not envelope.get("caveats") and not any(
        isinstance(r, dict) and r.get("action") in WARNING_ACTIONS for r in receipts)
