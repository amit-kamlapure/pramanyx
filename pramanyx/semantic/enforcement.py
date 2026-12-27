"""B-7 — metric enforcement: did the AI USE the governed formula, or improvise?

UNIFY registered the canonical metric and the pipeline injects it ("use these
EXACT formulas"). But "told to" isn't "did" — the model can still re-derive
revenue its own way. This module makes the outcome VERIFIABLE and MEASURABLE:
for each registered metric a question targets, it decides whether the generated
SQL actually used the governed formula or drifted to a non-governed computation.

The verdict feeds two things: the chat answer's Trust Receipt (a `metric_used`
edge the user can see, vs a `metric_drift` warning) and a `metric.enforcement`
journal event (so the enforcement RATE — % of metric-bearing answers that used
the governed formula — becomes a real, queryable number, not an aspiration).

High-precision by design: it only judges a metric the question actually targets,
and only flags `used` when the formula's normalized signature is present — so a
genuinely different (correct) query is never mislabelled a drift.
"""
from __future__ import annotations

import re
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Optional

_WS = re.compile(r"\s+")


#: A table's or an alias's name before a column — `t0.`, `oi.`, `` `orders`. `` — which says nothing of the formula.
_QUALIFIER = re.compile(r"(?<![\w.])[a-z_][a-z0-9_]*\.(?=[a-z_])")


def _norm(sql: str) -> str:
    """Whitespace-collapsed, lowercased, quotes and table qualifiers taken off — so `SUM( total_amount )` matches
    `sum(total_amount)`, and `COUNT(t0.id)` (the metric engine's own statement, 2026-11-26) matches `count(id)`. Not a
    parser; a robust signature match."""
    # qualifiers off BEFORE the spaces: run together first, `NOT t0.returned_at` read as one name `nott0.` and the NOT
    # went with the qualifier — the metric engine's own statement then never held its formula (2026-12-10)
    s = (sql or "").lower().replace("`", "").replace('"', "")
    return _WS.sub("", _QUALIFIER.sub("", s))


_STATEMENT = re.compile(r"^\s*select\s+(?P<what>.+?)\s+from\s", re.I | re.S)
_ALIAS = re.compile(r"\s+as\s+[A-Za-z_][A-Za-z0-9_]*\s*$", re.I)


def _formula_of(metric_sql: str) -> str:
    """The formula a metric's definition measures, as a signature to look for in an answer's SQL.

    A definition is stored either as the expression itself (``SUM(amount)``) or as a whole
    statement (``SELECT SUM(gmv_eur) AS gmv_eur FROM orders``). The whole statement can never
    appear inside an answer that groups, rounds or renames — so every answer over such a metric
    read "did not use the governed formula", however faithfully it used it. Receipt 2026-11-13:
    ``SELECT platform, ROUND(SUM(gmv_eur), 2) … FROM orders GROUP BY platform`` was flagged
    against exactly that definition. For a statement of ONE expression, the expression is the
    formula; anything else (several expressions, a subquery in the list) keeps the whole text,
    the conservative reading."""
    text = (metric_sql or "").strip().rstrip(";")
    m = _STATEMENT.match(text)
    if not m:
        return _norm(text)
    what = m.group("what")
    depth = 0
    for ch in what:                      # a comma outside brackets means more than one expression
        depth += ch == "("
        depth -= ch == ")"
        if ch == "," and depth == 0:
            return _norm(text)
    if re.search(r"\bselect\b", what, re.I):
        return _norm(text)
    return _norm(_ALIAS.sub("", what))


#: The as-of bound the platform puts on a cohort metric's outcome (`metric_engine.outcome_counted_by`,
#: `metric_time.bound_outcome`), as `_norm` writes it: ``X IS NOT NULL`` became ``(X IS NOT NULL AND CAST(X AS DATE) <
#: CAST('2026-12-10' AS DATE))``, and ``COUNT(X)`` became ``COUNT(CASE WHEN CAST(X AS DATE) < … THEN X END)``.
_DAY = r"(?:cast\('\d{4}-\d{2}-\d{2}'asdate\)|date'\d{4}-\d{2}-\d{2}'|'\d{4}-\d{2}-\d{2}')"
_OUTCOME_BOUND = re.compile(r"\(not([a-z_][a-z0-9_]*)isnulland(?:cast\(\1asdate\)|date\(\1\)|\1)<" + _DAY + r"\)")
_OUTCOME_COUNT_BOUND = re.compile(r"count\(casewhen(?:cast\(([a-z_][a-z0-9_]*)asdate\)|date\(([a-z_][a-z0-9_]*)\))<"
                                  + _DAY + r"then(?:\1|\2)end\)")


def _collapse_nullif(sig: str) -> str:
    """``nullif(nullif(x,0),0)`` is ``nullif(x,0)``: a divisor already kept from zero, kept again by a translation."""
    head = "nullif(nullif("
    while (i := sig.find(head)) >= 0:
        j = i + len("nullif(")                     # the inner nullif( … ), to its closing bracket
        depth, k = 0, j + len("nullif")
        for k in range(j + len("nullif"), len(sig)):
            depth += sig[k] == "("
            depth -= sig[k] == ")"
            if depth == 0:
                break
        else:
            return sig
        inner = sig[j:k + 1]                       # nullif(x,0)
        if not (inner.endswith(",0)") and sig.startswith(",0)", k + 1)):
            return sig
        sig = sig[:i] + inner + sig[k + 4:]
    return sig


def _call_args(sig: str, open_at: int) -> Optional[tuple[list[str], int]]:
    """The top-level arguments of the call whose ``(`` is at ``open_at``, and the index of its ``)`` — or None. A
    string literal is read past whole: a bracket or a comma inside one is not the call's."""
    depth, start, args, k = 0, open_at + 1, [], open_at
    while k < len(sig):
        ch = sig[k]
        if ch == "'":
            k = sig.find("'", k + 1)
            if k < 0:
                return None
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                args.append(sig[start:k])
                return args, k
        elif ch == "," and depth == 1:
            args.append(sig[start:k])
            start = k + 1
        k += 1
    return None


_NOTHING = ("0", "0.0", "null")
_CASE_SUM = re.compile(r"casewhen(?P<cond>.+?)then(?P<x>[a-z_][a-z0-9_]*?)(?:else(?:0|0\.0|null))?end")


def _conditional_sums(sig: str) -> str:
    """``sum(if(cond,x,0))``, ``sum(if(cond,0,x))`` and ``sum(case when cond then x [else 0] end)`` written as
    ``sum(x)``: the governed sum over the rows a condition keeps — one period of two, side by side — is the formula
    over fewer rows, as a WHERE makes it. Run 2a0e1d72 (2026-12-10) split revenue into Q2 and Q3 with
    ``SUM(IF(is_q2, sale_price, 0))``, kept the metric's filter, and read "revenue · not used as approved"."""
    out, i = sig, 0
    while (i := out.find("sum(", i)) >= 0:
        call = _call_args(out, i + 3)
        if not call or len(call[0]) != 1:
            i += 4
            continue
        (inner,), close = call
        x = None
        if inner.startswith("if("):
            got = _call_args(inner, 2)
            if got and got[1] == len(inner) - 1 and len(got[0]) == 3:
                _cond, a, b = got[0]
                x = a if b in _NOTHING else b if a in _NOTHING else None
        elif (m := _CASE_SUM.fullmatch(inner)) and "casewhen" not in m.group("cond") and "else" not in m.group("x"):
            x = m.group("x")
        if x and x not in _NOTHING:
            out = out[:i] + f"sum({x})" + out[close + 1:]
        i += 4
    return out


def as_governed(normal_sql: str) -> str:
    """A statement as its governed formulas would be found in it: the as-of bound the platform itself puts on a cohort
    metric's outcome taken off, and a doubled divide-by-zero guard written once. The metric engine's own statement for
    theLook's return rate counts a return only before today and its translation guards the divisor twice, and every
    answer that ran it read "return_rate · not used as approved" — the platform judging its own statement (2026-12-10).
    Only those two exact shapes are rewritten; anything else a statement does to a formula still reads as it did."""
    out = _OUTCOME_BOUND.sub(lambda m: f"not{m.group(1)}isnull", normal_sql)
    out = _OUTCOME_COUNT_BOUND.sub(lambda m: f"count({m.group(1) or m.group(2)})", out)
    return _collapse_nullif(out)


def bare_signature(sig: str) -> str:
    """A normalised formula without the brackets around the whole of it — ``(sum(x))`` is ``sum(x)``: an answer that
    rounds it, ``round(sum(x),2)``, holds the formula and not its brackets (2026-11-26: theLook's Revenue,
    ``SELECT (SUM(sale_price)) AS revenue …``, read "departed" against every answer that summed sale_price)."""
    while sig.startswith("(") and sig.endswith(")"):
        depth = 0
        for i, ch in enumerate(sig):
            depth += ch == "("
            depth -= ch == ")"
            if depth == 0 and i < len(sig) - 1:
                return sig                          # "(a)+(b)": the brackets are not around the whole
        sig = sig[1:-1]
    return sig


def formula_signature(metric) -> str:
    """What to look for in an answer's SQL: a metric written as parts (M1) is its measure; a statement is its one
    expression (`_formula_of`); either without brackets around the whole."""
    measure = str(getattr(metric, "measure", "") or "")
    if measure and "measure(" not in measure.lower():
        return bare_signature(_norm(measure))
    return bare_signature(_formula_of(getattr(metric, "sql", "")))


def _targets(question: str, metric) -> bool:
    """Does the question target this metric? Name, label, or any label word
    (so 'average order value' matches the `aov` metric labelled that)."""
    q = (question or "").lower()
    name = (getattr(metric, "name", "") or "").lower()
    label = (getattr(metric, "label", "") or "").lower()
    if name and name in q:
        return True
    if label and label in q:
        return True
    # label words ≥4 chars (avoid 'of'/'the'); all-present = a phrase match
    words = [w for w in re.findall(r"[a-z]+", label) if len(w) >= 4]
    return bool(words) and all(w in q for w in words)


def _output_names(metric) -> set[str]:
    return {v.strip().casefold().replace(" ", "_") for v in
            (getattr(metric, "name", None), getattr(metric, "label", None)) if v}


def _definition_mismatch(metric, sql: str, other_outputs=()) -> str:
    """Check mandatory predicates on the path supplying the measure.

    A literal in a comment, an unrelated SELECT or a weaker OR is not evidence.
    Compare parsed conjuncts without folding string values or dropping schemas.
    """
    import sqlglot
    from sqlglot import exp
    from sqlglot.errors import SqlglotError

    definition = (metric.sql or "").strip()
    required = [str(f) for f in getattr(metric, "filters", []) or [] if str(f).strip()]
    tables = getattr(metric, "tables", None) or []
    statement = bool(re.match(r"(?i)^(select|with)\b", definition))
    if not statement and not required and not tables and not other_outputs:
        return ""

    def source(q):
        clause = q.args.get("from_") or q.args.get("from")
        return clause.this if clause else None

    def normalized(node):
        node = node.unnest().copy()
        for col in node.find_all(exp.Column):
            col.set("table", None)
        for ident in node.find_all(exp.Identifier):
            if not ident.quoted or ident.name.islower():
                ident.set("this", ident.name.lower())
                ident.set("quoted", False)
        return node

    def predicates(node):
        node = node.unnest()
        if isinstance(node, exp.And):
            yield from predicates(node.this)
            yield from predicates(node.expression)
        else:
            yield normalized(node)

    def measure_of(expr):
        actual = expr.unalias().unnest()
        return actual.this.unnest() if isinstance(actual, exp.Round) else actual

    def projection(expr):
        sig = as_governed(_norm(measure_of(expr).sql()))
        return formula in (sig, _conditional_sums(sig))

    def local_conditions(expr):
        """Only the aggregate that consumes a condition can use it as evidence."""
        node = measure_of(expr)
        if isinstance(node, exp.Filter) and isinstance(node.expression, exp.Where) and projection(node.this):
            return node.expression.this
        if not isinstance(node, exp.Sum):
            return None
        choice = node.this.unnest()
        if isinstance(choice, exp.Case):
            if choice.this is not None or len(choice.args["ifs"]) != 1:
                return None
            branch, default = choice.args["ifs"][0], choice.args.get("default")
        elif isinstance(choice, exp.If):
            branch, default = choice, choice.args.get("false")
        else:
            return None
        if default is not None and not isinstance(default, exp.Null) and not (
                isinstance(default, exp.Literal) and default.is_number and default.this == "0"):
            return None
        if not projection(exp.Sum(this=branch.args["true"].copy())):
            return None
        return branch.this

    reason = "could not verify the metric’s source and filters"
    formula = formula_signature(metric)
    try:
        trees = sqlglot.parse(sql, read="mysql" if "`" in sql else None)
        if len(trees) != 1 or not isinstance(trees[0], exp.Select):
            return reason
        q = trees[0]
        table = source(q)
        if isinstance(table, exp.Subquery):
            inner = table.this
            if (not isinstance(inner, exp.Select) or len(q.expressions) != 1
                    or any(v for k, v in q.args.items() if k not in {"expressions", "from", "from_"})):
                return reason
            ref = q.expressions[0].unalias()
            if not isinstance(ref, exp.Star) and not (
                    isinstance(ref, exp.Column) and len(inner.expressions) == 1
                    and ref.name == inner.expressions[0].alias):
                return reason
            q, table = inner, source(inner)
        # Period comparisons aggregate a filtered base, then project segments.
        # Follow only the CTEs actually read, never an arbitrary matching WHERE.
        ctes = {c.alias_or_name: c.this for c in q.ctes}
        if ctes:
            if (not isinstance(table, exp.Table) or table.db or q.args.get("joins")
                    or not any(isinstance(e, exp.Star) for e in q.expressions)):
                return reason
            q = ctes.pop(table.name, None)
            if not isinstance(q, exp.Select) or q.ctes:
                return reason
            table = source(q)
        if not isinstance(table, exp.Table) or q.find(exp.Subquery):
            return reason
        # An explicit output label binds the claim to that column. A correct
        # helper beside a mislabelled value cannot prove it. Without a label
        # require every matching period or segment to keep the exclusions.
        names = _output_names(metric)
        named = [e for e in q.expressions if e.alias.casefold().replace(" ", "_") in names]
        if len(named) > 1:
            return reason
        candidates = named or [e for e in q.expressions
                               if e.alias.casefold().replace(" ", "_") not in other_outputs]
        proofs = []
        for expr in candidates:
            cond = local_conditions(expr)
            if cond is not None or projection(expr):
                proofs.append(cond)
        if not proofs:
            return reason
        base = None
        if ctes:
            if table.db or q.args.get("joins") or not q.args.get("group"):
                return reason
            base = ctes.pop(table.name, None)
            if not isinstance(base, exp.Select) or base.ctes or ctes or base.find(exp.Subquery):
                return reason
            # Only columns of the measure must pass through unchanged. A
            # period flag such as is_q2 may itself be computed in the base.
            measure = sqlglot.parse_one(getattr(metric, "measure", "") or formula)
            src = source(base)
            if not isinstance(src, exp.Table) or src.name in {c.alias_or_name for c in trees[0].ctes}:
                return reason
            for col in measure.find_all(exp.Column):
                if not any(isinstance(e, exp.Column) and e.name == col.name
                           and (not e.table or e.table == src.alias_or_name) for e in base.expressions):
                    return reason
            q, table = base, source(base)
        if not isinstance(table, exp.Table):
            return reason
        if q.args.get("joins") and not (getattr(metric, "time_kind", "") == "cohort"
                                        or base is not None):
            return reason
        filters = [sqlglot.parse_one(f) for f in required]
        if statement:
            expected = sqlglot.parse_one(definition, read="mysql" if "`" in definition else None)
            if (not isinstance(expected, exp.Select) or len(expected.expressions) != 1
                    or not isinstance(source(expected), exp.Table)
                    or any(v for k, v in expected.args.items() if k not in {"expressions", "from", "from_", "where"})):
                return "" if expected == q and not required else reason
            declared = source(expected).copy()
            declared.set("alias", None)
            actual = table.copy()
            actual.set("alias", None)
            if normalized(declared) != normalized(actual):
                return reason
            # Structured measures supply their own filters. A statement-only
            # definition carries its filter in the SQL itself.
            if expected.args.get("where") and (not getattr(metric, "measure", "") or projection(expected.expressions[0])):
                filters.append(expected.args["where"].this)
        elif tables:
            actual = table.copy()
            actual.set("alias", None)
            if not any(normalized(exp.to_table(t)) == normalized(actual) for t in tables):
                return reason
        held = set()
        if where := q.args.get("where"):
            for condition in where.this.flatten() if isinstance(where.this, exp.And) else [where.this]:
                if all(not col.table or col.table == table.alias_or_name for col in condition.find_all(exp.Column)):
                    held.update(predicates(condition))
        for cond in proofs:
            applicable = held
            if cond is not None and base is None and all(
                    not c.table or c.table == table.alias_or_name for c in cond.find_all(exp.Column)):
                applicable = held.union(predicates(cond))
            for f in filters:
                if any(term not in applicable for term in predicates(f)):
                    return "did not keep the metric's filter: " + f.sql()[:300]
        return ""
    except (SqlglotError, ValueError, TypeError):
        return reason


def targeted_names(question: str, metrics: list) -> set[str]:
    """The names of the metrics ``question`` targets, the most specific reading of its words: a metric whose name lies
    inside the words that name another approved metric is not targeted (`semantic.metrics.most_specific`). One reading
    for the receipt's verdict and for the declared-filter rules — the two disagreed on 2026-12-08, and the rule of the
    metric NOT asked for was put on the statement of the one that was, in place of its own stricter filter."""
    aimed = [m for m in metrics or [] if _targets(question, m)]
    try:
        from pramanyx.semantic.metrics import most_specific
        aimed = most_specific(question, aimed, list(metrics or []))
    except Exception as exc:  # noqa: BLE001 — the plain reading still stands
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the most specific metric a question names could not be read", counter="metric.targeted")
    return {getattr(m, "name", "") for m in aimed}


#: An identifier a warning names — a column or a table, which in a warning's prose is the word that has an underscore
#: (`line_total`, `order_items`). A plain English word is never one: "cancelled", "rate" or "lines" in a sentence the
#: owners wrote is advice, not a column, and matched as one it made every statement a "form its owners warned against"
#: (theLook, audit 2026-12-08: the warning "filter cancellations out … cancelled lines" was matched by the `'Cancelled'`
#: of the very filter it asks for, and "rate" by the column's own alias).
_WARNED_IDENT = re.compile(r"[a-z][a-z0-9]*_[a-z0-9_]+")
_SQL_IDENT = re.compile(r"[a-z_][a-z0-9_]*")


def warned_identifiers(metric) -> list[tuple[str, str]]:
    """``(identifier, the warning that names it)`` for each column or table a metric's ``wrong_usage_examples`` warn
    against, in order and once each — the positive drift signal (``line_total`` for order-grain revenue). The one
    reading of a warning's identifiers: the explorer's drift check reads it too (`explorer.metric_coherence`)."""
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for ex in (getattr(metric, "wrong_usage_examples", []) or []):
        for ident in _WARNED_IDENT.findall(str(ex or "").lower()):
            if ident not in seen:
                seen.add(ident)
                out.append((ident, str(ex)))
    return out


def _identifiers(sql: str) -> set[str]:
    """Every identifier a statement holds, whole — ``oi.line_total`` holds ``oi`` and ``line_total`` — with its string
    literals left out (a value is not a column)."""
    text = re.sub(r"'(?:[^']|'')*'", " ", (sql or "").lower())
    return set(_SQL_IDENT.findall(text.replace("`", " ").replace('"', " ")))


def _warned_form(metric, sql: str) -> Optional[tuple[str, str]]:
    """The first identifier the metric's owners warned against that the statement reads as an identifier, and not one
    the governed formula itself reads; with the warning that names it."""
    held = _identifiers(sql)
    # the definition's own words, whole: its measure, its statement and its filters. A warning names the right table
    # beside the wrong one ("Summing from orders instead of order_items") — the table the metric is read from is never
    # a form its owners warned against (run 2a0e1d72, 2026-12-10: theLook's revenue read "used a non-governed form
    # (references order_items)" because only its measure, SUM(sale_price), was counted as its own).
    own = _identifiers(" ".join([str(getattr(metric, "measure", "") or ""), str(getattr(metric, "sql", "") or ""),
                                 *[str(f or "") for f in (getattr(metric, "filters", None) or [])]]))
    return next(((c, w) for c, w in warned_identifiers(metric) if c in held and c not in own), None)


def _collapse_by_metric(verdicts: list[dict]) -> list[dict]:
    """One verdict per metric NAME, ``used`` winning over ``drift``.

    A KPI can carry several governed grains under the same name (e.g. ``aov`` over
    ``orders`` = ``AVG(total_amount)`` vs over ``order_items`` =
    ``SUM(final_price_usd*quantity)/NULLIF(COUNT(DISTINCT order_id),0)``). A query
    matches at most one grain, so the others would each emit a spurious ``drift``.
    Crediting the metric ``used`` when ANY grain matched is the correct verdict —
    the answer DID use a governed formula — and it also yields exactly one verdict
    per name (so the Trust Receipt can't render two badges with the same key).
    First-seen order is preserved; the winning verdict keeps its own formula/detail."""
    chosen: dict[str, dict] = {}
    order: list[str] = []
    for v in verdicts:
        name = v["metric"]
        if name not in chosen:
            order.append(name)
            chosen[name] = v
        elif chosen[name]["status"] != "used" and v["status"] == "used":
            chosen[name] = v  # a matching grain beats an earlier drift
    return [chosen[n] for n in order]


def check_metric_enforcement(question: str, sql: str, metrics: list) -> list[dict]:
    """Per targeted metric: {metric, status: 'used'|'drift', formula, detail}.
    Untargeted metrics are omitted (n/a for enforcement). Returns [] when no
    governed metric is relevant — the honest 'nothing to enforce' case.

    No SQL to judge → no verdict (NOT a drift): enforcing against an empty string
    would flag every targeted metric as 'drift' for the wrong reason.

    Several metrics can share a name (different governed grains of one KPI). They
    are all evaluated, then collapsed to one verdict per name (used > drift) so a
    query matching any grain reads 'used', not a false 'drift' from the grains it
    didn't match."""
    s = _norm(sql)
    if not s:
        return []
    s = as_governed(s)
    out: list[dict] = []
    # the metric the question's own words name (2026-12-08): "net revenue" asks for an approved net-revenue metric,
    # and `revenue` — whose name is inside those words — is not the one being judged
    approved = [m for m in metrics or [] if getattr(m, "status", "approved") == "approved"]
    names = targeted_names(question, approved)
    outputs = {name for m in approved if m.name in names for name in _output_names(m)}
    from pramanyx.sql.unit_scale import rescaled
    for m in approved:
        if getattr(m, "name", "") not in names:
            continue
        formula = formula_signature(m)
        # a sum split by a condition is the formula over the rows the condition keeps — looked for only when the
        # formula as written is not there, so a metric that is itself a conditional sum is still found as written
        if formula and (formula in s or formula in _conditional_sums(s)):
            # the formula alone is not the definition: a figure divided by a hundred, or one that dropped a filter the
            # metric always applies, is not the metric's figure and is never recorded as "used"
            mismatch = _definition_mismatch(m, sql, outputs - _output_names(m))
            if rescaled(sql or ""):
                out.append({"metric": m.name, "status": "drift", "formula": m.sql,
                            "detail": "rescaled the governed figure (divides it by a constant) — not the metric as defined"})
            elif mismatch:
                out.append({"metric": m.name, "status": "drift", "formula": m.sql,
                            "detail": mismatch})
            else:
                out.append({"metric": m.name, "status": "used",
                            "formula": m.sql, "detail": "answer used the governed formula"})
            continue
        # Targeted but the governed formula isn't present → drift. Enrich with a
        # named wrong-form if one is visible in the SQL (e.g. line_total grain), and the warning that names it.
        wrong = _warned_form(m, sql)
        if wrong:
            out.append({"metric": m.name, "status": "drift", "formula": m.sql,
                        "detail": f"used a non-governed form (references {wrong[0]})", "warning": wrong[1]})
        else:
            out.append({"metric": m.name, "status": "drift", "formula": m.sql,
                        "detail": "did not use the governed formula"})
    return _collapse_by_metric(out)


def warned_forms(question: str, sql: str, metrics: list) -> list[dict]:
    """The drift verdicts of ``sql`` that are a form a metric's owners WARNED against — each naming the identifier and
    carrying the warning (``warning``) that names it. ``metrics`` are every metric the question names, warned or not,
    so the one its words name most specifically is the one judged (theLook/Lux, audit 2026-12-08: "item return rate"
    judged against the warnings of `return_rate`, whose label lies inside those words). A statement that merely is not
    the governed formula is not a warned form: that is the receipt's "not used as approved", not this sentence."""
    warned = {getattr(m, "name", "") for m in metrics or [] if getattr(m, "wrong_usage_examples", None)}
    if not warned:
        return []
    return [v for v in check_metric_enforcement(question, sql, metrics)
            if v["metric"] in warned and v["status"] == "drift" and v.get("warning")]


def warned_form_said(verdicts: list[dict], metrics: list) -> str:
    """What the reader is told of a warned form: which metric, and the owners' warning in their own words, whole — never
    "a form its owners warned against" alone, which names nothing a reader can check (and was cut mid-sentence)."""
    label = {getattr(m, "name", ""): (getattr(m, "label", "") or getattr(m, "name", "")) for m in metrics or []}
    return "; ".join(
        f"{label.get(v['metric']) or v['metric']} is computed in a form its owners warned against — they wrote: "
        f"\u201c{' '.join(str(v.get('warning') or '').split())}\u201d" for v in verdicts if v.get("warning"))


# Well-known KPI concepts → a canonical metric slug. High-precision (only
# unambiguous business KPIs) so "propose to define" never fires on chatter. Each
# (phrase, slug); longer phrases first so "average order value" wins over "value".
_KPI_TERMS: list[tuple[str, str]] = [
    ("average order value", "aov"),
    ("conversion rate", "conversion_rate"),
    ("retention rate", "retention_rate"),
    ("churn rate", "churn_rate"),
    ("gross margin", "gross_margin"),
    ("profit margin", "profit_margin"),
    ("lifetime value", "ltv"),
    ("customer lifetime value", "ltv"),
    ("repeat purchase rate", "repeat_purchase_rate"),
    ("revenue", "revenue"),
    ("churn", "churn_rate"),
    ("retention", "retention_rate"),
    ("conversion", "conversion_rate"),
    ("arpu", "arpu"),
    ("aov", "aov"),
    ("ltv", "ltv"),
    ("clv", "ltv"),
]


def propose_undefined_metrics(question: str, metrics: list) -> list[dict]:
    """B-7 propose-to-define — KPI concepts the question names that NO registered
    metric governs. Each is a candidate the user can define so it becomes enforceable.

    High-precision: only well-known KPI phrases, and only when no governed metric
    already covers the concept (by name, slug, or label) — so a governed KPI is never
    re-proposed. Returns ``[{slug, phrase}]`` (one per slug), or ``[]``."""
    q = (question or "").lower()
    if not q:
        return []

    def _covered(slug: str, phrase: str) -> bool:
        # Is THIS concept already governed? Match the metric to the slug/phrase only —
        # NOT to the whole question (a governed metric named elsewhere in the question
        # must not suppress an unrelated ungoverned KPI also mentioned).
        for m in metrics or []:
            name = (getattr(m, "name", "") or "").lower()
            label = (getattr(m, "label", "") or "").lower()
            if slug == name or phrase == name or (label and (phrase in label or label in phrase)):
                return True
        return False

    out: list[dict] = []
    seen: set[str] = set()
    for phrase, slug in _KPI_TERMS:
        if phrase in q and slug not in seen and not _covered(slug, phrase):
            seen.add(slug)
            out.append({"slug": slug, "phrase": phrase})
    return out


def enforcement_summary(verdicts: list[dict]) -> Optional[dict]:
    """Roll verdicts into one enforcement record for the journal. None when there
    was nothing to enforce."""
    if not verdicts:
        return None
    used = [v["metric"] for v in verdicts if v["status"] == "used"]
    drift = [v["metric"] for v in verdicts if v["status"] == "drift"]
    return {"targeted": len(verdicts), "used": used, "drift": drift,
            "enforced": len(drift) == 0}


# ── Declared filters: the rows a governed formula is over ─────────────────────
#
# `check_metric_enforcement` above compares formula text, so a statement computing
# `SUM(sale_price)` over every row read "used" against a revenue declared over
# `status <> 'Cancelled'`. The formula is half the definition. These build the other
# half as plain rules for `sql.metric_filter_guard`, which the executor applies to a
# statement a model wrote — the platform side may not import this package, so the rules
# cross the boundary as dicts.

#: The question the statements now executing are in answer to. A ContextVar so the
#: phase queries' worker threads (which copy the context) and concurrent turns each
#: read their own.
_QUESTION: ContextVar[str] = ContextVar("enforcement_question", default="")

#: Arc OC-3 — rules the run itself declared once its intake had read them: a keyed metric the question frame resolved
#: is computed over the rows its statement keeps and the objects the question's rules chose, and the question's words
#: alone cannot say which objects those are. A list HELD for the run (`answering`, `holding`) and filled in place
#: (`declare`), so a step that runs after the intake in a copy of the run's context reads what the intake declared.
#: None outside a run: there is nowhere to declare to.
_DECLARED: ContextVar[Optional[list]] = ContextVar("enforcement_declared", default=None)


@contextmanager
def answering(question: str):
    """Everything executed inside is in answer to ``question``."""
    token = _QUESTION.set(question or "")
    held = _DECLARED.set([])
    try:
        yield
    finally:
        _DECLARED.reset(held)
        _QUESTION.reset(token)


def holding(rules: Optional[list] = None) -> None:
    """Hold the run's declared rules in the CURRENT context — for a run whose every step executes in one copied
    context it then discards (the deep graph's stream, `routers.investigations._investigation_stream`). ``rules``
    are ones the run declared before (a resumed run's intake does not run again)."""
    _DECLARED.set(list(rules or ()))


def declare(rules: list) -> bool:
    """The run's declared rules, from here on. False when no run holds any — nothing is declared then."""
    held = _DECLARED.get()
    if held is None:
        return False
    held[:] = list(rules or ())
    return True


def _reach(question: str, metric) -> int:
    """How much of the question this metric's own words account for — what decides
    between two metrics the question names at once ("net merchandise revenue" is also a
    question containing "revenue")."""
    q = (question or "").lower()
    name = (getattr(metric, "name", "") or "").lower()
    label = (getattr(metric, "label", "") or "").lower()
    spoken = name.replace("_", " ")
    found = [len(t) for t in (name, spoken, label) if t and t in q]
    words = [w for w in re.findall(r"[a-z]+", label) if len(w) >= 4]
    if words and all(w in q for w in words):
        found.append(sum(len(w) for w in words))
    return max(found, default=0)


def person_words(question: str) -> str:
    """The question as a person asked it: a scheduled run's generated block (its observation
    window, the previous report it quotes) removed, so "returns" in a quoted report is never
    read as the person asking for returns to be excluded."""
    try:
        from pramanyx.automations.temporal import ask_of
        return ask_of(question or "")
    except Exception:  # noqa: BLE001 — the raw question is the honest fallback
        return question or ""


def declared_filter_rules(question: str, metrics: list, dialect: str = "duckdb") -> list[dict]:
    """``[{"metric", "formula", "tables", "filters"}]`` for each metric whose declared
    filter a statement answering ``question`` must carry.

    Three conditions, each a refusal to guess: the metric is APPROVED (a person stands
    behind the filter — a draft's is a proposal), the question TARGETS it (``COUNT(id)``
    is a declared formula, and counting a table is not thereby asking for units sold),
    and it declares a table and a filter (there is something to put somewhere).

    A metric stored as a one-measure statement is read for its measure, its table and its
    WHERE (`sql.metric_filter_guard.measure_of`); the ``filters`` field and the statement's
    own conditions are one list, each said once.

    Two targeted metrics with ONE formula over ONE table and different filters — revenue
    and net merchandise revenue are both ``SUM(sale_price)`` over order lines — cannot both
    own a statement's ``SUM(sale_price)``. The one whose words account for more of the
    question does; a tie makes no rule, and the statement runs as its author wrote it."""
    from pramanyx.sql.metric_filter_guard import measure_of, same_condition, same_formula

    found: list[tuple[int, dict]] = []
    aimed = targeted_names(question, metrics)
    for m in metrics or []:
        if (getattr(m, "status", "") or "") != "approved" or getattr(m, "name", "") not in aimed:
            continue
        measure = measure_of(getattr(m, "sql", "") or "", dialect)
        if measure is None:
            continue
        tables = measure["tables"] or [
            str(t).strip() for t in (getattr(m, "tables", None) or []) if str(t).strip()]
        filters: list[str] = []
        for f in [*(getattr(m, "filters", None) or []), *measure["filters"]]:
            f = str(f).strip()
            if f and not any(same_condition(f, kept, dialect) for kept in filters):
                filters.append(f)
        if not tables or not filters:
            continue
        # `asked` travels with the rule so the guard can tell a population the QUESTION chose
        # ("revenue excluding returns") from one the writer borrowed from a sibling metric —
        # the person's words only, never a scheduled run's generated context block.
        found.append((_reach(question, m), {"metric": m.name, "formula": measure["formula"],
                                            "tables": tables, "filters": filters,
                                            "asked": person_words(question)}))

    def _rivals(a: dict, b: dict) -> bool:
        return (same_formula(a["formula"], b["formula"], dialect)
                and {t.lower() for t in a["tables"]} & {t.lower() for t in b["tables"]}
                and not (len(a["filters"]) == len(b["filters"])
                         and all(any(same_condition(x, y, dialect) for y in b["filters"])
                                 for x in a["filters"])))

    out: list[dict] = []
    for reach, rule in found:
        others = [(r, o) for r, o in found if o is not rule and _rivals(rule, o)]
        if any(r >= reach for r, _ in others):
            continue                            # out-reached, or tied: no rule from this one
        if not any(o["metric"] == rule["metric"] and same_formula(o["formula"], rule["formula"], dialect)
                   and {t.lower() for t in o["tables"]} == {t.lower() for t in rule["tables"]}
                   for o in out):
            out.append(rule)
    return out


def declared_filter_notes(sql: str, connection_id: str, dialect: str = "duckdb") -> list[str]:
    """What a person's own SQL is told when it measures a declared metric over that metric's table
    without the metric's filter — one sentence per measure, never a rewrite.

    A statement run from the SQL Editor met no guard: `SELECT SUM(sale_price) FROM order_items`
    quietly counted cancelled lines and read as revenue (2026-10-02). The agent's guard adds the
    filter, because the agent answers a question that asked for the metric; a person's statement
    asked for nothing but itself, so it runs as written and is told what it is not. Unlike the
    agent's rules, every approved metric is read — there is no question to say which is meant —
    and metrics that share one formula over one table are named together, each with its filter.
    Empty when the statement deals with each filter (applies it, or cuts or filters by its column)
    and on any failure to read the catalogue or the statement."""
    if not (sql or "").strip() or not connection_id:
        return []
    try:
        from pramanyx.semantic.metrics import list_metrics
        from pramanyx.sql.metric_filter_guard import (
            enforce_metric_filters, measure_of, same_condition, same_formula,
        )
        missed: list[dict] = []
        for m in list_metrics(connection_id=connection_id) or []:
            if (getattr(m, "status", "") or "") != "approved":
                continue
            measure = measure_of(getattr(m, "sql", "") or "", dialect)
            if measure is None:
                continue
            tables = measure["tables"] or [str(t).strip() for t in (getattr(m, "tables", None) or []) if str(t).strip()]
            filters: list[str] = []
            for f in [*(getattr(m, "filters", None) or []), *measure["filters"]]:
                f = str(f).strip()
                if f and not any(same_condition(f, kept, dialect) for kept in filters):
                    filters.append(f)
            if not tables or not filters:
                continue
            rule = {"metric": m.name, "formula": measure["formula"], "tables": tables, "filters": filters}
            _, applied = enforce_metric_filters(sql, [rule], dialect)
            if applied:
                missed.append({**rule, "label": str(getattr(m, "label", "") or m.name),
                               "table": applied[0]["table"]})
        notes: list[str] = []
        while missed:
            first = missed.pop(0)
            group = [first] + [o for o in missed if same_formula(o["formula"], first["formula"], dialect)
                               and o["table"].lower() == first["table"].lower()]
            missed = [o for o in missed if o not in group]
            what = f"{first['formula']} over {first['table']}"
            if len(group) == 1:
                notes.append(f"declared filter: {what} is the declared metric {first['label']}, which keeps "
                             f"{' AND '.join(first['filters'])} — this statement does not, so its figure is "
                             f"not {first['label']}. It ran as written.")
            else:
                named = " and ".join(f"{g['label']} ({' AND '.join(g['filters'])})" for g in group)
                none = "neither filter" if len(group) == 2 else "none of their filters"
                notes.append(f"declared filter: {what} is declared as {named} — this statement applies "
                             f"{none}, so its figure is {'neither' if len(group) == 2 else 'none of them'}. "
                             "It ran as written.")
        return notes
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "declared-filter notes are best-effort; the statement's result stands without them",
                 counter="metric.declared_filter_notes")
        return []


def rules_for_statement(connection_id: str, question: Optional[str] = None,
                        dialect: str = "duckdb", schema_name: Optional[str] = None) -> Optional[list]:
    """The declared-filter rules for a statement about to run on ``connection_id`` — for
    ``question``, or for the one bound by :func:`answering`. ``dialect`` is the engine's:
    a stored metric statement is written for it. ``None`` when there is no question or no
    connection (nothing to enforce, and the executor then leaves the statement exactly as
    written) and on any failure to read the catalogue. The rules the run itself declared (`declare`) ride after the
    question's, whatever the question's words target."""
    declared = list(_DECLARED.get() or ())
    asked = question if question else _QUESTION.get()
    if not asked or not connection_id:
        return declared or None
    try:
        from pramanyx.semantic.metrics import list_metrics
        visible = (list_metrics(connection_id=connection_id, schema_name=schema_name) if schema_name
                   else list_metrics(connection_id=connection_id))
        return (declared_filter_rules(asked, visible,
                                      dialect or "duckdb") + declared) or None
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "declared-filter rules are best-effort; the statement runs as written",
                 counter="metric.declared_filter_rules")
        return declared or None
