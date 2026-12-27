"""SQL-guard coverage ratchet — one guard battery, every agent that fires model-written SQL.

**The rule this enforces:** a module that turns natural language into SQL and then EXECUTES that
SQL must route the execution through ``pramanyx/sql/executor.py``, so every agent — Deep Analysis,
the autonomous Explorer, quick/Insight, monitors, dashboards, the Query Builder — shares ONE
deterministic guard battery instead of hand-assembling its own.

**Why a ratchet and not a refactor.** The repo already has THREE unification attempts
(``sql/executor.execute_guarded``, the ``trust.verify`` plane, ``explorer/verify.verify_insight``),
each wired to a subset of callers. A fourth abstraction would not help; what is missing is a gate
that makes a door the ONLY door. The number-formatting layer is the proof: it stayed unified
because ``web/scripts/check-formatting.mjs`` fails CI when anyone re-implements it. The guards had
no equivalent, so every new path quietly re-assembled its own bundle — which is how the autonomous
Explorer, the agent that writes the Briefing, ended up the LEAST guarded path in the system and
shipped a €102,870,539,329 fan-out to a reader.

This test does two things:
  1. **Forces a decision on every new site.** The discovered set of generate-and-execute modules
     must equal the declared inventory below. A new one fails the test until it is classified.
  2. **Ratchets the unguarded count down.** It may shrink, never grow (same contract as
     SILENT_SWALLOW_BASELINE).
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "pramanyx"

# A module "generates" SQL if it reaches for one of the LLM SQL writers…
_GENERATES = re.compile(
    r"SqlWriter|WRITE_SQL_PROMPT|FIX_SQL_PROMPT|sql_generate|SQLOutput|generate_sql|write_sql")
# …and "executes" if it calls the connector's 2-arg form or the shared guarded executor.
# Internal SQLite/DuckDB stores use the 1-arg cursor form, so they never match.
_EXECUTES = re.compile(r"\b\w+\.execute\(\s*[^,)]+,|\bexecute_guarded\s*\(")
# Compliance = the execution goes through the shared executor module.
_ROUTES = re.compile(r"from pramanyx\.sql\.executor import|pramanyx\.sql\.executor\b")
# Importing another executor helper (e.g. catalog_refusal) is not a guarded read.
_FULL_BATTERY = re.compile(r"\bexecute_guarded\s*\(")

# ── The declared inventory ────────────────────────────────────────────────────
# Compliant: execution routes through pramanyx/sql/executor.py.
COMPLIANT = {
    "agent/investigate.py",   # Deep Analysis — execute_guarded (the original, extracted verbatim)
    "explorer/agent.py",      # autonomous Explorer (Scout) — execute_guarded, deterministic-only
    "explorer/fix_persist.py",  # Activity fixes — execute_guarded after SqlWriter.fix
    "routers/exploration.py", # /retry-query — execute_guarded. See the __ground__ note below.
    "routers/investigations.py",  # Quick answer, repair, unit re-read and denominator
    "sql/executor.py",        # the executor itself
}

# KNOWN LIMITATION — this ratchet is MODULE-granular, not call-site granular. A module counts as
# compliant once ANY execution routes through the shared executor, so a second, unguarded site in
# the same file is invisible to it. One such site exists deliberately and is recorded here so the
# decision is auditable rather than merely absent:
#
#   routers/exploration.py :: __ground__ — re-runs a STORED insight's SQL to prove a cited number
#     came from it. The receipt's whole value is reproducing the finding's own query VERBATIM, and
#     preflight_harden may rewrite a query — which would make the receipt cite SQL the finding does
#     not contain. The stored SQL was already gated at emission (verify_insight + the explorer's
#     execute_guarded), so this is a replay of a guarded artifact, not fresh generation.
#
# Making this call-site granular means parsing each `.execute(` and tracing its SQL argument to a
# generator, which is a real analysis rather than a regex — worth doing if a second exception ever
# needs recording, over-built for one.

# Exempt, with the reason stated. An exemption is a claim that must stay true.
EXEMPT = {
    "trust/__init__.py":
        "the guard's OWN uniqueness probe (`__trust_grain__`). The SQL is constructed by the "
        "guard from a parsed table+key, never model-written — and routing the guard through the "
        "guard would recurse.",
    "routers/query.py":
        "the module generates and executes, but never the same SQL — this is the module-granular "
        "limitation above, inverted. `/query/quickfix` (SE-5a) builds FIX_SQL_PROMPT and RETURNS "
        "the proposal; it never executes it, by design, because running an LLM's rewrite of the "
        "user's statement is a write they did not consent to. `/query/run` executes only SQL the "
        "user supplied, through `gate_user_sql`. The two never meet: no model-written SQL reaches "
        "an execute on this path. THE CLAIM IS TESTED — "
        "`test_query_quickfix.py::test_proposes_a_fix_without_executing_anything` boobytraps every "
        "execute method on the connector for the duration of the call, so a future edit that runs "
        "a proposal fails there before it reaches this list. Reclassify if quickfix ever executes.",
}

# Not yet routed through the shared executor. THIS LIST MAY ONLY SHRINK.
# Ordered by how much a wrong number here costs a reader.
UNGUARDED: dict[str, str] = {}

UNGUARDED_BASELINE = 0   # Activity fixes and quick answers both use execute_guarded


def _generate_and_execute() -> set[str]:
    """Modules that turn NL into SQL and then run it — the population this rule governs."""
    found = set()
    for p in ROOT.rglob("*.py"):
        text = p.read_text()
        if _GENERATES.search(text) and _EXECUTES.search(text):
            found.add(str(p.relative_to(ROOT)))
    return found


def test_every_generate_and_execute_module_is_classified():
    """A NEW module that writes SQL with a model and runs it must be classified — compliant,
    exempt-with-a-reason, or an explicit entry on the unguarded list. Silence is not an option:
    an unclassified path is exactly how the Explorer drifted for months without anyone noticing."""
    declared = COMPLIANT | set(EXEMPT) | set(UNGUARDED)
    found = _generate_and_execute()

    undeclared = found - declared
    assert not undeclared, (
        f"New generate-and-execute module(s) not classified in {Path(__file__).name}: "
        f"{sorted(undeclared)}.\nRoute execution through pramanyx/sql/executor.py and add it to "
        f"COMPLIANT, or add it to EXEMPT with a reason / UNGUARDED and raise nothing."
    )
    stale = declared - found
    assert not stale, (
        f"Declared but no longer generate-and-execute: {sorted(stale)}. Remove the stale entry "
        f"(and lower UNGUARDED_BASELINE if it was on the unguarded list)."
    )


def test_unguarded_sql_execution_only_shrinks():
    """Count the declared exceptions even if a module imports a single preflight check."""
    still_unguarded = sorted(UNGUARDED)
    assert len(still_unguarded) <= UNGUARDED_BASELINE, (
        f"{len(still_unguarded)} modules execute model-written SQL without the shared guard "
        f"battery (baseline {UNGUARDED_BASELINE}): {still_unguarded}"
    )
    if len(still_unguarded) < UNGUARDED_BASELINE:
        print(f"\n[ratchet] unguarded SQL execution now {len(still_unguarded)} — lower "
              f"UNGUARDED_BASELINE in {Path(__file__).name}")


def test_compliant_modules_really_import_the_shared_executor():
    """Guards the COMPLIANT list against rot — a module that stops routing through the executor
    must not keep claiming it does."""
    for m in sorted(COMPLIANT - {"sql/executor.py"}):
        text = (ROOT / m).read_text()
        assert _ROUTES.search(text) and _FULL_BATTERY.search(text), (
            f"{m} is listed COMPLIANT but no longer calls the shared execute_guarded"
        )


def test_quick_and_activity_repair_have_no_parallel_raw_execution():
    """A second .execute would be invisible to the module-level inventory."""
    for module, functions in {
        "routers/investigations.py": {"_execute_chat_sql", "_answer_core"},
        "explorer/fix_persist.py": {"persist_fixed_finding", "_repair"},
    }.items():
        tree = ast.parse((ROOT / module).read_text())
        paths = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in functions]
        assert {node.name for node in paths} == functions
        calls = [node.func for path in paths for node in ast.walk(path) if isinstance(node, ast.Call)]
        assert any(isinstance(f, ast.Name) and f.id == "execute_guarded" for f in calls)
        assert not [f.lineno for f in calls if isinstance(f, ast.Attribute) and f.attr == "execute"], module


# ── Sub-ratchet: pre-execute hardening is only HALF the battery ───────────────
# `preflight_harden` is the deterministic de-fan + preflight-repair. `execute_guarded` adds the
# post-execute guard findings (value-disjoint join, unbound literal, id-arithmetic) and the
# self-correction retry. A path with only the former is partially covered.
PARTIAL = {
}
PARTIAL_BASELINE = 0


def test_partial_coverage_only_shrinks():
    still_partial = sorted(
        m for m in PARTIAL if not _FULL_BATTERY.search((ROOT / m).read_text())
    )
    assert len(still_partial) <= PARTIAL_BASELINE, (
        f"{len(still_partial)} paths harden pre-execute but skip the full battery "
        f"(baseline {PARTIAL_BASELINE}): {still_partial}"
    )
    if len(still_partial) < PARTIAL_BASELINE:
        print(f"\n[ratchet] partial-coverage paths now {len(still_partial)} — lower "
              f"PARTIAL_BASELINE in {Path(__file__).name}")
