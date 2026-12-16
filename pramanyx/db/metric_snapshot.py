"""Private, bounded DuckDB source versions for governed counterfactual reads.

Only the local operator may pin. The answer and archive read one MATERIALIZED
relation in one statement. Nothing from that relation travels in QueryResult.
"""
from __future__ import annotations

import hashlib
import json
import re
from contextlib import contextmanager
from contextvars import ContextVar

from pramanyx.kernel.errors import tolerate

_ACTIVE = ContextVar("metric_snapshot", default=None)
ROW_LIMIT = 10_000
BYTE_LIMIT = 2_000_000
VERSION_LIMIT = 64
_NAME = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
_NUMBER = re.compile(r"(?:U?(?:TINY|SMALL|BIG|HUGE)?INT(?:EGER)?|DECIMAL\(\d+,\d+\)|BOOLEAN|DOUBLE|FLOAT|DATE|TIMESTAMP)")


def source_fingerprint(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def local_only():
    from pramanyx.db.connection import result_cache_tenancy
    from pramanyx.db.history import person_now
    from pramanyx.security.authz import local_operator, require_identity_enabled
    return (not require_identity_enabled() and person_now() in ("", local_operator().lower())
            and (result_cache_tenancy() or "os:").startswith("os:"))


def permitted(connection, projection):
    from pramanyx.kernel.registries import object_policies
    return not object_policies.applies() or object_policies.apply(connection, projection, "duckdb") == projection


@contextmanager
def pin(plan):
    """Arm just the exact governed statement, never its guard probes or a retry."""
    sink = {"reason": "This read did not execute on the local DuckDB snapshot path."} if plan else {}
    token = _ACTIVE.set((plan, sink) if plan else None)
    try:
        yield sink
    finally:
        _ACTIVE.reset(token)


def parts(sql, *, period=False):
    """Accept a single deterministic aggregate over one relation. Never replay arbitrary SQL."""
    import sqlglot
    from sqlglot import exp

    statements = sqlglot.parse(sql, read="duckdb")
    q = statements[0]
    if len(statements) != 1 or not isinstance(q, exp.Select) or len(q.expressions) != 1:
        raise ValueError("Expected a scalar")
    # compile_plan wraps a scalar in one direct column rename. The original
    # query still executes intact during capture. For replay unwrap ONLY
    # that shape, with no outer filter, distinct, offset, join or expression.
    outer = q.args.get("from_") or q.args.get("from")
    relation = outer.this if outer else None
    if (isinstance(relation, exp.Subquery) and relation.alias == "governed"
            and not (period and q.expressions[0].unalias() == exp.column("_v"))):
        projected = q.expressions[0].unalias()
        inner = relation.this
        if (not isinstance(projected, exp.Column) or len(projected.parts) != 1
                or not isinstance(inner, exp.Select) or len(inner.expressions) != 1
                or not inner.expressions[0].alias or projected.name != inner.expressions[0].alias
                or any(v and k not in ("expressions", "from_", "from") for k, v in q.args.items())
                or any(v and k not in ("this", "alias") for k, v in relation.args.items())
                or relation.args["alias"].columns):
            raise ValueError("Unsupported governed projection")
        q = inner
        # An ungrouped aggregate yields one row. A positive constant limit
        # without an offset preserves it. Reject every other limit form.
        limit = q.args.get("limit")
        if limit is not None:
            if not re.fullmatch(r"LIMIT [1-9][0-9]*", limit.sql("duckdb")):
                raise ValueError("Unsupported governed limit")
            q.set("limit", None)
    # statement_plan selects just _v from the platform's one-window report.
    # Ignore its unused freshness projections, retaining the scoped predicate.
    if period and q.expressions[0].unalias() == exp.column("_v"):
        report = relation
        if (not isinstance(report, exp.Subquery) or not isinstance(report.this, exp.Select)
                or any(v and k not in ("expressions", "from_", "from") for k, v in q.args.items())
                or any(v and k not in ("expressions",) for k, v in report.this.args.items())
                or any(v and k not in ("this", "alias") for k, v in report.args.items())
                or (report.args.get("alias") and report.args["alias"].columns)):
            raise ValueError("Unsupported period")
        metric = next((x.unalias() for x in report.this.expressions if x.alias == "_v"), None)
        if not isinstance(metric, exp.Subquery) or not isinstance(metric.this, exp.Select):
            raise ValueError("Unsupported period metric")
        q = metric.this
        relation = q.find(exp.From).this
        if isinstance(relation, exp.Subquery):
            scoped = relation.this
            if (not isinstance(scoped, exp.Select) or scoped.expressions != [exp.Star()]
                    or any(v and k not in ("expressions", "from_", "from", "where") for k, v in scoped.args.items())
                    or not scoped.args.get("where")):
                raise ValueError("Unsupported period relation")
            relation.replace(scoped.find(exp.From).this.copy())
            q = q.where(scoped.args["where"].this)
    if any(v and k not in ("expressions", "from_", "from", "where") for k, v in q.args.items()):
        raise ValueError("Unsupported clause")
    table = q.find(exp.Table)
    if (not table or not isinstance(table.this, exp.Identifier) or table.catalog
            or any(v and k not in ("this", "db", "alias") for k, v in table.args.items())
            or not all(_NAME.fullmatch(c.name) for c in table.parts)
            or len(list(q.find_all(exp.Select))) != 1 or len(list(q.find_all(exp.Table))) != 1
            or q.find(exp.Subquery) or q.find(exp.TableAlias) and q.find(exp.TableAlias).columns):
        raise ValueError("Expected one named table")
    measure = q.expressions[0].unalias()
    where = q.args.get("where")
    if not isinstance(measure, (exp.Sum, exp.Count, exp.Min, exp.Max, exp.Avg)):
        raise ValueError("Unsupported aggregate")
    allowed = (exp.Column, exp.Identifier, exp.Literal, exp.Boolean, exp.Null, exp.Paren,
               exp.Add, exp.Sub, exp.Mul, exp.Neg, exp.Star, exp.Distinct, exp.And, exp.Or,
               exp.Not, exp.EQ, exp.NEQ, exp.GT, exp.LT, exp.GTE, exp.LTE, exp.Is, exp.In,
               exp.Between, exp.Where, exp.Cast, exp.DataType)
    for node in q.walk():
        node.comments = None
    for root in (measure, where):
        if root is None:
            continue
        for node in root.walk():
            if node is not measure and not isinstance(node, allowed):
                raise ValueError("Unsupported expression")
            if isinstance(node, exp.DataType) and node.sql("duckdb") not in ("DATE", "TIMESTAMP"):
                raise ValueError("Unsupported type")
            if isinstance(node, exp.Column):
                if not _NAME.fullmatch(node.name):
                    raise ValueError("Unsupported column")
                node.set("table", None)
                node.set("db", None)
                node.set("catalog", None)
                node.this.set("quoted", True)
    # Only substitute the table reference. The binding's expression, filter,
    # casts, aliases and any outer period projection must run as authored.
    start, end = table.parts[0].meta["start"], table.this.meta["end"] + 1
    replacement = "_frozen" if table.alias else f'_frozen AS "{table.name}"'
    original = sql[:start] + replacement + sql[end:]
    return (table.sql("duckdb"), measure.sql("duckdb"), where.sql("duckdb") if where else "",
            {c.name.lower() for c in q.find_all(exp.Column)}, original)


def execute_pinned(db, statement, query_id):
    """Called after normal SQL and policy checks. Fall back to the original read on any refusal."""
    active = _ACTIVE.get()
    if not active:
        return None
    plan, sink = active
    from pramanyx.sql.user_errors import without_stamp
    if without_stamp(statement).strip().rstrip(";") != getattr(plan, "sql", None):
        return None
    sink.clear()
    try:
        from pramanyx.db.connection import duckdb_is_local, security_pre
        if not duckdb_is_local(db._path) or not local_only():
            sink["reason"] = "Source capture requires a local DuckDB connection and local operator."
            return None
        try:
            source, _, _, required, original = parts(plan.sql, period=bool(plan.explain()["cut"].get("start")))
        except ValueError:
            sink["reason"] = "Only single-source scalar aggregates with simple predicates can be replayed."
            return None
        conn = db._conn
        metadata = conn.execute(f"SELECT * FROM {source} LIMIT 0").description
        # Numeric siblings make later measure revisions replayable. Only keep
        # text used by this calculation. Never truncate rows or individual cells.
        fields = {name: str(t) for name, t, *_ in metadata if _NAME.fullmatch(name)
                  and (_NUMBER.fullmatch(str(t)) or (name.lower() in required and str(t) == "VARCHAR"))}
        if not fields or len(fields) > 32 or required - {n.lower() for n in fields}:
            sink["reason"] = "Source columns are outside the supported snapshot types or width."
            return None
        projection = ", ".join(f'"{n}"' for n in fields)
        select = f"SELECT {projection} FROM {source}"
        connection = plan.explain()["connection_id"]
        if not permitted(connection, select) or security_pre(connection, query_id, select):
            sink["reason"] = "Source capture was refused by the SQL guard."
            return None
        # Probe only a bounded prefix before asking DuckDB to materialize.
        lengths = [f'coalesce(octet_length(encode("{k}")),0)' for k, t in fields.items() if t == "VARCHAR"]
        size = "SUM(" + "+".join(lengths) + ")" if lengths else "0"
        n, size_bytes = conn.execute(
            f"SELECT COUNT(*), {size} FROM ({select} LIMIT {ROW_LIMIT + 1})").fetchone()
        if n > ROW_LIMIT or (size_bytes or 0) > BYTE_LIMIT:
            sink["reason"] = "Source exceeds the 10,000-row or 2 MB snapshot limit."
            return None
        # Keep the original column name and type. The outer SELECT adds one
        # private field, removed before the normal typed-result and audit paths.
        name = conn.execute(f"SELECT * FROM ({statement}\n) LIMIT 0").description[0][0]
        sql = (f"WITH _frozen AS MATERIALIZED ({select}) "
               f"SELECT ({original}\n), "
               f"(SELECT list(r) FROM (SELECT * FROM _frozen LIMIT {ROW_LIMIT + 1}) r)")
        cursor = conn.execute(sql)
        value, records = cursor.fetchone()
        desc = [(name, *cursor.description[0][1:])]
        records = records or []
        if len(records) > ROW_LIMIT:
            sink["reason"] = "Source exceeds the 10,000-row snapshot limit."
        else:
            rows = sorted(json.dumps([None if row[k] is None else str(row[k]) for k in fields],
                                     separators=(",", ":")) for row in records)
            if sum(map(len, rows)) > BYTE_LIMIT:
                sink["reason"] = "Source exceeds the 2 MB snapshot limit."
            else:
                sink["source"] = {"fields": list(fields.items()), "rows": rows,
                                  "connection": connection, "projection": select}
                sink["plan"] = plan.explain()["id"]
        return [(value,)], desc
    except Exception as exc:
        sink.clear()
        sink["reason"] = "The source could not be pinned."
        tolerate(exc, "source version unavailable", counter="metric_snapshot.pin")
        return None


def save(owner, plan, snapshot):
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.secretvault import encrypt_secret
    if not snapshot or not plan or snapshot.get("plan") != plan.get("id") or not snapshot.get("source"):
        return None
    source = snapshot["source"]
    version = source_fingerprint(source) + "." + hashlib.sha256(source["connection"].encode()).hexdigest()
    sealed = encrypt_secret(json.dumps({"owner": owner, "version": version, "source": source}))
    Ledger.default().kv_put("metric_versions_" + owner, version, sealed, max_entries=VERSION_LIMIT)
    return version


def load(owner, version):
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.secretvault import decrypt_secret, is_encrypted
    if not version or not local_only():
        return None
    sealed = Ledger.default().kv_get("metric_versions_" + owner, version)
    if not sealed or not is_encrypted(sealed):
        return None
    record = json.loads(decrypt_secret(sealed) or "{}")
    if (record.get("owner") == owner and record.get("version") == version
            and source_fingerprint(record["source"]) == version.partition(".")[0]):
        source = record["source"]
        if permitted(source["connection"], source["projection"]):
            return source
    return None
