"""Decision evidence, upstream through immutable Record ids and downstream to deliveries.

A receipt describes a set of statements. It does not prove that each column
contributed to each metric, or that the reader looked at a particular chart.
Keep those facts as separate branches. Only traverse deliveries on demand.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict, deque
from collections.abc import Callable
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import datetime
from functools import lru_cache

from fastapi import HTTPException

from pramanyx.agent.chart_vocab import ENGINE_ONLY_HINTS, LEGACY_SHAPE_HINTS, MODEL_CHART_TYPES
from pramanyx.db.metric_snapshot import source_fingerprint
from pramanyx.explorer.access import visible_findings
from pramanyx.govern import departure_store
from pramanyx.govern.retrieval_trim import caller_clearances
from pramanyx.govern.tags import check
from pramanyx.kernel.ledger import CHAT_ANSWER_KIND, Ledger
from pramanyx.metastore.models import artifact_securable
from pramanyx.org.context import current_org_id
from pramanyx.semantic.answer_comparison import receipt_owner, visibility
from pramanyx.semantic.execution_plan import matches_receipt
from pramanyx.trust.lineage_edges import column_edges, columns_from_lineage, dialect_for_connection
from pramanyx.workspace.context import current_workspace_id

_MAX_ARTIFACTS = 500
_CHARTS = (*MODEL_CHART_TYPES, *ENGINE_ONLY_HINTS, *LEGACY_SHAPE_HINTS, "delta_bar", "table")
_VERSION = re.compile(r"[a-f0-9]{64}\.[a-f0-9]{64}")
_EMAIL = re.compile(r"email:([a-z0-9._%+-]+@[a-z0-9.-]+)", re.I)


@dataclass(frozen=True)
class Edge:
    source: str
    target: str
    relation: str
    status: str = "verified"

    def sort_key(self):
        return self.source, self.target, self.relation, self.status


def readable_artifact(row: dict) -> bool:
    return check(artifact_securable(row["kind"], row["id"]), caller_clearances()).allowed


def _single_source(row, rows):
    # Use the same catalog identities as the exact receipt route. This walk's
    # table and policy checks apply to one connection only.
    from pramanyx.routers.receipt import receipt_source_ids

    try:
        return receipt_source_ids(row, [{"ref": ref} for _, _, ref, _ in rows]) == {row["conn_id"]}
    except (ValueError, TypeError, AttributeError):
        return False


def _deliveries(connection, reference, *, finding):
    """Scoped, bounded projection. A finding share has no investigation ID.

    Never read message bodies, previews, receipts, owners or trigger targets.
    Limit *after* tenant and source filtering, including on the shared backend.
    """
    match = ("kind='finding_share' AND source_kind='finding' AND source_id=? AND investigation_id=''"
             if finding else "investigation_id=?")
    with departure_store._LOCK, closing(departure_store._connect()) as db:
        return db.execute(
            "SELECT kind, ts, source_kind, source_id, delivery, "
            "CASE WHEN delivery='delivered' AND kind IN ('email','slack_post','answer_correction') "
            "THEN target ELSE '' END AS target "
            "FROM departures WHERE org_id=? AND conn_id=? AND state='departed' AND delivery!='not_delivered' AND "
            + match + " ORDER BY ts DESC, id DESC LIMIT 501",
            (current_org_id(), connection, reference),
        ).fetchall()


class Trace:
    def __init__(self, decision: dict):
        self.ledger = Ledger.default()
        self.connection = decision["conn_id"]
        self.root = "decision:" + decision["id"]
        self.owner = receipt_owner()
        scope = source_fingerprint([self.owner, current_workspace_id(), self.root])
        self.key = "decision_lineage:" + scope
        self.previous = self.ledger.artifact_latest(self.key)
        self.versions = {}
        if self.previous:
            # The comparison cache is bounded. Retain only the version pointer,
            # never resurrect values, labels or a revoked answer from a save.
            for _, _, ref, detail in self.ledger.lineage_of_many([self.previous["id"]], relations=["input_version"]):
                if ref.startswith("input_version:"):
                    self.versions[json.loads(detail)["target"]] = ref.removeprefix("input_version:")
        self.edges: set[Edge] = set()
        self.runs: dict[str, tuple[str, str]] = {}
        self.statements: dict[str, list[str]] = {}
        self.truncated = False

    def missing(self, target: str, relation: str) -> None:
        self.edges.add(Edge("missing:" + relation, target, relation, "missing"))

    def walk(self, can_read: Callable[[str, str], bool]) -> None:
        """Never follow a natural key to a replacement claim or receipt."""
        visible = visibility()
        pending = deque([(self.root, "", "")])
        seen = set()
        attempted = set()
        while pending:
            node, parent, relation = pending.popleft()
            if node in seen:
                self.edges.add(Edge(node, parent, relation))
                continue
            if node in attempted or len(attempted) >= _MAX_ARTIFACTS:
                self.truncated |= node not in attempted
                self.missing(parent, relation)
                continue
            attempted.add(node)
            kind, _, aid = node.partition(":")
            row = self.ledger.artifact_by_id(aid)
            if (not row or row["conn_id"] != self.connection or not readable_artifact(row)
                    or (kind != "answer" and row["kind"] != kind)):
                self.missing(parent, relation)
                continue
            rows = self.ledger.lineage_of_many([aid])
            if kind == "answer":
                payload = row["payload"]
                if not _single_source(row, rows):
                    self.missing(parent, relation)
                    continue
                if row["kind"] == "finding":
                    allowed = visible_findings(self.connection, [payload], payload.get("schema_name")).kept
                else:
                    allowed = visible(row)
                if not allowed:
                    self.missing(parent, relation)
                    continue
                sqls = [detail for _, rel, _, detail in rows if rel == "source_sql" and detail]
                plan = payload.get("semantic_plan") or {}
                schema = plan.get("schema") or payload.get("schema_name") or ""
                # A compact primary statement or dossier may be absent from
                # source_sql. Check every recorded statement independently.
                for statement in (payload.get("sql"), (payload.get("dossier") or {}).get("sql")):
                    if statement and statement not in sqls:
                        sqls.append(statement)
                if not sqls or not all(isinstance(sql, str) and can_read(sql, schema) for sql in sqls):
                    self.missing(parent, relation)
                    continue
                self._answer(node, row, rows, sqls)
            else:
                links = ({"relied_on": "claim"} if kind == "decision" else
                         {"warrant:claim": "claim", "warrant:run": "answer"})
                found = False
                for _, rel, ref, _ in rows:
                    if rel in links and ref:
                        pending.append((links[rel] + ":" + ref, node, rel))
                        found = True
                if not found:
                    self.missing(node, "relied_on" if kind == "decision" else "warrant:run")
            if parent:
                self.edges.add(Edge(node, parent, relation))
            seen.add(node)

    def _answer(self, node, row, rows, sqls):
        payload, aid = row["payload"], row["id"]
        self.statements[node] = sqls
        target = "transformation:" + aid
        self.edges.add(Edge(target, node, "executed_sql"))

        saved = self.ledger.kv_get("answer_values_" + self.owner, aid) or {}
        version = saved.get("version") or self.versions.get(target)
        if isinstance(version, str) and _VERSION.fullmatch(version):
            self.edges.add(Edge("input_version:" + version, target, "input_version"))
        else:
            self.missing(target, "input_version")

        info = columns_from_lineage([dict(relation=r, ref=ref, detail=d) for _, r, ref, d in rows])
        cols = {c["table"] + "." + c["column"]: c["confidence"] for c in info["columns"]
                if c["table"] and c["column"]}
        # Legacy compact labels alone are not proof of a source column. Use
        # the existing SQL tracer without opening a source or trusting prose.
        partial = info["level"] != "column" or bool(info["tables_only"]) or not cols
        if partial or len(sqls) > 1:
            parsed = column_edges(sqls, dialect=dialect_for_connection(self.connection), limit=len(sqls))
            for relation, ref, _ in parsed:
                if relation == "column" and ref.startswith("column:"):
                    cols.setdefault(ref.removeprefix("column:"), None)
        for column, confidence in cols.items():
            self.edges.add(Edge("column:" + column, target, "reads",
                                "verified" if confidence == "certain" else "inferred"))
        # The answer writer caps the recorded statement set at six.
        if partial or len(sqls) >= 6:
            self.missing(target, "reads")

        metrics = {ref for _, rel, ref, _ in rows if rel == "metric_used" and ref.startswith("metric:")}
        plan = payload.get("semantic_plan")
        if matches_receipt(plan, payload, self.connection) and plan.get("metric"):
            metrics.add("metric:" + plan["metric"])
        for metric in metrics:
            self.edges.add(Edge(metric, target, "metric_used"))
        if not metrics:
            self.missing(target, "metric_used")
        chart = payload.get("chart_type")
        if chart in _CHARTS and chart != "auto":
            self.edges.add(Edge("visualization:" + aid + "/" + chart, node, "chart_intent"))
        else:
            self.missing(node, "chart_intent")

        # A departure cites the investigation, not a version. Never attach
        # another version's audience to this receipt.
        if row["version"] != 1 or row["superseded_by"]:
            return
        if row["kind"] == "finding":
            fid = payload.get("id")
            if isinstance(fid, str) and fid and row["natural_key"] == f"insight:{self.connection}:{fid}":
                self.runs[node] = ("finding", fid)
            return
        prefix = "chat" if row["kind"] == CHAT_ANSWER_KIND else "ada"
        key = f"{prefix}:{self.connection}:"
        if row["natural_key"].startswith(key):
            run = row["natural_key"][len(key):]
            other = "ada" if prefix == "chat" else "chat"
            if run and ":" not in run and not self.ledger.artifact_latest(f"{other}:{self.connection}:{run}"):
                self.runs[node] = (prefix, run)

    def _rooms(self, inbox, channels):
        """Reopen only the caller's own invitations and current participant rooms."""
        from pramanyx.record import mission, mission_review

        invites = self.ledger.artifacts_by_key_prefix(inbox._key(inbox.who), kind="private_channel", limit=501)
        self.truncated |= len(invites) > 500
        for invitation in invites[:500]:
            if room := inbox.open(invitation):
                yield room, "shared_answer"
        scope, visible, team = channels
        yield team, "team_answer"
        missions = mission.list_missions(conn_id=self.connection, limit=501)
        self.truncated |= len(missions) > 500
        for item in missions[:500]:
            if (self.connection not in item.scope.connections or inbox.who not in (item.owner, item.written_by)
                    or not all(visible(c) for c in item.scope.connections)):
                continue
            try:
                room = mission_review.Review(item, scope, visible)
            except HTTPException as exc:
                if exc.status_code != 403:
                    raise
                continue
            yield room, "mission_answer"

    def _eligible(self, inbox, node, member):
        """Invitation eligibility alone doesn't check live workspace or object grants."""
        from pramanyx.db.connection import result_cache_tenancy, result_replay_allowed
        from pramanyx.evals.schedule_access import acting
        from pramanyx.ontology.security_sql import history_snapshot
        from pramanyx.rbac import Permission
        from pramanyx.rbac.resolver import has_permission
        from pramanyx.security.authz import Principal
        from pramanyx.sql.rls import PolicyRefused
        from pramanyx.workspace.catalog_access import Reader

        if not inbox or not inbox.eligible(member):
            return False
        principal = Principal(org_id=inbox.org, user_id=member.removeprefix("user:"))
        reader = Reader(principal, service=False, agent=False)
        with acting((inbox.org, inbox.workspace, member, "")), history_snapshot(self.connection):
            if not reader.permits(inbox.workspace) or not has_permission(principal, Permission.RESOURCE_READ):
                return False
            policy = result_cache_tenancy()
            try:
                return bool(policy and policy.startswith("rp:") and all(
                    result_replay_allowed(self.connection, sql, policy) for sql in self.statements[node]))
            except PolicyRefused:
                return False

    def _exact_reply(self, room, row, post):
        """Apply the conversation's own withheld-reply rules, including thread context."""
        from pramanyx.answer.collab import thread_for_reader

        prefix = room._prefix("mission_post")
        question_key = prefix + row["natural_key"].removeprefix(prefix + "answer-")
        context = []
        for pid in dict.fromkeys((post["answer_to"], post.get("reply_to") or post["answer_to"])):
            parent = self.ledger.artifact_by_id(pid)
            if (not parent or parent["kind"] != "mission_post" or parent["superseded_by"]
                    or not parent["natural_key"].startswith(prefix) or parent["conn_id"] != room.connection
                    or (pid == post["answer_to"] and parent["natural_key"] != question_key)):
                return False
            item = room._read("mission_post", parent)
            if (item.get("ref") != room.subject or item.get("channel", "General") != post.get("channel", "General")
                    or (pid == post["answer_to"] and item.get("ask_connection", self.connection) != self.connection)):
                return False
            context.append(item)
        return not thread_for_reader([*context, post])[-1].get("unverified")

    def _sealed_audience(self, inbox, answers, channels, eligible):
        """Exact sealed replies only. A team channel has no historical named roster."""
        from pramanyx.db.connection import result_cache_tenancy
        from pramanyx.evals.schedule_access import acting

        edges = set()
        withheld = False
        remaining = 5000
        scope, _, _ = channels
        mission_access = {}
        for room, relation in self._rooms(inbox, channels):
            rows = self.ledger.artifacts_by_key_prefix(room._prefix("mission_post") + "answer-",
                                                       kind="mission_post", limit=remaining + 1)
            for row in rows[:remaining]:
                post = room._read("mission_post", row)
                node = "answer:" + str(post.get("receipt") or "")
                if node not in answers:
                    continue
                if (not post.get("agent") or not post.get("answer_to") or post.get("ref") != room.subject
                        or row["conn_id"] != room.connection or not self._exact_reply(room, row, post)):
                    withheld = True
                    continue
                if relation == "team_answer":
                    edges.add(Edge(node, "delivery:team", relation))
                    withheld = True
                    continue
                if relation == "mission_answer":
                    edges.add(Edge(node, "delivery:mission", relation))
                # A private group is a single sealed audience. Never report
                # a subset after a member loses access.
                if relation == "shared_answer" and any(
                        not eligible(node, member) for member in room.members if member != inbox.who):
                    withheld = True
                    continue
                for member in room.members:
                    if member == inbox.who:
                        continue
                    if not eligible(node, member):
                        withheld = True
                        continue
                    if relation == "mission_answer":
                        # Unlike a private invitation, a mission is partitioned by
                        # the exact policy token, which can include a user's ID.
                        if member not in mission_access:
                            with acting((inbox.org, inbox.workspace, member, "")):
                                mission_access[member] = result_cache_tenancy() == scope[3]
                        if not mission_access[member]:
                            withheld = True
                            continue
                    edges.add(Edge(node, "recipient:" + member.removeprefix("user:"), relation))
            remaining -= len(rows)
            if remaining <= 0:
                self.truncated = True
                break
        return edges, withheld

    def _slack_direct(self, row):
        """Never treat a channel, conversation id or newly linked account as a recipient."""
        from pramanyx.identity.store import get_link, links_for_user
        from pramanyx.slackbots.store import get_bot

        match = re.fullmatch(r"([^:]+):([UW][A-Z0-9]{8,})", row["target"])
        if not match:
            return None
        bot_id, external = match.groups()
        bot = get_bot(bot_id)
        if (not bot or not bot.enabled or bot.workspace_id != current_workspace_id() or bot.connection_id != self.connection
                or not bot.workspace_id or bot.bot_user_id == external):
            return None
        person = get_link("slack", external)
        if not person or ":" in person:
            return None
        link = next((r for r in links_for_user(person)
                     if r["provider"] == "slack" and r["external_id"] == external), None)
        if not link:
            return None
        try:
            sent = datetime.fromisoformat(row["ts"])
            if (sent.tzinfo is not None and datetime.fromisoformat(link["linked_at"]) < sent
                    and datetime.fromisoformat(bot.updated_at) < sent):
                return person
        except (ValueError, TypeError):
            return None
        return None

    def reverse(self, column: str, inbox, *, channels) -> dict | None:
        """Reach only answers downstream of this exact, qualified column."""
        outgoing = defaultdict(list)
        for edge in self.edges:
            if edge.status != "missing":
                outgoing[edge.source].append(edge)
        if not column.startswith("column:") or column not in outgoing:
            return None

        @lru_cache(maxsize=512)
        def eligible(node, member):
            return self._eligible(inbox, node, member)

        queue = deque([column])
        seen = set()
        edges = set()
        withheld = inbox is None
        answers = set()
        while queue:
            node = queue.popleft()
            if node in seen:
                continue
            seen.add(node)
            for edge in outgoing[node]:
                edges.add(edge)
                queue.append(edge.target)
            if not node.startswith("answer:"):
                continue
            answers.add(node)
            if node not in self.runs:
                withheld = True
                continue
            origin, reference = self.runs[node]
            finding = origin == "finding"
            rows = _deliveries(self.connection, reference, finding=finding)
            self.truncated |= len(rows) > 500
            for row in rows[:500]:
                if row["delivery"] != "delivered":
                    withheld = True
                    continue
                # A confirmed transport is stronger evidence than the association
                # between an investigation and one particular answer. Do not expose
                # endpoint names, bot IDs, trigger IDs, payloads or external IDs.
                kind = row["kind"]
                if kind == "answer_correction":
                    if origin != "chat" or row["source_kind"] != "answer" or row["source_id"] != reference:
                        withheld = True
                        continue
                elif kind == "recommendation" and row["source_kind"] == "analysis" and row["source_id"] != reference:
                    withheld = True
                    continue
                elif not finding and kind not in ("email", "slack_post", "notify", "recommendation", "review_question"):
                    withheld = True
                    continue
                via = "finding" if finding else "investigation"
                source = via + ":" + node.removeprefix("answer:")
                edges.add(Edge(node, source, via + "_reference", "inferred"))
                edges.add(Edge(source, "delivery:" + kind, "confirmed_delivery"))
                person = None
                if kind == "email" and (match := _EMAIL.fullmatch(row["target"])):
                    person = match[1].lower()
                elif kind in ("slack_post", "answer_correction") and inbox:
                    person = self._slack_direct(row)
                if not person or not eligible(node, "user:" + person):
                    withheld = True
                    continue
                relation = {"slack_post": "slack_direct", "answer_correction": "correction_direct",
                            "email": "investigation_delivery"}[kind]
                edges.add(Edge(node, "recipient:" + person, relation, "inferred"))
        if inbox and answers:
            audience, hidden = self._sealed_audience(inbox, answers, channels, eligible)
            edges.update(audience)
            withheld |= hidden
        return {"edges": [asdict(e) for e in sorted(edges, key=Edge.sort_key)], "withheld": withheld, "truncated": self.truncated}

    def result(self, *, save: bool = False) -> dict:
        """Retain structural edges, never a new copy of private labels or recipients.

        The ids of the decision, claims and answers resolve their immutable
        evidence. Fingerprint labels that could disclose schema or metric names
        to a generic artifact reader. Reauthorize and reconstruct on every read.
        """
        def pointer(node):
            kind, _, value = node.partition(":")
            if kind in ("column", "metric"):
                return kind + ":" + source_fingerprint([self.connection, value])
            return node

        edges = sorted(self.edges, key=Edge.sort_key)
        rows = [(e.relation, pointer(e.source), json.dumps({"target": pointer(e.target), "status": e.status}))
                for e in edges]
        fingerprint = source_fingerprint(rows)
        saved = bool(self.previous and self.previous["payload"].get("digest") == fingerprint)
        if save and not saved:
            self.ledger.artifact_write("decision_lineage", self.key, {"decision": self.root, "digest": fingerprint},
                                       conn_id=self.connection, lineage=rows)
            saved = True
        return {"root": self.root, "edges": [asdict(e) for e in edges],
                "saved": saved, "truncated": self.truncated}
