"""How a governed answer is spoken in a team chat or direct message."""
from __future__ import annotations

import re

SURFACE = "Collab"

# The model already writing the answer has both the data and the agent's constraints.
# Don't add a second paraphrase that could change a fact.
VOICE = (
    "You're replying to a colleague in a chat thread. Answer their actual question in their language. "
    "Use everyday words, active verbs and natural contractions. Lead with the answer, including the unit "
    "and time period when relevant. For a simple count, one short sentence can be enough. "
    "When you checked something, speak in the first person. Use short sentences instead of semicolons. "
    "For example, 'I counted 24 deliveries across all three sites.' Use the real scope and values only. "
    "For a simple total using an approved metric, run its definition as given. Don't add joins "
    "or filters just because the question names who performed the action. Preserve requested "
    "breakdowns and restrictions. Only credit an approved metric if the calculation confirms it. "
    "Today's date is not a data cutoff. For an overall total with no date filter, say 'across all "
    "available records' or 'in total'. Never infer a date from when you ran the query. "
    "For a comparison, say who led, by how much if known, and why that matters if supported. "
    "For a follow-up, pick up where you left off without repeating the question or recap. "
    "Avoid greetings, headings, report labels, database field names, canned offers and emoji. "
    "Keep important limitations visible. If you can't verify the requested answer, say what's missing "
    "and what would resolve it, or ask one specific question. Never pair a refusal with provisional figures. "
    "Use only supported facts. Keep required caveats, instructions and evidence rules intact."
)

# Older conversations may have a refusal above a separate, successful-looking
# narrative and grid. Neither is evidence for the next turn.
_REFUSAL = re.compile(
    r"\b(?:(?:i|we) (?:can't|cannot|couldn't|could not)|(?:i'm|we're|i am|we are) unable to)\s+"
    r"(?:reliably |safely )?(?:report|verify|provide|calculate|confirm|give|answer|access|find|use|validate|"
    r"determine|retrieve|share|compute|establish|check|show|tell|run|complete)\b"
    r"|\b(?:metric|measure|count|figure|answer|total|result|data|number)s?\b[^.!?\n]{0,90}"
    r"\b(?:is|was|are|were) (?:not available|unavailable|withheld|not approved|not verified)\b",
    re.I,
)


def declined(text: str) -> bool:
    return bool(_REFUSAL.search(text.replace("’", "'").replace("*", "").replace("\x60", "")))


_WITHHELD = "I couldn’t verify that from the available data, so I’ve left out the estimate."
_FAILED = "I couldn’t finish that check. Can you try again here?"


def withhold(post: dict, *, blocked=False, clarification="") -> dict:
    """A guard veto supersedes every generated field, including a mixed refusal."""
    text = post["text"].strip()
    if post.get("failed"):
        text = _FAILED
    elif blocked:
        text = _WITHHELD
    elif clarification:
        text = clarification
    elif not (post.get("unverified") and post.get("clarifying")):
        if post.get("unverified") or not declined(text) or re.search(r"\d|[.!?]\s+\S", text):
            text = _WITHHELD
    return {**post, "text": text, "unverified": True, "details": "", "grid": None,
            "warnings": [], "sources": []}


def thread_for_reader(posts: list[dict]) -> list[dict]:
    """Older composers silently reused a routed specialist on unmentioned follow-ups."""
    questions = {p["id"]: p for p in posts if p.get("ask_connection")}
    previous = {}
    visible = []
    for post in posts:
        question = questions.get(post.get("answer_to"))
        if question and post.get("agent"):
            key = (post.get("reply_to"), question["ask_connection"])
            # Explicit mentions were removed from the stored analysis question,
            # but remain in the original message. Respect any intentional switch.
            if (question.get("reply_to") and previous.get(key) == post["agent"]
                    and question.get("question") == question["text"].strip()):
                post = {**post, "routed": True}
            previous[key] = post["agent"] if post.get("routed") else None
        visible.append(for_reader(post))
    return visible


def for_reader(post: dict) -> dict:
    # Present the assistant the person addressed, including in old threads,
    # previews and activity. Keep the executing agent ID for provenance.
    if post.get("agent") and post.get("routed"):
        post = {**post, "sender": "agent:Coworker"}
    if post.get("agent") and (post.get("failed") or post.get("unverified")
                              or declined(post["text"]) or declined(post.get("details") or "")):
        return withhold(post)
    if post.get("agent"):
        post = {**post, "text": _single_lead(post["text"])}
    return post


def _single_lead(text: str) -> str:
    """A saved headline may run straight into the same opening sentence."""
    for boundary in re.finditer(r"\s+", text[:400]):
        if boundary.start() < 24:
            continue
        rest = text[boundary.end():]
        if rest.startswith(text[:boundary.start()]) and rest[boundary.start():].startswith((".", "!", "?")):
            return rest
    return text


def _calculation(statement: str):
    """Compare a scalar aggregate with its governed projection, including schema and WHERE."""
    import sqlglot
    from sqlglot import exp

    def source(query):
        clause = query.args.get("from_") or query.args.get("from")
        return clause.this if clause else None

    query = sqlglot.parse_one(statement)
    if not isinstance(query, exp.Select) or len(query.expressions) != 1:
        return None
    table = source(query)
    # The metric engine renames its result through a pass-through SELECT.
    # Only unwrap a direct column reference, never arithmetic or another filter.
    if isinstance(table, exp.Subquery):
        ref = query.expressions[0].unalias()
        inner = table.this
        if (not isinstance(ref, exp.Column) or not isinstance(inner, exp.Select)
                or len(inner.expressions) != 1 or ref.name != inner.expressions[0].alias
                or any(v for k, v in query.args.items() if k not in {"expressions", "from", "from_"})):
            return None
        query = inner
        table = source(query)
    if not isinstance(table, exp.Table) or query.args.get("joins") or query.find(exp.Subquery):
        return None
    measure = query.expressions[0].unalias().unnest()
    if not isinstance(measure, exp.AggFunc) or query.args.get("group"):
        return None
    # The platform caps result rows after aggregation. A positive limit on
    # one scalar does not change the calculation.
    limit = query.args.get("limit")
    if limit and isinstance(limit.expression, exp.Literal) and limit.expression.is_int and int(limit.expression.this) > 0:
        query.set("limit", None)
    for col in query.find_all(exp.Column):
        if col.table and col.table == table.alias_or_name:
            col.set("table", None)
    table.set("alias", None)
    query.set("expressions", [measure])
    where = query.args.get("where")
    if where:
        where.set("this", where.this.unnest())
    return query


def checked_measure(question: str, connection: str, schema: str, sql: str, *, plan=None) -> str:
    """Use the same formula and filter verdict as the receipt, never just a name match."""
    if not sql or not re.search(r"\bapproved\b", question, re.I):
        return ""
    from pramanyx.semantic.enforcement import check_metric_enforcement
    from pramanyx.semantic.execution_plan import definition_digest, matches_receipt
    from pramanyx.semantic.metrics import ambiguous_dataset, metrics_named_in

    try:
        metrics = [m for m in metrics_named_in(question, connection, schema) if m.status == "approved"]
        if len({m.name for m in metrics}) != 1 or ambiguous_dataset(metrics):
            return ""
        # A bound plan can include governed joins or a requested time window.
        # Prefer that exact receipt to inferring the calculation from SQL.
        if plan:
            from pramanyx.db.connection import result_cache_tenancy
            payload = {"sql": sql, "answer_policy": result_cache_tenancy()}
            if not matches_receipt(plan, payload, connection):
                return ""
            for metric in metrics:
                if plan["definition_digest"] == definition_digest(metric):
                    return metric.label or metric.name.replace("_", " ")
            return ""
        executed = _calculation(sql)
        if executed is None or not all(_calculation(m.sql) == executed for m in metrics):
            return ""
        if any(v["status"] == "used" for v in check_metric_enforcement(question, sql, metrics)):
            return metrics[0].label or metrics[0].name.replace("_", " ")
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "leave out the chat attribution when the definition cannot be checked",
                 counter="collab.metric_attribution")
    return ""


def compose(post: dict, *, guards=(), clarification="", measure="") -> dict:
    """Promote short prose while leaving structured notes available with the source."""
    text, body = post["text"].strip(), (post.get("details") or "").strip()
    blocked = any(g.get("action") in {"not_answered", "withheld the answer", "refused", "blocked"}
                  for g in guards)
    if blocked or clarification or declined(text) or declined(body):
        if clarification and not blocked:
            post = {**post, "clarifying": True}
        return withhold(post, blocked=blocked, clarification=clarification)

    lead = text.rstrip(".!?")
    if lead and body.startswith(lead) and body[len(lead):].startswith((". ", "! ", "? ", ".\n")):
        text, body = body[:len(lead) + 1], body[len(lead) + 1:].strip()
    elif body == text or body.startswith((text + " ", text + "\n")):
        body = body[len(text):].strip()
    if body and body.casefold().strip(". ") == text.casefold().strip(". "):
        body = ""
    # A short explanation belongs in the conversation. Keep labelled notes,
    # code, lists and long reports in the disclosure.
    # Keep a second explanation of the same figures in the disclosure.
    figures = set(re.findall(r"\d+(?:[.,]\d+)*%?", body))
    repeats = figures and figures.issubset(re.findall(r"\d+(?:[.,]\d+)*%?", text))
    if (body and not repeats and len(body) <= 340 and len(text) + len(body) <= 540
            and not re.search(r"^\s*(?:[-*>|] |#{1,6} |\d+[.)] |\*{0,2}[\w ]{1,24}:)", body)
            and "\n" not in body and not text.endswith("?")):
        text += " " + body
        body = ""
    if (measure and len(text) < 310 and post.get("grid") and not text.endswith("?")
            and not re.search(r"\bapproved\b", text, re.I)):
        text += f" I used the approved “{measure}” metric."
    return {**post, "text": _single_lead(text), "details": body}
