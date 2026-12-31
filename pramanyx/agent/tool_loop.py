"""The tool-choosing loop — Layer 3's engine, and the first one in this repo.

Every LLM call pramanyx has ever made was one shot: ask for a shape, get it back. An
agent turn is different in kind — the model may need to look something up before it
can answer, and then look up something else because of what it found. That is a loop,
and no loop existed anywhere in the codebase.

What this is NOT is a router. The model chooses which tool the conversation needs; it
never decides whether a query is safe or correct. Every guard stays inside the tool
body, which is the inversion the whole plan rests on: an LLM picking a pipeline is a
conversation decision, an LLM approving SQL is not.

Three failure modes are values, never exceptions (P2). A model that names a tool that
does not exist, one that emits arguments that will not parse, and a tool body that
raises are all things the model can recover from IF it is told. Raising instead ends
the turn on a technicality and throws away the work already done; the model is told,
and gets to try something else.
"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from pramanyx.kernel import stage_timer
from pramanyx.llm.provider import LLMProvider, ToolTurn

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ToolSpec:
    """One tool the model may choose.

    ``description`` is the routing policy (P3): there is no intent classifier, so what
    the docstring says is the entire basis on which the model picks. ``run`` receives
    the parsed arguments and returns anything JSON-serialisable.
    """
    name: str
    description: str
    parameters: dict
    run: Callable[[dict], Any]
    #: A tool whose successful result IS the turn's answer (the analyst's `conclude`): the
    #: loop ends on it, with the result as `LoopResult.conclusion`, instead of asking again.
    #: The result must be a dict carrying ``concluded: True`` and ``answer``; a dict without
    #: them (a refused conclusion, with its reason) goes back to the model like any result.
    concludes: bool = False

    def as_wire(self) -> dict:
        return {"type": "function",
                "function": {"name": self.name, "description": self.description,
                             "parameters": self.parameters}}


@dataclass
class LoopStep:
    """One turn, recorded. The route receipt Wave 6 measures is built from these."""
    tool: str
    arguments: dict
    ok: bool
    detail: str = ""
    #: Characters this step's tool result added to the conversation.
    result_chars: int = 0
    #: Characters of history sent to the model on the turn that PRODUCED this step.
    #: The interesting one: history is re-sent whole on every turn, so a result
    #: fetched once is paid for again on each later turn. That re-sending — not any
    #: repeated query — is what 4.3's handles actually remove.
    prompt_chars: int = 0
    #: The tool ran and said no — a change it would not make, a setting it does not have — with its reason in `detail`
    #: (2026-11-20: a chart tool refused seven times in one turn while the model guessed other names for a setting).
    refused: bool = False


@dataclass
class LoopResult:
    answer: Optional[str]
    steps: list[LoopStep] = field(default_factory=list)
    #: Why the loop ended: "answered" (the model produced text) | "budget_answered" (it
    #: spent every step, then wrote the answer up on the tool-free closing request) |
    #: "budget" (it spent every step and had nothing to say even then) | "silent" (it
    #: returned neither a tool call nor text, twice — a stall, and deliberately NOT the
    #: same thing as running out of budget, because telling a user to narrow their
    #: question is wrong advice when the turn stopped after one step of eight) |
    #: "concluded" (a concluding tool returned the answer — `conclusion` holds it).
    stop_reason: str = "answered"
    #: The concluding tool's result, when the turn ended on one; None otherwise.
    conclusion: Optional[dict] = None

    @property
    def used_tools(self) -> bool:
        return bool(self.steps)

    @property
    def injected_chars(self) -> int:
        """Total tool-result characters sent to the model across the whole turn.

        Not the sum of result sizes — the sum of what was RE-SENT. A 40 KB result
        fetched on step 1 of a 5-step turn is transmitted 4 more times. This is the
        quantity a handle registry would replace with a preview plus an id, and it is
        the half of 4.3's pre-check that repeat-counting never measured.
        """
        return sum(s.prompt_chars for s in self.steps)

    @property
    def reinjection_ratio(self) -> float:
        """`injected_chars` over the bytes actually fetched. 1.0 means nothing was ever
        re-sent; 3.0 means the average result rode along three times. Handles are worth
        building when this is high, EVEN IF no query is ever repeated."""
        fetched = sum(s.result_chars for s in self.steps)
        return (self.injected_chars / fetched) if fetched else 0.0


def _budget(provider: LLMProvider) -> int:
    """Loop ceiling from the model's own profile, never a module constant."""
    from pramanyx.llm.profile import profile_for
    return profile_for(provider.role).tool_loop_steps


def _complete_patiently(provider: "LLMProvider", system: str, asked: str, wire: list, history: list, *,
                        finish_now: Optional[Callable[[], bool]], record: Callable[..., None],
                        sleep: Callable[[float], None] = time.sleep) -> Optional[ToolTurn]:
    """One model turn, asked again after a rate limit (`llm.provider.patiently`); each wait is a step the person sees.
    None when they press Wrap up during a wait — the loop then writes up what it has."""
    from pramanyx.llm.provider import patiently

    def waiting(wait: float, n: int, of: int) -> None:
        record(LoopStep(tool="(waiting)", arguments={}, ok=False,
                        detail=f"The model provider is limiting requests; asking again in {wait:.0f}s "
                               f"(wait {n} of {of})."))
    return patiently(lambda: provider.complete_with_tools(system, asked, wire, history=history or None),
                     on_wait=waiting, finish_now=finish_now, sleep=sleep)


def run_tool_loop(provider: "LLMProvider", system: str, question: str, tools: "list[ToolSpec]", **kw) -> "LoopResult":
    """One agent turn — the loop below — always under a run: the caller's, or one of its own when it opened none (a
    sheet's chat, a dashboard draft). An agent's model calls are never filed under no run (`obs/own_run.py`)."""
    from pramanyx.obs.own_run import own_run
    with own_run("agent_loop", f"{kw.get('site') or 'converse.tool'}: {question}", conn_id=kw.get("conn_id") or "") as trace:
        if not kw.get("trace_id"):
            kw["trace_id"] = trace
        return _run_tool_loop(provider, system, question, tools, **kw)


def _run_tool_loop(
    provider: LLMProvider,
    system: str,
    question: str,
    tools: list[ToolSpec],
    *,
    max_steps: Optional[int] = None,
    on_step: Optional[Callable[[LoopStep], None]] = None,
    conn_id: str = "",
    trace_id: str = "",
    inv_id: str = "",
    site: str = "converse.tool",
    replay_args: Optional[dict] = None,
    stop_check: Optional[Callable[[str], Optional[str]]] = None,
    preface: str = "",
    finish_now: Optional[Callable[[], bool]] = None,
    change_scope: Optional[Callable[[], bool]] = None,
) -> LoopResult:
    """Run one converse turn to an answer, or until the budget runs out.

    The loop is deliberately dumb about content: it dispatches what the model asked
    for, hands back what the tool returned, and asks again. Everything that makes an
    answer trustworthy lives inside the tools.

    ``on_step`` is called with each :class:`LoopStep` the instant it is recorded — the
    turn's only progress seam. A streaming caller needs it for two things a returned
    ``LoopResult`` cannot give: frames while the turn is still running, and a
    CANCELLATION checkpoint (raise from the callback and the loop unwinds), which is
    what stops a departed client from paying for the remaining provider round-trips.
    Default ``None`` so every existing caller — the ten-turn receipt included — runs
    the identical code path it ran before.

    ``conn_id`` / ``trace_id`` / ``inv_id`` are provenance for the decision records this
    loop writes, and nothing else reads them. They default to empty so a caller that does
    not have a run around it is unchanged; a caller that does should pass them, because a
    tool pick recorded without its connection cannot be attributed to the roster and
    schema the model was actually choosing against.

    ``site`` names WHICH decider this is, and it matters because this loop has two callers
    with different rosters: `converse_tools.converse` (38 tools) and `analyst.run_analyst`
    (11). The site was a hardcoded ``"converse.tool"`` literal here until 2026-09-21, so
    every analyst pick was filed under the conversational label — measured on the live
    corpus that was **46 of 58 rows, 79%**, and the two are discriminable only by an
    accident of roster size (the 38-entry menu carries ``delegate_task``; the 11-entry one
    does not). A corpus whose site column answers "which decider" wrongly cannot be
    segmented by decider at all, which is what every judgment measurement over it needs.
    The default stays ``"converse.tool"`` so a caller that has not been updated keeps the
    label its rows already carry rather than silently starting a third population.

    ``stop_check`` reads an answer the model stopped with and returns why it is not one yet,
    or None. Its reason goes back to the model ONCE per turn, with the draft, while two calls
    remain to re-measure and answer again; a second stop is the answer. ``None`` (every caller
    but the analyst) leaves the loop exactly as it was.

    ``preface`` is what the caller measured before the first step — tool results the model did not
    ask for and must still read as results. It rides the question's own message, never as a tool
    call the model did not make (see `_exchange`); the decision records keep the bare question.
    Empty (every caller but the analyst) leaves the loop exactly as it was.

    ``finish_now`` says the person wants the answer from what is in hand (Answer now): it is read before each step, and
    once true the loop takes no further step and goes to the tool-free closing request the budget's end goes to.
    """
    by_name = {t.name: t for t in tools}
    wire = [t.as_wire() for t in tools]
    # JD-4 — a fingerprint of what the decider was shown. `system` is built once by the
    # caller and never mutated across steps, so one fingerprint covers the whole turn. It is
    # metadata (irreversible) and rides every decision row; see `_prompt_sha256`.
    prompt_fingerprint = _prompt_sha256(system)
    # The decision-record menu: SORTED, so the option order (and therefore each label
    # index) is stable across turns regardless of roster assembly order. Only real
    # menus are recorded — one tool is not a choice.
    menu = sorted(by_name)
    budget = max_steps if max_steps is not None else _budget(provider)
    history: list[dict] = []
    steps: list[LoopStep] = []
    # One nudge per turn. A model that goes silent twice is not stalling on a
    # formatting slip, and re-asking would spend the whole budget on silence.
    nudged = False
    held = False                  # one hand-back of an answer `stop_check` refused, likewise
    # A tool that refused twice is not tried a third time, and the same call made three times is told to change course
    # (the coworker's shell reminds at 3, 5 and 8 identical calls; here a refusal is the stronger signal, so it binds).
    refusals: dict[str, int] = {}
    same: dict[str, int] = {}

    def _record(step: LoopStep, *, result: Any = None, elapsed_ms: Optional[float] = None) -> None:
        """Append, announce and RECORD, together. Four branches record a step and all
        four must reach the caller — a progress seam that only reports the SUCCESSFUL
        branch would show a turn recovering from nothing — and all four land in the
        session log as one `step` event (TJ-2), so the trajectory a run leaves behind
        has every step the loop took, not only the ones that ran a tool."""
        steps.append(step)
        _emit_step(len(steps), step, result=result, elapsed_ms=elapsed_ms,
                   site=site, conn_id=conn_id, trace_id=trace_id)
        if on_step is not None:
            on_step(step)

    asked = f"{question}\n\n{preface}" if preface else question
    for call_index in range(budget):
        if change_scope and change_scope():
            return LoopResult(answer=None, steps=steps, stop_reason="scope_changed")
        if finish_now is not None and finish_now():
            break
        if len(tools) != len(by_name):
            # a tool added to the roster mid-turn (`tool_groups.more_tools`): on the wire from this step
            by_name = {t.name: t for t in tools}
            wire = [t.as_wire() for t in tools]
            menu = sorted(by_name)
        started = time.monotonic()
        turn = _complete_patiently(provider, system, asked, wire, history, finish_now=finish_now,
                                   record=_record)
        # Classify after the call. A tool name comes from the model, so
        # never interpolate it (or the prompt) into a timing key.
        choice = turn.tool_call.name if turn and turn.chose_tool else None
        phase = ("sql_generation" if choice == "run_sql" else
                 "conclusion" if choice == "conclude" or (turn and turn.text and not choice)
                 else "planning")
        stage_timer.record("analyst." + phase, time.monotonic() - started)
        if change_scope and change_scope():
            return LoopResult(answer=None, steps=steps, stop_reason="scope_changed")
        if turn is None:
            break                 # the person asked for the answer while the provider was making us wait

        if turn.malformed:
            # The model DID choose — it just wrote the arguments badly. Telling it so is
            # what lets it retry; silence would read as "the tool returned nothing".
            _record(LoopStep(tool="?", arguments={}, ok=False, detail=turn.malformed))
            history.extend(_exchange(None, f"Your tool arguments could not be parsed: "
                                           f"{turn.malformed}. Try again with valid JSON."))
            continue

        if not turn.chose_tool:
            if (turn.text or "").strip():
                # Handed back once, with the draft, when the caller says it is not an answer
                # yet — and only while a call to re-measure and one to answer remain.
                why = (stop_check(turn.text) if stop_check is not None and not held
                       and budget - call_index - 1 >= 2 else None)
                if why:
                    held = True
                    _record(LoopStep(tool="(answer held)", arguments={}, ok=False, detail=why[:300]))
                    history.extend([{"role": "assistant", "content": turn.text},
                                    {"role": "user", "content": why}])
                    continue
                return LoopResult(answer=turn.text, steps=steps, stop_reason="answered")
            # The model chose no tool AND wrote nothing. Returning that as an answer
            # hands the caller an empty string it can only report as a failure — and
            # observed live, it does: a question whose tables were sitting in the
            # `list_tables` result it had just been given came back "I ran out of
            # steps" after ONE step of a budget of eight.
            #
            # Silence is not a decision, so it does not end the turn. Say so and let
            # the model spend another step — it still cannot exceed the budget, and
            # the nudge names the two ways out so a second silence is a real choice
            # rather than a stall. Recorded as a step so the turn's cost stays honest.
            if nudged:
                return LoopResult(answer=None, steps=steps, stop_reason="silent")
            nudged = True
            _record(LoopStep(tool="(none)", arguments={}, ok=False,
                             detail="model returned neither a tool call nor text"))
            history.extend(_exchange(
                None,
                "You returned neither a tool call nor an answer. Either call one of the "
                "available tools, or answer the question directly in plain text using "
                "what the previous tool results already gave you."))
            continue

        call = turn.tool_call
        assert call is not None       # chose_tool is exactly this check
        spec = by_name.get(call.name)
        if spec is None:
            # A hallucinated tool name. Naming the real ones back is cheaper than a
            # wasted step, and the model almost always corrects on the next turn.
            offered = ", ".join(sorted(by_name)) or "(none)"
            _record(LoopStep(tool=call.name, arguments=call.arguments, ok=False,
                             detail="no such tool"))
            history.extend(_exchange(call, f"No tool named {call.name!r}. Available: {offered}."))
            continue

        # A concluding tool is never stopped for its refusals: its "no" is a draft to fix, and it ends the turn itself on
        # its last try (`analyst.CONCLUDE_TRIES`). Stopping it told the model to say what "cannot be done" — and every
        # answer it refused twice opened "I couldn't finalize the report in the required format" (2026-11-27).
        if refusals.get(call.name, 0) >= REFUSALS_BEFORE_STOP and not spec.concludes:
            _record(LoopStep(tool=call.name, arguments=call.arguments, ok=False, refused=True,
                             detail=f"Not run: it refused {REFUSALS_BEFORE_STOP} times already this turn."))
            history.extend(_exchange(call, STOP_AFTER_REFUSALS + _budget_note(len(steps), budget)))
            continue

        _t0 = time.monotonic()
        try:
            result = spec.run(call.arguments)
            ok, payload = True, _as_text(result)
        except Exception as exc:
            # A tool that raises is a RESULT — "that query failed, here is why" is
            # something the model can act on. Letting it propagate would end the turn
            # and discard every step already paid for.
            logger.warning("tool_loop: %s raised (%s)", call.name, str(exc)[:200])
            ok, payload = False, f"{type(exc).__name__}: {exc}"
            result = None
        said_no = refusal_of(result) if ok else ""
        if said_no:
            refusals[call.name] = refusals.get(call.name, 0) + 1
        _record(LoopStep(tool=call.name, arguments=call.arguments, ok=ok,
                         detail=said_no if said_no else ("" if ok else payload),
                         result_chars=len(payload),
                         prompt_chars=_history_chars(history), refused=bool(said_no)),
                result=result, elapsed_ms=(time.monotonic() - _t0) * 1000.0)
        if call.name == "query_metric" and said_no and result.get("clarify_relationship") is True:
            return LoopResult(answer=said_no, steps=steps)
        # One decision record per executed choice: the menu the model picked from, what
        # it picked, and whether the pick ran clean. The context is a routing glimpse
        # (step position, the previous pick and how it went, the question) — never tool
        # results, which belong to the session log. Hallucinated names are skipped: a
        # pick that was not on the menu is a model failure, not a selection example.
        if len(menu) >= 2:
            prev = steps[-2] if len(steps) >= 2 else None
            from pramanyx.learning.decisions import record_decision
            decision_id = record_decision(
                site,
                f"step {len(steps)} | last {prev.tool + (' ok' if prev.ok else ' error') if prev else '(start)'}"
                f" | {question}",
                menu, chosen=call.name, source="llm",
                # TJ-3 (2026-09-26): "the tool did not raise" is liveness, not quality — unlabeled.
                outcome="unlabeled" if ok else "error",
                conn_id=conn_id, trace_id=trace_id, inv_id=inv_id,
                prompt_fingerprint=prompt_fingerprint)
            # `history` has not had THIS step appended yet (that is the next line), so an
            # empty history here means the model decided with nothing but system + question
            # + tools in front of it: the only rows a shuffled control can rebuild faithfully.
            if not history and not preface and replay_args:
                _capture_replay(decision_id, site, question, wire, provider, prompt_fingerprint,
                                replay_args, trace_id=trace_id)
        # A concluding tool's accepted result ends the turn here, exactly as a text answer
        # would: `stop_check` may hand it back once while two calls remain, and a second
        # conclusion stands. A refused conclusion (no `concluded`) is an ordinary result.
        if spec.concludes and ok and isinstance(result, dict) and result.get("concluded"):
            answer = str(result.get("answer") or "")
            why = (stop_check(answer) if stop_check is not None and not held
                   and budget - call_index - 1 >= 2 else None)
            if why:
                held = True
                _record(LoopStep(tool="(answer held)", arguments={}, ok=False, detail=why[:300]))
                history.extend(_exchange(call, why))
                continue
            return LoopResult(answer=answer, steps=steps, stop_reason="concluded", conclusion=result)
        # The remaining-step count rides the RESULT, not the system prompt: it changes
        # every step, and the prompt is fingerprinted once per turn and prefix-cached.
        # Appended after `_record` so `result_chars` stays the tool's own size.
        key = f"{call.name}:{json.dumps(call.arguments, sort_keys=True, default=str)}"
        same[key] = same.get(key, 0) + 1
        note = (STOP_AFTER_REFUSALS if said_no and refusals[call.name] >= REFUSALS_BEFORE_STOP and not spec.concludes
                else SAME_CALL_AGAIN if same[key] >= SAME_CALLS_BEFORE_NOTE else "")
        history.extend(_exchange(call, payload + (f"\n\n[{note}]" if note else "") + _budget_note(len(steps), budget)))

    if change_scope and change_scope():
        return LoopResult(answer=None, steps=steps, stop_reason="scope_changed")
    # Budget spent — but the turn is rarely empty. Every result is still in `history`, and
    # the failure measured live was not "no answer exists", it was that nothing ever ASKED
    # for one: a Slack thread that had already shown the user a twelve-row table of daily
    # sales signed off with "I ran out of steps before reaching an answer (8 tool calls)".
    #
    # So spend one more request with NO tools on the wire. The model cannot choose a ninth
    # step — it can only write up what the first eight found, which is the thing the reader
    # was owed. A turn that genuinely has nothing to say returns empty and falls through to
    # the caller's out-of-steps sentence, exactly as before this existed.
    #
    # With no tools on the wire a model can still WRITE a tool call as words. That is never a sentence for a person
    # to read: it is asked once more for plain sentences, and a second one is no answer.
    try:
        for closing in (_FINAL_TURN, _FINAL_TURN + _IN_SENTENCES):
            with stage_timer.stage("analyst.conclusion"):
                final = provider.complete_with_tools(system + "\n\n" + closing, asked, [], history=history or None)
            text = (final.text or "").strip()
            if text and not TOOL_MARKUP.search(text):
                return LoopResult(answer=text, steps=steps, stop_reason="budget_answered")
            if not text:
                break
    except Exception as exc:
        # Never fatal: the steps above are real work and the caller can still report them.
        logger.warning("tool_loop: the final answer attempt failed (%s)", str(exc)[:200])
    return LoopResult(answer=None, steps=steps, stop_reason="budget")


#: What the tool-free closing request adds to the system prompt. It grants nothing the turn
#: did not already have — the data bound is unchanged, and "name the gap" is the prompt's
#: own stated-gap rule restated for a turn that is out of road.
_FINAL_TURN = (
    "This turn has no tool calls left. Answer the question now, in plain text, from what "
    "the tool results above already contain. Where they do not reach the answer, say which "
    "part is missing rather than filling it in — an incomplete answer that names its own "
    "gap is what this turn is for."
)


#: Asked of a closing answer that came back written as a tool call.
_IN_SENTENCES = " Write ordinary sentences for a person to read. Do not write a tool call, a function name or any markup."

#: A tool call a model wrote out as words instead of making it.
TOOL_MARKUP = re.compile(r"</?\s*(?:tool_call|function|parameter)\b", re.IGNORECASE)


#: How many times one tool may say no in a turn before it is not run again.
REFUSALS_BEFORE_STOP = 2
#: How many times the same call (one tool, the same arguments) is made before the model is told to change course.
SAME_CALLS_BEFORE_NOTE = 3
STOP_AFTER_REFUSALS = ("This tool has said no twice this turn and will not be run again. Do not try other names or "
                       "settings for the same thing: tell the person plainly what cannot be done here, and what can.")
SAME_CALL_AGAIN = "You have made this same call three times. Change your approach, or answer now from what you have."


def refusal_of(result: Any) -> str:
    """The reason a tool said no, when it did — a change not staged with what it said, or a refusal list — else ''.
    A tool that raised is not a refusal: it is an error, recorded as one."""
    if not isinstance(result, dict):
        return ""
    said = result.get("said") if result.get("staged") is False else result.get("refused")
    if isinstance(said, str):
        said = [said]
    if isinstance(said, list) and said:
        return " ".join(str(x) for x in said if x)[:300]
    return ""


def _budget_note(used: int, budget: int) -> str:
    """The turn's remaining step count, appended to a tool result near the ceiling.

    The budget was invisible to the model: it chose its eighth step exactly as it chose its
    first, and the only thing that ever told it the turn had ended was the turn ending. On
    the live corpus that is how "What were the sales yesterday?" spent a `list_tables`, a
    daily-revenue query, a freshness probe, a second daily query and a prior-week average —
    five steps and 116 seconds of model time — on a question one query answers.

    Stated only in the last two steps. A countdown from step one reads as pressure and would
    cut short the looking-around a real investigation needs; two steps is enough warning to
    write up what is in hand.
    """
    left = budget - used
    if not 1 <= left <= 2:
        return ""
    return (f"\n\n[{left} tool call{'s' if left != 1 else ''} left this turn. Answer in "
            "plain text as soon as the results support one.]")


#: The temperature `LLMProvider.complete_with_tools` defaults to, and therefore what this loop
#: REQUESTS (it passes none). Recorded as requested, not as served: a run-scoped pin in the
#: provider can silently beat the argument, which is one of the things a replay cannot hold
#: constant and the battery says so rather than assuming it.
_REQUESTED_TEMPERATURE = 0.1


def _prompt_sha256(system: str) -> str:
    """sha256 of the assembled system prompt, or '' when there is none.

    Irreversible, so it is METADATA under §6 item 4 and is written on every row. A replay that
    rebuilds a prompt from captured arguments compares against this before it spends a token;
    a mismatch means the rebuild drifted (live state moved, a builder changed) and the replay
    would be asking a different question than the one logged.
    """
    if not system:
        return ""
    import hashlib
    return hashlib.sha256(system.encode("utf-8", "replace")).hexdigest()


def _capture_replay(decision_id: str, site: str, question: str, wire: list[dict],
                    provider: LLMProvider, prompt_fingerprint: str, replay_args: dict,
                    *, trace_id: str = "") -> None:
    """Emit the arguments that rebuild this decision's prompt — only while a window is open.

    Observation, never control: every failure is counted and swallowed, and nothing here can
    change what the turn does. `session_log.capture_replay` returns ``{}`` unless an operator's
    capture window is open, so by default this writes NOTHING and spends nothing.

    A capture that cannot be written is COUNTED rather than dropped silently — A5's concern
    about this exact seam. `session_log.emit` discards an event with no trace (explicit or
    ambient), and the analyst passes an empty `trace_id`, so this is a real loss path rather
    than a hypothetical one, and an operator should be able to see its size.
    """
    try:
        from pramanyx.obs import session_log
        captured = session_log.capture_replay({
            **replay_args,
            "question": question,
            # The roster in SENT order, full schemas. `options` on the decision row keeps only
            # sorted names, and a tool whose description interpolates live state changes the
            # input while its name stays identical.
            "wire": json.dumps(wire, ensure_ascii=False, sort_keys=False),
        })
        if not captured:
            return  # no window open — the expected, default case, and not a loss
        from pramanyx import telemetry as _tel
        if not (trace_id or _tel.current_trace_id()):
            from pramanyx.kernel.errors import tolerate
            tolerate(RuntimeError("no trace to attach a replay capture to"),
                     "a replay capture with no trace cannot be emitted; the decision still stands",
                     counter="learning.replay_capture.no_trace")
            return
        session_log.emit(
            session_log.DECISION_REPLAY, name=site, trace_id=trace_id,
            provider=str(getattr(provider, "backend", "") or ""),
            model=str(getattr(provider, "model", "") or ""),
            payload={
                **captured,
                "decision_id": decision_id,
                "site": site,
                "prompt_fingerprint": prompt_fingerprint,
                "role": str(getattr(provider, "role", "") or ""),
                "requested_temperature": _REQUESTED_TEMPERATURE,
            })
    except Exception as exc:  # noqa: BLE001 — observation must never fail the observed
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "a replay capture that failed leaves the decision recorded",
                 counter="learning.replay_capture")


def _history_chars(history: list[dict]) -> int:
    """Characters of prior conversation re-sent on this turn. Measured BEFORE the new
    exchange is appended, so it is what the model was actually shown when it decided."""
    return sum(len(str(m.get("content") or "")) for m in history)


def _exchange(call, content: str) -> list[dict]:
    """The messages that record one step in the conversation.

    With a tool call, that is the assistant message echoing it plus the `role="tool"`
    result answering it: an OpenAI-compatible backend rejects a tool message that
    answers nothing, so a loop that sends only results fails on the second turn.

    WITHOUT one — the model wrote arguments that would not parse, or said nothing at
    all — the feedback goes back as a plain USER message. The obvious alternative,
    inventing an assistant tool call for the result to answer, writes a function call
    into the transcript that the model never made. That is harmless on most backends
    and fatal on Gemini, which requires every function call it is shown to carry the
    reasoning signature it issued (see `ToolCall.extra_content`) and refuses the whole
    request when one cannot.
    """
    if call is None:
        return [{"role": "user", "content": content}]

    call_id = getattr(call, "id", "") or "call_1"
    name = getattr(call, "name", "") or "unknown"
    arguments = json.dumps(getattr(call, "arguments", {}) or {})
    echoed: dict = {"id": call_id, "type": "function",
                    "function": {"name": name, "arguments": arguments}}
    # Handed back verbatim and never read: this is the vendor's own bookkeeping, and
    # the next request is refused without it.
    extra = getattr(call, "extra_content", None)
    if extra:
        echoed["extra_content"] = extra
    return [
        {"role": "assistant", "content": None, "tool_calls": [echoed]},
        {"role": "tool", "tool_call_id": call_id, "content": content},
    ]


#: What a `step` event keeps of a tool's result by field. Work artifacts (§3.47's lawful
#: lane): the statement, its count, its error, which guards fired — stored always. The
#: rest of a result (rows, prose, the model's arguments) is payload: an excerpt only, and only
#: while a capture window is open.
_STEP_RESULT_EXCERPT = 400
_STEP_ARGS_CAP = 2000


def _emit_step(index: int, step: LoopStep, *, result: Any, elapsed_ms: Optional[float],
               site: str, conn_id: str, trace_id: str) -> None:
    """TJ-2 — one `step` event per loop step, from the one seam every loop passes.

    The session log drops an event with no trace, so a loop run outside a bound run
    (a bare unit test, a script) writes nothing and costs nothing. Best-effort like every
    observation: a step that could not be recorded still happened."""
    try:
        from pramanyx.obs import prompt_window, session_log

        r = result if isinstance(result, dict) else {}
        guards = []
        for receipt in (r.get("guard_receipts") or []):
            if isinstance(receipt, dict):
                guards.append(str(receipt.get("guard") or receipt.get("pattern") or "")[:80])
        row_count = r.get("row_count")
        if row_count is None and isinstance(r.get("rows"), list):
            row_count = len(r["rows"])
        payload: dict[str, Any] = {
            "index": index, "site": site, "tool": step.tool, "ok": step.ok,
            "sql": str(r.get("sql") or "")[:4000],
            "error": (str(r.get("error") or "") if step.ok else str(step.detail or ""))[:1000],
            "guards": guards, "result_chars": step.result_chars,
            # GM-3 — the doors the step's statement passed: a work artifact, stored always, like its guards.
            "doors": [str(d)[:80] for d in (r.get("doors") or [])][:40],
            "captured": False,
        }
        # The payload fields, by the lawful lane: only under an open capture window. The
        # window is not consumed here — its budget counts MODEL calls, and a step is not one.
        if prompt_window.active():
            payload["captured"] = True
            payload["arguments"] = _as_text(step.arguments)[:_STEP_ARGS_CAP]
            payload["result_excerpt"] = (_as_text(result) if result is not None
                                        else str(step.detail or ""))[:_STEP_RESULT_EXCERPT]
        session_log.emit(session_log.STEP, name=step.tool, trace_id=trace_id or "",
                         ok=step.ok, duration_ms=elapsed_ms, conn_id=conn_id or None,
                         row_count=(int(row_count) if isinstance(row_count, (int, float)) else None),
                         payload=payload)
    except Exception as exc:  # noqa: BLE001 — observation must never fail the observed
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "a step that could not be recorded still happened; the turn goes on",
                 counter="tool_loop.step_event")


def _as_text(result: Any) -> str:
    if isinstance(result, str):
        return result
    try:
        return json.dumps(result, default=str)
    except (TypeError, ValueError):
        return str(result)
