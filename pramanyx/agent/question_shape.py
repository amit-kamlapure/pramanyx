"""A question's SHAPE — the one word for its kind, decided from its words before any body runs.

Four shapes, and the same four everywhere a question's kind is named: the ``/ask`` door's
router, the model classifier it consults on the borderline, the analyst's roster and stopping
rule, the narrator's door, the frame's reading, the report and the trace.

* ``describe`` — asks to SEE the data: a figure, a ranking, a trend, a comparison across
  segments or periods. Answered by measuring what was asked and stating it.
* ``check`` — asks to VERIFY a property of the data or the model: do these keys join, are
  there duplicates or orphans, does one table agree with another, is a value ever null. It
  frames no metric, no window and no cause; it is answered with a verdict and the counts that
  carry it.
* ``diagnose`` — asks WHY, asks what to DO, or hunts WHERE value is weak or lost. An
  investigation: a period, a baseline, hypotheses, a cause named with its size.
* ``survey`` — asks for the LANDSCAPE: characterise, profile, map, how does X vary across …
  Many cuts of one scene; the explore wave when it is available.

Until 2026-10-15 there were two vocabularies for this one concept. The quick router's model
classifier spoke the body it would dispatch to (``direct`` / ``investigate`` / ``explore``) and
the Agent turn spoke its own shape (``describe`` / ``diagnose``), and the same question was
read differently at the two doors: "Do Event and Platform really join on these keys?"
(LuxExperience d14f276b) was "investigate" to one and "diagnose" to the other, and the deep
body framed a metric, a date and a window for a yes/no about a join. The four body modes —
``direct``, ``investigate``, ``explore``, ``final_text`` — are frozen persisted identities
(`docs/GLOSSARY.md`, "Names that are frozen"); they are no longer the word for a question's
kind. They are derived from the shape and the depth by :func:`body_for`.

The decision is code-first. :func:`question_shape` reads the question's words; its rules are
conservative in the direction that has been paid for (only a clear ask to read is a describe,
only a check's own words make a check), and ``default`` is what a caller gets when no rule
fires: the Agent keeps its investigation (``"diagnose"``), the router asks the model
(``None``). A shape is decided ONCE per turn and carried into the body
(``run_analyst(shape=…)``), so the trace, the roster and the report never disagree with the
route.

This module imports nothing heavy on purpose: the router reads it on every ``/ask`` turn.
"""
from __future__ import annotations

import re
from typing import Literal, Optional

Shape = Literal["describe", "check", "diagnose", "survey"]

#: The shapes, in the order a reader meets them. The menu every shape decision is recorded
#: against (`learning.decisions`, site ``ask.shape``) — derived from here, never hand-listed.
SHAPES: tuple[str, ...] = ("describe", "check", "diagnose", "survey")

#: A question's shape → the body mode that serves it at a given depth. The modes are the four
#: frozen ``STRUCTURAL_MODES``; ``final_text`` (a knowledge answer) is chosen later, by the
#: graph, when a describe is definitional and the knowledge base holds it.
_BODY: dict[tuple[str, str], str] = {
    ("describe", "quick"): "direct", ("describe", "deep"): "investigate",
    ("check", "quick"): "direct", ("check", "deep"): "investigate",
    ("diagnose", "quick"): "direct", ("diagnose", "deep"): "investigate",
    ("survey", "quick"): "direct", ("survey", "deep"): "explore",
}


def body_for(shape: str, depth: str = "deep") -> str:
    """The frozen body mode a shape runs as at ``depth``. A describe or a check at ``deep`` is
    the analyst keeping its frame with more budget (``investigate`` is the door, not the
    reading); a survey at ``deep`` is the explore wave; anything quick is ``direct``."""
    return _BODY.get((shape, depth), "investigate" if depth == "deep" else "direct")


def default_depth(shape: str) -> str:
    """The depth a shape takes when nothing forces one: a describe or a check is answered quickly,
    a diagnosis or a survey takes the deep body. Agent versus Quick is depth only — a check or a
    describe keeps its frame at ``deep`` and gets more budget."""
    return "deep" if shape in ("diagnose", "survey") else "quick"


#: The stopping rule for a check, stated once for every body that answers one — the analyst's
#: system prompt (`analyst._check_rules`) and the conversation's (`converse_tools`).
CHECK_RULE = (
    "This question asks you to VERIFY a property of the data — whether keys join, whether rows "
    "match, whether values are present, unique or consistent — not to measure a business figure "
    "or to explain a movement. STOPPING RULE: decide what would make the answer yes or no, "
    "measure exactly that with counts (rows, matches, orphans, duplicates, nulls — one query can "
    "carry several), and stop when the verdict is evidenced. Frame no metric, no period and no "
    "baseline, and look for no cause or anomaly the question did not ask about."
)


def shape_for_body(mode: str) -> str:
    """The shape a frozen body mode implies, for a caller that has only the mode — a pinned
    starter, a manifest override, a checkpointed run. The inverse of :func:`body_for` where
    one exists; ``direct`` reads as a describe."""
    return {"direct": "describe", "final_text": "describe", "investigate": "diagnose",
            "explore": "survey"}.get(mode, "diagnose")


# ── The rules, in the order they are read ───────────────────────────────────────────────────

#: Words that ask WHY — for a cause, a driver or an explanation. Narrower than the intake's
#: cause-words class on purpose: "which months grew or shrank the most" asks WHAT moved, which is
#: still a question about the data, and that class counts "grew" as a cause.
_ASKS_WHY_RE = re.compile(
    r"\b(why|reasons?|caus\w*|drove|drive[sn]?|driv(?:er|ers|ing)|behind|explain\w*|"
    r"contribut\w*|attribut\w*|responsible|root)\b", re.I)
#: Words that ask what to DO about the data, or where something is wrong in it.
_ASKS_ADVICE_RE = re.compile(
    r"\b(should|optimi[sz]\w*|improve\w*|recommend\w*|opportunit\w*|anomal\w*|unusual|"
    r"reduce)\b|\bhow (?:can|could|should) we\b", re.I)
#: Cross-sectional "where/which is weakest / where are we losing money" questions — these ask
#: WHICH SEGMENT, so they run a dimensional weakness scan. They do NOT imply the data has no time
#: axis; whether one exists is resolved from the schema, not from the question.
_DIAGNOSTIC_RE = re.compile(
    r"where are we losing|losing money|\b(where|which|what)\b[^?]*\b(losing|lose|lost|leak\w*|"
    r"weak\w*|worst|lowest|underperform\w*|hurting|dragging|bleeding|inefficien\w*)\b",
    re.IGNORECASE,
)
#: The ask to read the data: a question word, or a request to see or compare it.
_ASKS_TO_READ_RE = re.compile(
    r"\b(what|what's|which|who|when|where|how (?:many|much|long|often|has|have|had|did|does|"
    r"do|is|are|was|were)|show|list|give me|display|compare|rank)\b", re.I)
#: The ask to VERIFY a property of the data or the model — do these keys join, are there duplicates
#: or orphans, does one table agree with another, is a value ever null or out of range — in a
#: check's own words. Customers who "joined in March" name no key and are not one. Conservative,
#: like the read-ask: a question that could be read either way keeps the investigation.
_ASKS_TO_VERIFY_RE = re.compile(
    r"\b(?:verif\w*|validat\w*|confirm(?:s|ed)?\s+(?:that|whether|if)|sanity[- ]check\w*|"
    r"check(?:s|ed|ing)?\s+(?:whether|that|if|for)|is\s+it\s+true|"
    r"really\s+(?:join|match|agree|correspond|belong|exist)\w*|"
    r"duplicat\w*|dupes?|orphan\w*|nulls?|missing\s+(?:values?|rows?|keys?|ids?|records?)|"
    r"uniqueness|unique\s+(?:keys?|ids?|values?)|referential\s+integrity|(?:foreign|primary|join)\s+keys?|"
    r"join(?:s|ed|ing)?\s+(?:on|to|with|cleanly|correctly|properly)|"
    r"(?:match(?:es)?|agree(?:s)?|line\s+up|reconcil\w*|consistent)\s+(?:with|to|between|on|across|each\s+other)|"
    r"out\s+of\s+range|invalid|malformed|data\s+quality|integrity)\b", re.I)

#: A genuinely BROAD question — "characterize / profile / map the landscape / how does X vary
#: across …" — is answered best by many independent cuts of one scene, not one investigation.
#: Deterministic (no model in the routing decision — the R4 ablation lesson), and it yields to
#: a why: "explore why churn is rising" asks for a cause.
_WIDE_MARKERS = (
    "overview of", "an overview", "give an overview", "high-level view", "high level view",
    "landscape", "lay of the land",
    "characteristics of", "characteristic of", "characterize", "characterise",
    "profile of", "profile the", "a profile of",
    "what patterns", "patterns in", "any patterns",
    "explore the", "explore our", "explore how", "exploring the", "explore ",
    "map out", "map of the",
    "vary with", "varies with", "vary across", "varies across",
    "segment the", "segment our", "customer segments", "what segments", "which segments",
    "what factors", "which factors", "factors that",
    "optimal ", "sweet spot", "break-even", "break even", "what is a good",
)


def asks_for_comparison(question: str) -> bool:
    """An independent comparison or breakdown can have a supporting verification clause.

    Keep "show duplicate keys by source" a check, but let "verify the keys,
    then show volume by source" retain its requested measurement.
    """
    for clause in re.split(r"[;!?\n]|[.,]\s+|\b(?:and|then|also)\b", question or "", flags=re.I):
        if _ASKS_TO_VERIFY_RE.search(clause):
            continue
        if re.search(r"\b(?:compare|rank|break down)\b", clause, re.I):
            return True
        if (re.search(r"\b(?:show|give|display|calculate|compute|plot|visuali[sz]e|chart|what|how much)\b", clause, re.I)
                and re.search(r"\b(?:by|for each|per|across|versus|vs|breakdown)\b", clause, re.I)):
            return True
    return False


def asks_for_decomposition(question: str) -> bool:
    """An explicit numerical breakdown is still required when a second clause checks data quality."""
    return bool(re.search(r"\b(?:decompose|decomposition of|break down|split)\b"
                          r"[^.!?\n]{0,85}\b(?:change|increase|decrease|decline|difference|delta|variance)\b",
                          question or "", re.I))


def is_diagnostic_question(q: str) -> bool:
    """Cross-sectional 'where/which is weakest / where are we losing money' — asks WHICH SEGMENT, so
    the investigation runs a dimensional weakness scan."""
    return bool(_DIAGNOSTIC_RE.search(q or ""))


#: An open ask for what the data shows — what is interesting, notable or trending, an overview — rather than one figure
#: (2026-11-27). "Show me interesting trends and facts in the data set" read as a describe, and the intake squeezed it
#: into one metric on one table: web events by browser in one run, revenue by category in the next.
_OPEN_RE = re.compile(
    r"\b(interesting|notable|noteworthy|stands? out|stood out|insights?|highlights?|surpris\w*|"
    r"overview|what(?:'s| is) (?:going on|happening|new)|anything (?:unusual|odd|important)|"
    r"what should i know|key (?:facts|trends|numbers|metrics)|trends and facts|tell me about (?:the|my|our) "
    r"(?:data|business|dataset|data ?set))\b", re.I)


def is_open(question: str) -> bool:
    """An open ask for what the data shows, not one figure — answered from the governed metrics first
    (`agent/landscape.py`)."""
    return bool(_OPEN_RE.search(question or ""))


def is_wide(question: str) -> bool:
    """Deterministically: is this a broad *landscape* question? Yields to a causal 'why' — a
    cause is an investigation, never a landscape scan — so a real investigation is never
    re-routed away. The causal words are the complexity assessment's own (`agent/complexity.py`),
    so the router's depth signal and the shape's yield read one lexicon."""
    from pramanyx.agent.complexity import causal_hits
    q = (question or "").strip().lower()
    if not q:
        return False
    if causal_hits(q):
        return False
    # Imperative "Profile our / characterize the …" — the leading verb IS the landscape ask.
    if q.startswith(("profile ", "characterize ", "characterise ")):
        return True
    return any(m in q for m in _WIDE_MARKERS) or is_open(q)


#: How a question that asks what a TERM means begins. The glossary shortcut's own opener, unchanged.
_ASKS_MEANING_OPENER_RE = re.compile(
    r"^\s*(what is|what are|what does|define|explain|meaning of)\b", re.I)
#: The words of a question that asks for FIGURES, however it begins: a cut, a ranking, a count, a
#: period, a cause. "What is GMV?" has none; "What is total GMV by order status?" has two.
_ASKS_FOR_FIGURES_RE = re.compile(
    r"\b(by|per|for each|each|across|over|between|versus|vs|compar\w*|top|bottom|highest|lowest|best|"
    r"worst|most|least|rank\w*|trend\w*|total|sum|count|number of|how many|how much|average|avg|"
    r"median|share of|current\w*|today\w*|yesterday|this|last|past|previous|latest|since|during|"
    r"month\w*|quarter\w*|year\w*|week\w*|daily|show|list|which|break\s?down|caus\w*|why|"
    r"analysis|value of|\d{4})\b", re.I)
#: A term is a few words. A question that runs longer is asking about the data, not for a meaning.
_TERM_WORDS = 6


#: A question about what the connection HOLDS — its schemas, datasets, tables — rather than about the data in them
#: (R14b): "What schemas and tables are there?", "List the datasets", "Which tables do we have?". The words of a figure
#: ("how many orders", "rows by table") are not this: a count of rows is a question for the data.
_CATALOG_NOUN = r"(?:schemas?|datasets?|tables?|databases?|catalog(?:ue)?s?)"
_ASKS_CATALOG_RE = re.compile(
    rf"^\s*(?:(?:please|can you|could you|would you)\s+)?(?:"
    rf"(?:what|which)\s+(?:\w+\s+){{0,2}}{_CATALOG_NOUN}\b(?:\s+and\s+{_CATALOG_NOUN})?\s+"
    rf"(?:are\s+there|exist|do\s+(?:we|i|you)\s+have|are\s+(?:available|in\s+(?:here|this|the)\b)|can\s+(?:i|we|you)\s+(?:see|query|use|read))"
    rf"|(?:list|show|name)(?:\s+me)?\s+(?:all\s+|every\s+|the\s+)*(?:\w+\s+)?{_CATALOG_NOUN}\b(?:\s+and\s+{_CATALOG_NOUN})?\s*"
    rf"(?:$|[?.!]|(?:in|on|of|you\s+can|available)\b)"
    rf")", re.I)


def asks_for_figures(question: str) -> bool:
    """Whether the question contains a cue for a measured answer."""
    return bool(_ASKS_FOR_FIGURES_RE.search(question or ""))


def asks_what_the_catalog_holds(question: str) -> bool:
    """Whether ``question`` asks which schemas or tables the connection holds — answered from the platform's catalog
    (`converse_tools.list_tables`), never by a statement: the pipeline wrote one of literals naming three tables of
    seven (theLook, 2026-12-10), and before that the conversation read `INFORMATION_SCHEMA.SCHEMATA`, which lists what
    the service account sees rather than what the connection may read. A question for figures is not one."""
    q = (question or "").strip()
    if not _ASKS_CATALOG_RE.match(q):
        return False
    return not re.search(r"\b(?:how many|count|number of|rows?\s+(?:by|per)|revenue|orders?\s+(?:by|per))\b", q, re.I)


def asks_what_a_term_means(question: str) -> bool:
    """Whether ``question`` asks what a TERM means — "What is GMV?", "Define take rate" — and
    not for figures that happen to be asked for with the same first words.

    The chat path answers a definitional question from the glossary without running anything.
    Its test was the opener alone — ``^(what is|what are|…)`` — which is how most questions for
    FIGURES begin too. Measured 2026-11-13 on the 500 most recent stored turns: 25 distinct
    questions matched the opener and every one of them asked for figures ("What is total GMV by
    order status?", "What are the top 10 products by revenue?"); two were answered with three
    glossary entries about marketplaces and restaurant take rates, and no query. The opener
    stays; a question that also names a cut, a ranking, a count, a period or a cause, or that
    runs past a term's length, is not definitional."""
    q = (question or "").strip()
    opener = _ASKS_MEANING_OPENER_RE.match(q)
    if not opener:
        return False
    rest = q[opener.end():]
    if asks_for_figures(rest):
        return False
    term = re.sub(r"\b(a|an|the|our|mean|means|stand for|stands for|is|are)\b", " ", rest, flags=re.I)
    return 0 < len(re.findall(r"[A-Za-z0-9][\w'%-]*", term)) <= _TERM_WORDS


def question_shape(question: str, *, default: Optional[str] = "diagnose") -> Optional[str]:
    """The shape of ``question`` — ``"describe"``, ``"check"``, ``"diagnose"`` or ``"survey"`` —
    read from its words, or ``default`` when no rule fires.

    The rules, in order. Asking why outranks everything: "explore why churn is rising" and
    "why are there orphan returns" are investigations. A landscape ask is a survey. Asking
    what to do, or hunting where value is weak or lost, is a diagnosis. A check's own words
    make a check. A clear ask to read the data is a describe. Everything else is ``default``:
    the Agent turn passes ``"diagnose"`` (an unclear question keeps the investigation it
    always had — measured 2026-09-29 on five theLook questions, the cost of the other error
    was a writer replacing a table of ten centres with speculation); the ``/ask`` router passes
    ``None`` and asks the model classifier, which speaks these same four words.

    Measured 2026-10-15 on LuxExperience (d14f276b): "Do Event and Platform really join on these
    keys?" fell to diagnose, and the intake invented a metric, a date and a window for it; the
    quick path answered the same question in one step with a verdict."""
    q = question or ""
    # Asking for a caveat about inference does not ask for causal attribution.
    # Only remove the caveat for routing. The analyst sees the full request.
    if _ASKS_TO_READ_RE.search(q):
        q = re.sub(r"\b(?:explain\s+)?why (?:this|that|it|the (?:comparison|difference|gap|association)) "
                   r"(?:does not|doesn['’]t|cannot|can['’]t) (?:prove|establish|imply|show) "
                   r"(?:causation|causality|a causal (?:effect|link|relationship))\b", "", q, flags=re.I)
    if _ASKS_WHY_RE.search(q):
        return "diagnose"
    if is_wide(q):
        return "survey"
    if _ASKS_ADVICE_RE.search(q) or is_diagnostic_question(q):
        return "diagnose"
    if asks_for_decomposition(q):
        return "describe"
    # In a measurement request, a non-null filter defines the population.
    # Keep other check words (including explicit requests to verify the filter).
    read = _ASKS_TO_READ_RE.search(q)
    check_text = re.sub(r"\b(?:non[-‑ ]|not\s+)null\b", " ", q, flags=re.I) if read else q
    if _ASKS_TO_VERIFY_RE.search(check_text):
        return "describe" if asks_for_comparison(check_text) else "check"
    if read:
        return "describe"
    return default


def shape_reading(shape: Optional[str]) -> str:
    """What the route says of a shape, in the reader's words — the one copy the receipt, the
    trace and the quick body's reason line draw from."""
    return {
        "describe": "measuring what was asked",
        "check": "checking the data directly — a verdict and its counts",
        "diagnose": "this asks for a cause, a weakness or what to do",
        "survey": "mapping this out as a landscape scan",
    }.get(shape or "", "")
