"""SQLite store for user-defined agents — data/agents.db (env PRAMANYX_AGENTS_DB)."""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import uuid
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from pramanyx.db.migrations import Migration, add_column_if_missing, run_migrations
from pramanyx.db.sqlite_util import resolve_db_path, tune
from pramanyx.custom_agents.models import UserAgent
from pramanyx.ontology.edit_lock import assurance_write

logger = logging.getLogger(__name__)

# WP-4 — the default was a bare "agents.db", so a live runtime DB materialized at the
# repo root, escaped data/'s gitignore, was tracked in git, and churned every run.
_DEFAULT_DB_PATH = Path("data") / "agents.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS user_agents (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    instructions TEXT NOT NULL DEFAULT '',
    connection_id TEXT NOT NULL DEFAULT '',
    doc_ids TEXT NOT NULL DEFAULT '[]',
    owner TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
"""

# Golden questions — the agent's own regression suite ("measured agents",
# study Part B Phase 3). reference_sql is the ground truth; an evaluation
# generates SQL AS the agent and compares executed results deterministically.
_GOLDENS_SCHEMA = """
CREATE TABLE IF NOT EXISTS user_agent_goldens (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    question TEXT NOT NULL,
    reference_sql TEXT NOT NULL,
    created_at TEXT NOT NULL
)
"""


# WP-4 — additive schema evolution, now on the forward-only migration framework
# (was an ad-hoc PRAGMA table_info probe-and-ALTER block). add_column_if_missing is
# idempotent, so a DB that already grew these via the old idiom is a clean no-op.
_MIGRATIONS = [
    Migration(2, "schema_scope (agent schema scoping)",
              lambda c: add_column_if_missing(c, "user_agents", "schema_scope",
                                              "TEXT NOT NULL DEFAULT ''")),
    Migration(3, "pack_ids (specialist-pack binding preference)",
              lambda c: add_column_if_missing(c, "user_agents", "pack_ids",
                                              "TEXT NOT NULL DEFAULT '[]'")),
    Migration(4, "last_eval (latest golden-suite result JSON)",
              lambda c: add_column_if_missing(c, "user_agents", "last_eval",
                                              "TEXT NOT NULL DEFAULT ''")),
    # VA-2. Verified against the live store before numbering (user_version was 4, and
    # this file's list ended at 4) — the check that a skipped-forever migration taught us
    # to run every time.
    Migration(5, "purpose (short routing line for delegation rosters)",
              lambda c: add_column_if_missing(c, "user_agents", "purpose",
                                              "TEXT NOT NULL DEFAULT ''")),
    # tool_grants column — the field VA-9c declared on the model, GOVERNING_FIELDS
    # counted, config_rev hashed, revisions recorded and action_tools consumed, while
    # this store never persisted it: every agent answered [] and no grant could survive
    # a restart (§1 honest limits, retired 2026-09-02). Verified against the live store
    # before numbering: user_version was 5, one agent row.
    Migration(6, "tool_grants (actions this agent may PROPOSE, by id)",
              lambda c: add_column_if_missing(c, "user_agents", "tool_grants",
                                              "TEXT NOT NULL DEFAULT '[]'")),
    # The workspace that OWNS this agent. Numbered off the LIVE store, not off the list
    # above: `PRAGMA user_version` on the deployed `data/agents.db` returns 6, so 7 is
    # the next migration that will actually run. A number at or below the deployed
    # version is skipped forever and no hermetic test can catch it.
    #
    # Default '' means UNOWNED, and unowned is not a placeholder to be filled in later —
    # it is the honest state of every agent written before workspaces owned anything.
    # Such an agent stays visible wherever its connection is, which is exactly where it
    # was visible yesterday.
    Migration(7, "workspace_id (the sub-tenant that owns this agent)",
              lambda c: add_column_if_missing(c, "user_agents", "workspace_id",
                                              "TEXT NOT NULL DEFAULT ''")),
    # Arc AO-6/AO-7 (2026-10-03). A golden now has a STATUS: `certified` (a person wrote
    # or confirmed its SQL — the only kind the suite counts) or `candidate` (drafted from
    # the catalogue, or an answer a person accepted in use — waiting for a person's SQL).
    # `source` says where it came from; `from_investigation` ties a candidate from use to
    # the turn it came from; `headline` is what that answer said. Every golden written
    # before this is `certified`/`person`, which is what it was. `prev_eval` keeps the
    # stamp before the latest one, so a page can say "pass 7/8 → 8/8". Numbered above the
    # list's last; the live store was at 7.
    Migration(8, "golden status + source + provenance; prev_eval",
              lambda c: (add_column_if_missing(c, "user_agent_goldens", "status",
                                               "TEXT NOT NULL DEFAULT 'certified'"),
                         add_column_if_missing(c, "user_agent_goldens", "source",
                                               "TEXT NOT NULL DEFAULT 'person'"),
                         add_column_if_missing(c, "user_agent_goldens", "from_investigation",
                                               "TEXT NOT NULL DEFAULT ''"),
                         add_column_if_missing(c, "user_agent_goldens", "headline",
                                               "TEXT NOT NULL DEFAULT ''"),
                         add_column_if_missing(c, "user_agent_goldens", "certified_at",
                                               "TEXT NOT NULL DEFAULT ''"),
                         add_column_if_missing(c, "user_agents", "prev_eval",
                                               "TEXT NOT NULL DEFAULT ''"))),
    Migration(9, "Require certified results before an agent release",
              lambda c: add_column_if_missing(c, "user_agents", "require_suite",
                                              "INTEGER NOT NULL DEFAULT 0")),
]

GOLDEN_STATUSES = ("certified", "candidate")
GOLDEN_SOURCES = ("person", "use", "synthetic")

_legacy_checked = False
_SCHEMA_LOCK = threading.Lock()


def _maybe_adopt_legacy_db(target: Path) -> None:
    """One-time relocation of a pre-WP-4 repo-root ``agents.db`` into ``data/``.

    If the old bare-path file exists and the new ``data/agents.db`` does not, consolidate
    it (``VACUUM INTO`` folds any WAL) so agents created before the fix survive. Runs at
    most once per process. Skipped entirely when ``PRAMANYX_AGENTS_DB`` is set (tests /
    on-prem) — a controlled path must never have a repo-root file read out from under it.
    """
    global _legacy_checked
    if _legacy_checked or os.environ.get("PRAMANYX_AGENTS_DB"):
        _legacy_checked = True
        return
    _legacy_checked = True
    legacy = Path("agents.db")
    if target.exists() or not legacy.exists() or legacy.resolve() == target.resolve():
        return
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        src = tune(sqlite3.connect(str(legacy)))
        try:
            src.execute(f"VACUUM INTO '{target}'")
        finally:
            src.close()
        logger.info("relocated legacy agents.db → %s (existing agents preserved)", target)
    except Exception as exc:
        logger.warning("legacy agents.db relocation skipped (%s); using a fresh %s",
                       exc, target)


def _db_path() -> str:
    target = resolve_db_path("PRAMANYX_AGENTS_DB", _DEFAULT_DB_PATH)
    _maybe_adopt_legacy_db(target)
    return str(target)


def _connect() -> sqlite3.Connection:
    from pramanyx.db.backend import connect_store, is_postgres

    # Concurrent directory reads can both see a missing column before either
    # ALTER runs. Serialize SQLite's first open (including WAL setup) through
    # the last version stamp, then release before the caller's transaction.
    with nullcontext() if is_postgres() else _SCHEMA_LOCK:
        conn = connect_store(_db_path())
        conn.row_factory = sqlite3.Row
        conn.execute(_SCHEMA)
        conn.execute(_GOLDENS_SCHEMA)
        run_migrations(conn, _MIGRATIONS, store="user_agents")
        return conn


def _row_to_agent(row: sqlite3.Row) -> UserAgent:
    return UserAgent(
        id=row["id"], name=row["name"], instructions=row["instructions"],
        purpose=(row["purpose"] if "purpose" in row.keys() else ""),
        connection_id=row["connection_id"], schema_scope=row["schema_scope"],
        doc_ids=json.loads(row["doc_ids"] or "[]"),
        pack_ids=json.loads(row["pack_ids"] or "[]"),
        tool_grants=(json.loads(row["tool_grants"] or "[]")
                     if "tool_grants" in row.keys() else []),
        workspace_id=(row["workspace_id"] if "workspace_id" in row.keys() else ""),
        owner=row["owner"], enabled=bool(row["enabled"]),
        last_eval=json.loads(row["last_eval"]) if row["last_eval"] else None,
        created_at=row["created_at"], updated_at=row["updated_at"],
    )


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def validate_agent_draft(*, name=None, instructions=None, connection_id=None,
                         doc_ids=None, schema_scope=None, known_schemas=None) -> list[str]:
    """The agent-payload checks as PROBLEM SENTENCES, no HTTP in sight — one body for
    the create route (which turns them into a 422) and SP-3's draft staging (which
    refuses to stage, and re-checks at accept, with the same words). Extracted so the
    two callers cannot drift; the rules are the route's originals, verbatim in effect.

    SP-7 added the schema: ``schema_scope`` is checked against the connection it will be
    read through (see :func:`schema_scope_problem`), and ``known_schemas`` is the measured
    catalogue when the caller already holds one."""
    from pramanyx.custom_agents.models import INSTRUCTIONS_MAX, NAME_MAX
    problems: list[str] = []
    if name is not None and not (0 < len(str(name).strip()) <= NAME_MAX):
        problems.append(f"name must be 1..{NAME_MAX} chars")
    if instructions is not None and len(str(instructions)) > INSTRUCTIONS_MAX:
        problems.append(f"instructions exceed {INSTRUCTIONS_MAX} chars")
    if connection_id:
        from pramanyx.db.registry import BUILTIN_ID, list_connections
        known = {c.get("id") for c in list_connections()} | {BUILTIN_ID}
        if connection_id not in known:
            problems.append(f"unknown connection '{connection_id}'")
    if doc_ids:
        from pramanyx.knowledge.indexer import get_document
        missing = [d for d in doc_ids if get_document(d) is None]
        if missing:
            problems.append(f"unknown document(s): {', '.join(missing)}")
    if schema_scope:
        problem = schema_scope_problem(str(schema_scope), connection_id, known_schemas)
        if problem:
            problems.append(problem)
    return problems


def schema_scope_problem(schema_scope: str, connection_id=None, known_schemas=None) -> str:
    """SP-7 — a schema the connection does not have, refused only where the schemas are KNOWN.

    Known means one of two measurements. The caller holds the measured catalogue (the
    create flow's drafter reads it) and passes its names. Or the connection PINS a schema
    (``meta.schema_name``): the catalogue then lists that schema and nothing else
    (``routers/catalog.py`` filters on it for every engine), so any other name reads
    nothing through this connection — the user's own draft named ``public`` on a
    connection pinned to ``thelook``, and every ask made as that agent would have been
    forced onto it. With neither, nothing is refused: a schema list nobody read is not an
    absence, and refusing on one would turn a failed probe into a verdict.
    """
    if known_schemas is not None:
        names = sorted({str(s) for s in known_schemas if str(s)})
        if names and schema_scope not in names:
            return (f"schema '{schema_scope}' is not on this connection — its schemas are: "
                    f"{', '.join(names)}")
        return ""
    if not connection_id:
        return ""
    try:
        from pramanyx.db.registry import get_meta
        pinned = str((get_meta(connection_id) or {}).get("schema_name") or "")
    except Exception as exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "a connection whose settings cannot be read has no known schemas; the "
                      "draft is not refused on a read that failed",
                 counter="custom_agents.schema_scope_meta")
        return ""
    if pinned and schema_scope != pinned:
        return (f"schema '{schema_scope}' is not on this connection — it reads schema "
                f"'{pinned}' only")
    return ""


def validate_agent_grants(tool_grants, connection_id: str,
                          schema_scope: str = "") -> list[str]:
    """The grant checks as PROBLEM SENTENCES — one body for the agents routes (422)
    and SP-3's grant proposals (refuse at stage, re-check at accept, same words).
    The rules are the route's originals: a grant NAMES a declared action, a wildcard
    is refused with the standing-grant sentence, and existence is checked only when
    the agent is BOUND to a connection (an unbound agent resolves its roster on the
    ask's connection). The roster read failing open is deliberate — a broken ontology
    load must not block an agent save; the runtime's own refusal still holds."""
    if not tool_grants:
        return []
    problems: list[str] = []
    bad = [g for g in tool_grants if not isinstance(g, str) or not g.strip()]
    if bad:
        problems.append("a grant must be an action id")
    if any(isinstance(g, str) and g.strip() == "*" for g in tool_grants):
        problems.append("a grant names an action, never a roster — '*' would "
                        "re-create the blanket grant that target-bound standing "
                        "grants exist to avoid")
    if problems or not connection_id:
        return problems
    try:
        from pramanyx.ontology.store import load_latest_ontology
        graph = load_latest_ontology(connection_id, schema_scope or None)
        declared = set((getattr(graph, "kinetic_actions", None) or {}).keys()) if graph else set()
    except Exception:
        return problems
    if not declared:
        return problems
    missing = [g for g in tool_grants if g not in declared]
    if missing:
        problems.append(
            f"unknown action id(s) for this connection: {', '.join(sorted(missing))}. "
            f"Declared: {', '.join(sorted(declared)) or 'none'}")
    return problems


def create_agent(name: str, *, instructions: str = "", purpose: str = "",
                 connection_id: str = "",
                 schema_scope: str = "", doc_ids: Optional[list[str]] = None,
                 pack_ids: Optional[list[str]] = None,
                 tool_grants: Optional[list[str]] = None, owner: str = "",
                 workspace_id: Optional[str] = None) -> UserAgent:
    if workspace_id is None:
        # Born into the workspace the caller is looking at. Ambient rather than a
        # required argument: every existing caller keeps working, and an agent created
        # outside any workspace (a pack install, a script) is honestly unowned.
        from pramanyx.workspace.context import current_workspace_id
        workspace_id = current_workspace_id() or ""
    agent = UserAgent(
        id=f"ua_{uuid.uuid4().hex[:12]}", name=name.strip(),
        instructions=instructions, purpose=purpose, connection_id=connection_id,
        schema_scope=schema_scope, doc_ids=list(doc_ids or []),
        pack_ids=list(pack_ids or []), tool_grants=list(tool_grants or []),
        owner=owner, workspace_id=workspace_id,
        enabled=True, created_at=_now(), updated_at=_now(),
    )
    with _connect() as conn:
        conn.execute(
            "INSERT INTO user_agents (id, name, instructions, purpose, connection_id,"
            " schema_scope, doc_ids, pack_ids, tool_grants, owner, workspace_id, enabled,"
            " created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (agent.id, agent.name, agent.instructions, agent.purpose,
             agent.connection_id, agent.schema_scope, json.dumps(agent.doc_ids),
             json.dumps(agent.pack_ids), json.dumps(agent.tool_grants),
             agent.owner, agent.workspace_id, int(agent.enabled),
             agent.created_at, agent.updated_at),
        )
    from pramanyx.custom_agents.revisions import record_revision
    record_revision(agent, author=owner)   # revision 1 — the configuration it was born with
    return agent


def get_agent(agent_id: str) -> Optional[UserAgent]:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM user_agents WHERE id = ?", (agent_id,)).fetchone()
    return _row_to_agent(row) if row else None


def list_agents() -> list[UserAgent]:
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM user_agents ORDER BY created_at DESC").fetchall()
    return [_row_to_agent(r) for r in rows]


_PATCHABLE = ("name", "instructions", "purpose", "connection_id", "schema_scope",
              "doc_ids", "pack_ids", "tool_grants", "enabled")

#: Arc TC-1 — one writer at a time from the read of an agent to its revision, so a save made against the revision
#: its caller read cannot pass the check and then land over a save that moved the agent in between.
_WRITE_LOCK = threading.RLock()


class RevisionConflict(Exception):
    """Arc TC-1 — a save made against a revision of the agent's configuration that is no longer the current one:
    someone changed the agent since its caller read it. Nothing was written."""

    def __init__(self, expected: str, current: str):
        super().__init__(f"this agent was changed since it was read — read at revision {expected}, it is at "
                         f"revision {current} now; read it again")
        self.expected = expected
        self.current = current


@assurance_write
def update_agent(agent_id: str, *, expected_rev: Optional[str] = None, **fields) -> Optional[UserAgent]:
    """Patch the provided fields (subset of ``_PATCHABLE``); returns the updated
    agent, or None when it doesn't exist.

    Wave H6: when the edit changes the agent's GOVERNING configuration, the new
    configuration is appended to its revision history. ``last_eval`` is deliberately left
    alone — the chip is labelled stale by :attr:`UserAgent.eval_basis`, never deleted,
    because a past measurement of a past configuration is real evidence and erasing it
    would lose what the agent used to be able to do.

    Arc TC-1 — with ``expected_rev`` (the ``config_rev`` its caller read), a save made against another revision
    raises :class:`RevisionConflict` and writes nothing, not even a baseline. None is today's save, unconditional.
    """
    updates = {k: v for k, v in fields.items() if k in _PATCHABLE and v is not None}
    with _WRITE_LOCK:
        if expected_rev is not None:
            current = get_agent(agent_id)
            if current is not None and current.config_rev != expected_rev:
                raise RevisionConflict(expected_rev, current.config_rev)
        if not updates:
            return get_agent(agent_id)
        # Before the write, not after: an agent that predates revision tracking has no
        # history, and recording its CURRENT configuration first is what gives the edge about
        # to be made something to be measured against. Without this the first edit produces a
        # single entry with no predecessor — a history that cannot be read as a change.
        before = get_agent(agent_id)
        if before is not None:
            from pramanyx.semantic.assurance import check_agent
            candidate = before.model_copy(update=updates)
            releasing = candidate.enabled and (
                not before.enabled or before.config_rev != candidate.config_rev
                or before.name != candidate.name or before.purpose != candidate.purpose
            )
            enforce = releasing and _suite_required(agent_id)
            if enforce:
                _require_fresh_suite(candidate)
            check_agent(before, candidate)
            # Protected-answer checks can take time. Re-read mutable model and
            # access settings immediately before the write, under assurance.
            if enforce:
                _require_fresh_suite(candidate)
            from pramanyx.custom_agents.revisions import ensure_baseline
            ensure_baseline(before)
        sets, params = [], []
        for k, v in updates.items():
            sets.append(f"{k} = ?")
            if k in ("doc_ids", "pack_ids", "tool_grants"):
                params.append(json.dumps(list(v)))
            elif k == "enabled":
                params.append(int(bool(v)))
            else:
                params.append(v)
        sets.append("updated_at = ?")
        params.extend([_now(), agent_id])
        with _connect() as conn:
            cur = conn.execute(f"UPDATE user_agents SET {', '.join(sets)} WHERE id = ?", params)
            if cur.rowcount == 0:
                return None
        agent = get_agent(agent_id)
        if agent is not None:
            from pramanyx.custom_agents.revisions import record_revision
            record_revision(agent)   # a no-op when only the name or the enabled switch moved
    if agent is not None:
        # AO-7d — a governing change re-measures the agent, behind the loop's flag, in the
        # background: the chip then says what THIS configuration passes, not the last one.
        if before is not None and before.config_rev != agent.config_rev:
            try:
                from pramanyx.custom_agents.learning import on_configuration_change
                on_configuration_change(agent_id)
            except Exception as exc:                    # noqa: BLE001 — the save stands
                import logging
                logging.getLogger(__name__).warning(
                    "agent %s: re-evaluation after change not started: %s", agent_id, exc)
    return agent


def delete_agent(agent_id: str) -> bool:
    with _connect() as conn:
        cur = conn.execute("DELETE FROM user_agents WHERE id = ?", (agent_id,))
        conn.execute("DELETE FROM user_agent_goldens WHERE agent_id = ?", (agent_id,))
        return cur.rowcount > 0


# ── Golden questions (the agent's own regression suite) ──────────────────────

@assurance_write
def add_golden(agent_id: str, question: str, reference_sql: str, *,
               status: str = "certified", source: str = "person",
               from_investigation: str = "", headline: str = "") -> dict:
    """A golden. Certified by default — a person wrote the SQL — which is what every
    caller before AO-6 meant. A `candidate` carries no SQL a suite may trust yet."""
    if status not in GOLDEN_STATUSES or source not in GOLDEN_SOURCES:
        raise ValueError(f"golden status/source must be one of {GOLDEN_STATUSES}/{GOLDEN_SOURCES}")
    now = _now()
    row = {"id": f"ag_{uuid.uuid4().hex[:12]}", "agent_id": agent_id,
           "question": question.strip(), "reference_sql": reference_sql.strip(),
           "created_at": now, "status": status, "source": source,
           "from_investigation": from_investigation or "", "headline": (headline or "")[:300],
           "certified_at": now if status == "certified" else ""}
    with _connect() as conn:
        conn.execute(
            "INSERT INTO user_agent_goldens (id, agent_id, question, reference_sql,"
            " created_at, status, source, from_investigation, headline, certified_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (row["id"], row["agent_id"], row["question"], row["reference_sql"],
             row["created_at"], row["status"], row["source"], row["from_investigation"],
             row["headline"], row["certified_at"]),
        )
    return row


def add_candidate(agent_id: str, question: str, *, source: str, reference_sql: str = "",
                  from_investigation: str = "", headline: str = "") -> Optional[dict]:
    """A golden CANDIDATE — a question with no certified SQL yet (AO-6 synthetic, AO-7c
    from use). Idempotent: the same turn, or the same question text for this agent,
    makes no second row. Returns None when nothing was added."""
    q = (question or "").strip()
    if not q:
        return None
    with _connect() as conn:
        dup = conn.execute(
            "SELECT 1 FROM user_agent_goldens WHERE agent_id = ? AND "
            "(lower(question) = lower(?) OR (from_investigation != '' AND from_investigation = ?))",
            (agent_id, q, from_investigation or "")).fetchone()
    if dup:
        return None
    return add_golden(agent_id, q, reference_sql, status="candidate", source=source,
                      from_investigation=from_investigation, headline=headline)


def list_goldens(agent_id: str, status: Optional[str] = None) -> list[dict]:
    """The agent's goldens, oldest first. ``status`` narrows to certified or candidate —
    the evaluation reads certified only; the Quality tab reads both."""
    with _connect() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM user_agent_goldens WHERE agent_id = ? AND status = ? "
                "ORDER BY created_at", (agent_id, status)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM user_agent_goldens WHERE agent_id = ? ORDER BY created_at",
                (agent_id,)).fetchall()
    return [dict(r) for r in rows]


@assurance_write
def certify_golden(golden_id: str, agent_id: str, reference_sql: str) -> Optional[dict]:
    """A person certifies a candidate with the SQL they say is right (AO-6/AO-7c). The
    only way a candidate becomes something the suite counts; never a judge's doing."""
    sql = (reference_sql or "").strip()
    if not sql:
        return None
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE user_agent_goldens SET status = 'certified', reference_sql = ?, "
            "certified_at = ? WHERE id = ? AND agent_id = ?",
            (sql, _now(), golden_id, agent_id))
        if cur.rowcount == 0:
            return None
        row = conn.execute("SELECT * FROM user_agent_goldens WHERE id = ?",
                           (golden_id,)).fetchone()
    return dict(row) if row else None


@assurance_write
def delete_golden(golden_id: str, agent_id: Optional[str] = None) -> bool:
    """Delete one golden. Pass ``agent_id`` to scope the delete to its owner.

    The route has always taken both ids in its path and passed only the golden's, so the
    agent id was decorative and any agent's URL could delete any golden. Scoping is
    optional here rather than required so the existing single-argument callers keep their
    meaning, but every route-level caller supplies it.
    """
    q = "DELETE FROM user_agent_goldens WHERE id = ?"
    args: list = [golden_id]
    if agent_id is not None:
        q += " AND agent_id = ?"
        args.append(agent_id)
    with _connect() as conn:
        return conn.execute(q, args).rowcount > 0


def suite_version(rows):
    from pramanyx.db.metric_snapshot import source_fingerprint
    return source_fingerprint(sorted((r["id"], r["question"], r["reference_sql"]) for r in rows))


def _suite_required(agent_id: str) -> bool:
    with _connect() as conn:
        row = conn.execute("SELECT require_suite FROM user_agents WHERE id = ?", (agent_id,)).fetchone()
    if row is None:
        raise ValueError("No such agent.")
    return bool(row[0])


def _require_fresh_suite(candidate: UserAgent) -> None:
    from pramanyx.ontology.release import ReleaseRefused
    rule = release_status(candidate)
    if not rule["ready"]:
        raise ReleaseRefused("Agent release blocked. " + rule["reason"] +
                             " Pause to edit, then evaluate before resuming.")


def release_status(agent: UserAgent) -> dict:
    """Check the candidate, complete certified suite and current serving context."""
    from pramanyx.custom_agents.quality import MAX_GOLDENS_PER_EVAL
    from pramanyx.custom_agents.release_evidence import freshness

    required = _suite_required(agent.id)
    suite = list_goldens(agent.id, status="certified")
    report = agent.last_eval or {}
    results = report.get("per_question") or []
    checks = freshness(agent, report)
    reason = ""
    if not suite:
        reason = "Add a certified question in Quality."
    elif len(suite) > MAX_GOLDENS_PER_EVAL:
        reason = "The certified suite exceeds the evaluation limit. A partial run cannot qualify."
    elif report.get("config_rev") != agent.config_rev or report.get("suite_version") != suite_version(suite):
        reason = "Run an evaluation for this revision and its current questions."
    elif "unavailable" in checks.values():
        reason = "Cannot verify the current release conditions. Check access and settings, then retry."
    elif "missing" in checks.values():
        reason = "This evaluation lacks release evidence. Run evaluation again."
    elif "unstable" in checks.values():
        reason = "Release conditions changed during evaluation. Run evaluation again."
    elif "fallback" in checks.values():
        reason = "A fallback model answered. Run evaluation again with the configured provider."
    elif "changed" in checks.values():
        labels = {"access": "access or guardrails", "model": "provider or model",
                  "definitions": "governed definitions", "brief": "agent brief"}
        changed = ", ".join(labels[key] for key, state in checks.items() if state == "changed")
        reason = f"Evidence is stale after changes to {changed}. Run evaluation again."
    elif (report.get("total") != len(suite) or report.get("passed") != len(suite)
          or not isinstance(results, list) or len(results) != len(suite)
          or not all(isinstance(r, dict) and r.get("passed") is True and r.get("complete_match") is True
                     and not r.get("error") for r in results)
          or {r.get("golden_id") for r in results} != {g["id"] for g in suite}):
        reason = "Every certified question needs an exact typed match of 1–50 complete rows."
    return {"required": required, "ready": not reason, "reason": reason,
            "count": len(suite), "revision": agent.config_rev, "freshness": checks,
            "evaluated_at": report.get("at")}


@assurance_write
def set_release_rule(agent_id, required, expected_rev):
    agent = get_agent(agent_id)
    if not agent or agent.config_rev != expected_rev:
        from pramanyx.ontology.release import ReleaseRefused
        raise ReleaseRefused("Agent changed. Reopen Quality first.")
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.semantic.answer_comparison import receipt_owner
    if _suite_required(agent_id) == required:
        return release_status(agent)
    Ledger.default().emit("agent.release_rule", {
        "connection": agent.connection_id, "agent": agent_id, "by": receipt_owner(),
        "required": required, "revision": expected_rev,
    }, conn_id=agent.connection_id)
    with _connect() as conn:
        conn.execute("UPDATE user_agents SET require_suite = ? WHERE id = ?", (int(required), agent_id))
    return release_status(agent)


@assurance_write
def record_eval(agent_id: str, result: dict) -> None:
    """Stamp the latest golden-suite result onto the agent (the pass chip).

    The result carries the ``config_rev`` it was measured against (Wave H6). Without it a
    chip is a number with no subject: the suite graded the instructions, document scope and
    pack bindings that were live when it ran, and any of those can change a minute later.
    Stamping the revision is what lets :attr:`UserAgent.eval_basis` tell a current pass from
    one earned by an agent that no longer exists.
    """
    agent = get_agent(agent_id)
    if agent is None:
        return
    # A concurrent edit cannot inherit the pass earned by an earlier revision.
    stamped = {**result, "config_rev": result.get("config_rev", agent.config_rev)}
    # AO-7d — the stamp before this one is kept, so the page can say
    # "pass 7/8 → 8/8" and a nightly run can name what newly fails.
    with _connect() as conn:
        prev = conn.execute("SELECT last_eval FROM user_agents WHERE id = ?",
                            (agent_id,)).fetchone()
        prev_json = (prev[0] if prev else "") or ""
        conn.execute("UPDATE user_agents SET last_eval = ?, prev_eval = ?, updated_at = ? "
                     "WHERE id = ?", (json.dumps(stamped), prev_json, _now(), agent_id))


def previous_eval(agent_id: str) -> Optional[dict]:
    """The stamp before the latest, or None."""
    with _connect() as conn:
        row = conn.execute("SELECT prev_eval FROM user_agents WHERE id = ?",
                           (agent_id,)).fetchone()
    if not row or not row[0]:
        return None
    try:
        return json.loads(row[0])
    except (TypeError, ValueError):
        return None
