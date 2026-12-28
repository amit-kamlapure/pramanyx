"""Versioned daily revenue products in the pipeline store.

Capture fixes the inputs. The quality gate separately checks the live source.
A release atomically appends a receipt and physical daily rows. Held attempts
have no published revision or rows.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from collections import Counter, defaultdict
from contextlib import contextmanager
from copy import deepcopy
from datetime import date
from decimal import Decimal, localcontext
from threading import Lock
from typing import Annotated, Callable, Literal
from uuid import uuid4
from weakref import WeakKeyDictionary

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from pramanyx.db import pool
from pramanyx.db.admission import governed_read
from pramanyx.db.connection import connection_pool_key, duckdb_is_local, result_cache_tenancy, result_replay_allowed
from pramanyx.metastore.sync import require_visible
from pramanyx.ontology.dataset_layers import layer_of
from pramanyx.org.context import current_actor, current_org_id, current_user_id
from pramanyx.pipeline import incremental, runner
from pramanyx.rbac.permissions import Permission
from pramanyx.rbac.resolver import has_permission
from pramanyx.secretvault import decrypt_secret, encrypt_secret, is_encrypted
from pramanyx.security.authz import Principal, require_identity_enabled
from pramanyx.util.time import now_iso_z

MAX_ROWS = 50_000
_TRANSFORM = "daily-revenue-v1"
_NAME = r"[A-Za-z_][A-Za-z_0-9]{0,127}"
Column = Annotated[str, StringConstraints(pattern=f"^{_NAME}$")]
Table = Annotated[str, StringConstraints(pattern=rf"^{_NAME}\.{_NAME}$")]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Gate = Callable[[dict], list[dict]]


class Definition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    fact_table: Table
    fact_key: Column
    day_column: Column
    amount_column: Column
    foreign_key: Column
    dimension_table: Table
    dimension_key: Column
    metric: Label

    @property
    def fields(self):
        return self.fact_key, self.day_column, self.amount_column, self.foreign_key

    @model_validator(mode="after")
    def distinct(self):
        if self.fact_table.lower() == self.dimension_table.lower() or len(set(map(str.lower, self.fields))) != 4:
            raise ValueError("Choose separate source tables and four distinct fact columns.")
        return self


class Check(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: Label
    status: Literal["pass", "fail", "stale", "unavailable"]
    violations: int | None = Field(default=None, ge=0)
    checked_at: Label | None = None
    check_id: Label | None = None

    @model_validator(mode="after")
    def consistent(self):
        if self.status == "pass" and self.violations:
            raise ValueError("A passing check cannot have violations.")
        return self


def scope_for(request: Request, conn_id: str) -> str:
    scope = incremental.require_pipeline_owner(request, conn_id)
    require_visible(conn_id)
    return scope


def _scope(conn_id):
    principal = Principal(current_user_id(), current_org_id()) if require_identity_enabled() else None
    require_visible(conn_id)
    return incremental.pipeline_scope(conn_id, principal)


def _check_scope(conn_id, scope):
    if scope != _scope(conn_id):
        raise HTTPException(403, "Product scope changed. Refresh and retry.")
    engine, dsn = incremental.get_dsn(conn_id)
    if engine != "duckdb" or not duckdb_is_local(dsn) or ":" in str(dsn):
        raise HTTPException(422, "Choose a local DuckDB file.")


def _key(conn_id, scope, product_id):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", product_id):
        raise HTTPException(422, "Choose a short product identifier using letters, digits, - or _.")
    _check_scope(conn_id, scope)
    return scope, product_id


def _quoted(name):
    return ".".join(f'"{part}"' for part in name.split("."))


def _authorize(conn_id, definition):
    for table, columns in ((definition.fact_table, definition.fields),
                           (definition.dimension_table, [definition.dimension_key])):
        sql = f"SELECT {', '.join(map(_quoted, columns))} FROM {_quoted(table)}"
        try:
            allowed = (incremental.source_visible(conn_id, {"table": table})
                       and layer_of(conn_id, *table.split(".")) != "system"
                       and result_replay_allowed(conn_id, sql, result_cache_tenancy()))
        except Exception:
            allowed = False
        if not allowed:
            raise HTTPException(403, "The source projection is unavailable under current policy.")


def _recheck(conn_id, scope, definitions, *, write=False):
    """A materialized result may outlive its original workspace or projection grant."""
    for definition in definitions:
        _authorize(conn_id, definition)
    _check_scope(conn_id, scope)
    if require_identity_enabled():
        principal = Principal(current_user_id(), current_org_id())
        required = [Permission.RESOURCE_READ, Permission.ANALYSIS_RUN]
        if write:
            required.append(Permission.RESOURCE_WRITE)
        if not all(has_permission(principal, p) for p in required):
            raise HTTPException(403, "Product access changed. Refresh and retry.")


@contextmanager
def _store():
    with runner.store() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS product_raw (
            scope TEXT NOT NULL, product TEXT NOT NULL, raw_id TEXT NOT NULL,
            metadata TEXT NOT NULL, sealed TEXT NOT NULL, PRIMARY KEY(scope,product,raw_id))""")
        db.execute("""CREATE TABLE IF NOT EXISTS product_releases (
            scope TEXT NOT NULL, product TEXT NOT NULL, release_id TEXT NOT NULL,
            attempt INTEGER NOT NULL, published_revision INTEGER, receipt TEXT NOT NULL,
            PRIMARY KEY(scope,product,release_id), UNIQUE(scope,product,attempt),
            UNIQUE(scope,product,published_revision))""")
        db.execute("""CREATE TABLE IF NOT EXISTS product_days (
            scope TEXT NOT NULL, product TEXT NOT NULL, release_id TEXT NOT NULL,
            day TEXT NOT NULL, version TEXT NOT NULL, raw_id TEXT NOT NULL, captured_at TEXT NOT NULL,
            row_count INTEGER NOT NULL, revenue TEXT NOT NULL,
            PRIMARY KEY(scope,product,release_id,day))""")
        db.execute("CREATE INDEX IF NOT EXISTS product_origins ON product_days(scope,product,day,version)")
        db.commit()
        yield db


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@governed_read
def _read(conn_id, db, spec):
    tables = {s["table"]: s["types"] for s in incremental.source_catalog(db, conn_id, all_tables=True)}
    try:
        fact = tables[spec.fact_table]
        types = [fact[c] for c in spec.fields] + [tables[spec.dimension_table][spec.dimension_key]]
    except KeyError:
        raise HTTPException(422, "Choose visible base tables and exact column names.") from None
    key, day, amount, foreign, dimension = types
    integer = re.compile(r"U?(?:INTEGER|(?:TINY|SMALL|BIG|HUGE)INT)")
    if (day != "DATE" or foreign != dimension
            or any(t != "VARCHAR" and not integer.fullmatch(t) for t in (key, foreign))
            or not (integer.fullmatch(amount) or amount.startswith("DECIMAL("))):
        raise HTTPException(422, "Use DATE, exact decimal or integer revenue, integer or text keys and matching join types.")
    # One statement fixes the snapshot across both tables. Preserve duplicate
    # and null keys, and avoid converting fixed-point amounts through floats.
    # The governed reader renders SQL NULL and literal 'NULL' identically.
    def encode(column):
        return f"{_quoted(column)}, CASE WHEN {_quoted(column)} IS NULL THEN 1 ELSE 0 END"

    fields = ", ".join(map(encode, spec.fields))
    # Put both join columns in the same slot. DuckDB can apply a collation
    # from either side of the join (e.g. NOCASE). Count excess dimension
    # rows under that equality before converting keys to Python strings.
    sql = f"""SELECT projected.*,
                     CASE WHEN kind=1 AND join_key IS NOT NULL AND
                         ROW_NUMBER() OVER (PARTITION BY kind, join_key)>1 THEN 1 ELSE 0 END
              FROM (
                  SELECT 0, {fields} FROM {_quoted(spec.fact_table)}
                  UNION ALL
                  SELECT 1, NULL, 1, NULL, 1, NULL, 1, {encode(spec.dimension_key)}
                  FROM {_quoted(spec.dimension_table)} LIMIT {MAX_ROWS + 1}
              ) AS projected(kind, ident, no_id, dt, no_dt, amount, no_amount, join_key, no_key)"""
    try:
        rows = incremental.read_source(db, conn_id, sql, MAX_ROWS + 1)
    except incremental.Held as exc:
        raise HTTPException(422, str(exc)) from None
    if len(rows) > MAX_ROWS:
        raise HTTPException(422, f"Capture exceeds {MAX_ROWS} combined rows. No version saved.")
    facts, dimensions = [], []
    duplicates = 0
    for kind, *encoded, repeated in rows:
        if (kind not in ("0", "1") or repeated not in ("0", "1") or len(encoded) != 8
                or any(v not in ("0", "1") for v in encoded[1::2])):
            raise HTTPException(422, "The source projection was altered. No version saved.")
        values = [None if flag == "1" else v for v, flag in zip(encoded[::2], encoded[1::2])]
        if kind == "0":
            facts.append(values)
        else:
            dimensions.append(values[-1])
            duplicates += int(repeated)
    facts.sort(key=json.dumps)
    dimensions.sort(key=json.dumps)
    raw = dict(facts=facts, dimensions=dimensions, types=types)
    # Legacy projections have no separate count. Keep their shape when
    # literal equality already proves the same count.
    if duplicates > _duplicate_count(Counter(dimensions)):
        raw["dimension_duplicates"] = duplicates
    return raw


def _source_stamp(conn_id):
    """Local change detector only. The governed projection remains the content check."""
    _, path = incremental.get_dsn(conn_id)
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


# DuckDB shares a database instance by path even between distinct handles.
# Remember only file identities, without keeping any source connection alive.
_file_bindings = WeakKeyDictionary()
_bindings_lock = Lock()


def _bind_file(db, stamp):
    key = getattr(db, "_pool_key", None)
    if key is None:
        return
    with _bindings_lock:
        for handle, identity in _file_bindings.items():
            if (getattr(handle, "_pool_key", None) == key and getattr(handle, "_pool_state", None) == "out"
                    and identity != stamp[:2]):
                raise HTTPException(409, "The previous source file is still in use. Retry after readers finish.")
        _file_bindings[db] = stamp[:2]


def capture(conn_id, scope, product_id, definition: Definition):
    # Revalidate even a model_copy supplied by a Python caller before quoting identifiers.
    definition = Definition.model_validate(definition.model_dump())
    key = _key(conn_id, scope, product_id)
    _authorize(conn_id, definition)
    # A healthy idle DuckDB handle can still refer to a replaced file. Retire
    # only this connection's idle handles in the current org and schema.
    pool.clear_pool(connection_pool_key(conn_id, incremental.get_meta(conn_id).get("schema_name")))
    stamp = _source_stamp(conn_id)
    if stamp is None:
        raise HTTPException(503, "The source file is unavailable. No version saved.")
    with incremental.open_source(conn_id) as db:
        _bind_file(db, stamp)
        raw = _read(conn_id, db, definition)
    if stamp != _source_stamp(conn_id):
        raise HTTPException(409, "The source changed during capture. Retry.")
    raw["source_file"] = list(stamp[:2])
    raw.pop("compute")
    meta = dict(conn_id=conn_id, product_id=product_id, owner=current_actor(), raw_id=uuid4().hex,
                definition=definition.model_dump(), captured_at=now_iso_z(), fact_count=len(raw["facts"]),
                dimension_count=len(raw["dimensions"]), source_types=raw["types"], digest=_digest(raw))
    sealed = encrypt_secret(json.dumps(dict(scope=scope, metadata=meta, raw=raw)))
    _key(conn_id, scope, product_id)
    _authorize(conn_id, definition)
    with _store() as db:
        db.execute("INSERT INTO product_raw VALUES (?,?,?,?,?)", (*key, meta["raw_id"], json.dumps(meta), sealed))
        _recheck(conn_id, scope, [definition], write=True)
    return meta


def _visible(conn_id, metadata, authorized=None):
    if metadata["owner"] != current_actor() or metadata["conn_id"] != conn_id:
        raise HTTPException(403, "Product owner unavailable.")
    definition = Definition.model_validate(metadata["definition"])
    if authorized is None or definition not in authorized:
        _authorize(conn_id, definition)
        if authorized is not None:
            authorized.add(definition)
    return metadata


def products(conn_id, scope) -> list[str]:
    """Include unreleased captures. Withhold the ID if any saved source is now hidden."""
    _check_scope(conn_id, scope)
    with _store() as db:
        rows = db.execute("SELECT product,metadata FROM product_raw WHERE scope=?", (scope,)).fetchall()
    visible, hidden, authorized = set(), set(), set()
    for product, metadata in rows:
        if product in hidden:
            continue
        try:
            _visible(conn_id, json.loads(metadata), authorized)
        except HTTPException as exc:
            if exc.status_code not in (403, 404):
                raise
            hidden.add(product)
        else:
            visible.add(product)
    _recheck(conn_id, scope, authorized)
    return sorted(visible - hidden)


def snapshots(conn_id, scope, product_id):
    key = _key(conn_id, scope, product_id)
    with _store() as db:
        rows = db.execute("SELECT metadata FROM product_raw WHERE scope=? AND product=?", key).fetchall()
    authorized = set()
    captures = sorted((_visible(conn_id, json.loads(r[0]), authorized) for r in rows),
                      key=lambda m: m["captured_at"], reverse=True)
    _recheck(conn_id, scope, authorized)
    return captures


def _load(conn_id, key, raw_id):
    with _store() as db:
        row = db.execute("SELECT metadata,sealed FROM product_raw WHERE scope=? AND product=? AND raw_id=?",
                         (*key, raw_id)).fetchone()
    if not row:
        raise HTTPException(404, "Raw version unavailable.")
    meta = _visible(conn_id, json.loads(row[0]))
    plain = decrypt_secret(row[1]) if is_encrypted(row[1]) else None
    saved = json.loads(plain) if plain else {}
    if (saved.get("scope") != key[0] or saved.get("metadata") != meta or meta["raw_id"] != raw_id
            or meta["product_id"] != key[1] or _digest(saved["raw"]) != meta["digest"]):
        raise HTTPException(503, "Raw version could not be verified. Publication unchanged.")
    return meta, saved["raw"]


def _candidate_capture(candidate):
    conn_id = candidate["conn_id"]
    key = _key(conn_id, _scope(conn_id), candidate["product_id"])
    meta, raw = _load(conn_id, key, candidate["raw_id"])
    if any(candidate.get(k) != v for k, v in meta.items()):
        return None
    return meta, raw


def verify_candidate(candidate, db=None):
    """Bind a trusted quality check to the sealed projection, optionally comparing live rows."""
    capture = _candidate_capture(candidate)
    if capture is None:
        return False
    if db is None:
        return True
    meta, raw = capture
    conn_id = meta["conn_id"]
    stamp = _source_stamp(conn_id)
    if stamp is None or ("source_file" in raw and raw["source_file"] != list(stamp[:2])):
        return False
    _bind_file(db, stamp)
    spec = Definition.model_validate(meta["definition"])
    fresh = _read(conn_id, db, spec)
    fresh.pop("compute")
    if "source_file" in raw:
        fresh["source_file"] = list(stamp[:2])
    return stamp == _source_stamp(conn_id) and _digest(fresh) == meta["digest"]


def _receipt(conn_id, key, row, authorized=None):
    release, attempt, revision, payload = row
    invalid = HTTPException(503, "The stored release receipt could not be verified.")
    try:
        receipt = json.loads(payload)
        status = "held" if revision is None else "published"
        if (receipt["product_id"] != key[1] or receipt["release_id"] != release
                or receipt["attempt"] != attempt or receipt["status"] != status
                or (revision is not None and receipt["revision"] != revision)):
            raise invalid
        return _visible(conn_id, receipt, authorized)
    except (KeyError, ValueError, TypeError):
        raise invalid from None


def _published(conn_id, key, release_id=None):
    with _store() as db:
        row = db.execute("""SELECT release_id,attempt,published_revision,receipt
            FROM product_releases WHERE scope=? AND product=?
            AND published_revision IS NOT NULL AND (release_id=? OR ?=1)
            ORDER BY published_revision DESC LIMIT 1""", (*key, release_id or "", int(release_id is None))).fetchone()
        if row is None:
            if release_id is not None:
                raise HTTPException(404, "Published release unavailable.")
            return None
        receipt = _receipt(conn_id, key, row)
        rows = db.execute("""SELECT day,version,raw_id,captured_at,row_count,revenue FROM product_days
            WHERE scope=? AND product=? AND release_id=? ORDER BY day""", (*key, row[0])).fetchall()
    parts = [dict(day=d, version=v, raw_id=r, captured_at=t, row_count=n, revenue=a) for d, v, r, t, n, a in rows]
    if (not parts or _digest(parts) != receipt.get("manifest_digest")
            or receipt.get("through_day") != parts[-1]["day"]
            or receipt.get("oldest_capture") != min(p["captured_at"] for p in parts)):
        raise HTTPException(503, "The stored daily totals could not be verified.")
    return dict(receipt, partitions=parts)


def current(conn_id, scope, product_id, *, release_id=None):
    """Read a pinned publication or, only when omitted, the latest complete one."""
    head = _published(conn_id, _key(conn_id, scope, product_id), release_id)
    _recheck(conn_id, scope, [Definition.model_validate(head["definition"])] if head else [])
    return head


def history(conn_id, scope, product_id):
    key = _key(conn_id, scope, product_id)
    with _store() as db:
        rows = db.execute("""SELECT release_id,attempt,published_revision,receipt
                             FROM product_releases WHERE scope=? AND product=?
                             ORDER BY attempt DESC""", key).fetchall()
    authorized = set()
    receipts = [_receipt(conn_id, key, row, authorized) for row in rows]
    _recheck(conn_id, scope, authorized)
    return receipts


def _day(value):
    try:
        return date.fromisoformat(value).isoformat() == value
    except (TypeError, ValueError):
        return False


def _duplicate_count(members):
    return sum(n - 1 for k, n in members.items() if k and n > 1)


def _transform(meta, raw, days):
    """Validate the complete raw join before reducing the requested days."""
    facts, dimensions = raw["facts"], raw["dimensions"]
    members = Counter(dimensions)
    keys = Counter(f[0] for f in facts)
    invalid = Counter({
        "empty_facts": int(not facts),
        "null_dimension_key": sum(n for k, n in members.items() if not k or not k.strip()),
        "duplicate_dimension_key": max(_duplicate_count(members), raw.get("dimension_duplicates", 0)),
        "null_fact_key": sum(n for k, n in keys.items() if not k or not k.strip()),
        "duplicate_fact_key": _duplicate_count(keys),
        "null_foreign_key": 0, "missing_dimension": 0, "invalid_day": 0, "invalid_amount": 0,
    })
    totals, counts = defaultdict(Decimal), Counter()
    with localcontext() as context:
        context.prec = 50  # 39 integer digits (UHUGEINT) + up to 50,000 rows
        for _, day, amount, foreign in facts:
            missing = not foreign or not foreign.strip()
            invalid["null_foreign_key"] += int(missing)
            invalid["missing_dimension"] += int(not missing and foreign not in members)
            invalid["invalid_day"] += int(not _day(day))
            if amount is None or not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", amount):
                invalid["invalid_amount"] += 1
                continue
            if days is None or day in days:
                totals[day] += Decimal(amount)
                counts[day] += 1
    if days is not None:
        invalid["missing_day"] = len(days.difference(totals))
    checks = [dict(name=name, status="fail" if n else "pass", violations=n) for name, n in invalid.items()]
    parts = [] if any(invalid.values()) else [
        dict(day=day, revenue=format(total, "f"), row_count=counts[day], version=uuid4().hex,
             raw_id=meta["raw_id"], captured_at=meta["captured_at"]) for day, total in totals.items()]
    return checks, parts


def verify_rollback(candidate):
    """Resolve every retained version to its first publication and replay that sealed input."""
    conn_id = candidate["conn_id"]
    key = _key(conn_id, _scope(conn_id), candidate["product_id"])
    target = _published(conn_id, key, candidate["rollback_of"])
    invalid = HTTPException(503, "The historical release could not be verified.")
    if (candidate["action"] != "rollback" or not verify_candidate(candidate)
            or target["raw_id"] != candidate["raw_id"] or target["definition"] != candidate["definition"]
            or candidate["days"] != [p["day"] for p in target["partitions"]]):
        raise invalid
    return _verify_origins(conn_id, key, target)


def verify_retained(candidate):
    """Replay only days copied from the exact head used to prepare this repair."""
    conn_id = candidate["conn_id"]
    key = _key(conn_id, _scope(conn_id), candidate["product_id"])
    target = _published(conn_id, key, candidate["previous_release_id"])
    if (candidate["action"] != "repair" or target["release_id"] != candidate["previous_release_id"]
            or any(target[k] != candidate[k] for k in ("definition", "source_types"))):
        raise HTTPException(503, "The previous release could not be verified.")
    replaced = set(candidate["days"])
    target["partitions"] = [p for p in target["partitions"] if p["day"] not in replaced]
    return _verify_origins(conn_id, key, target)


def _verify_origins(conn_id, key, target):
    invalid = HTTPException(503, "The historical release could not be verified.")
    # A repair or rollback copies retained versions verbatim. Only the first
    # published occurrence owns the quality measurements for that day.
    with _store() as db:
        rows = db.execute("""SELECT d.day,d.release_id FROM product_days t
            JOIN product_days d ON d.scope=t.scope AND d.product=t.product
                AND d.day=t.day AND d.version=t.version
            JOIN product_releases r ON r.scope=d.scope AND r.product=d.product AND r.release_id=d.release_id
            WHERE t.scope=? AND t.product=? AND t.release_id=? AND r.published_revision<=?
            ORDER BY r.published_revision""", (*key, target["release_id"], target["revision"])).fetchall()
    first = {}
    for day, release in rows:
        first.setdefault(day, release)
    origins = {}
    grouped = defaultdict(list)
    for part in target["partitions"]:
        grouped[first[part["day"]]].append(part)
    for release, parts in grouped.items():
        origin = _published(conn_id, key, release)
        published = {p["day"]: p for p in origin.pop("partitions")}
        meta, raw = _load(conn_id, key, origin["raw_id"])
        if (any(origin.get(k) != v for k, v in meta.items())
                or origin["definition"] != target["definition"] or origin["source_types"] != target["source_types"]
                or origin["action"] not in ("rebuild", "repair") or origin["transformation"] != _TRANSFORM
                or any(c["status"] != "pass" for c in origin["checks"])):
            raise invalid
        days = {p["day"] for p in parts}
        if not days.issubset(origin["days"]):
            raise invalid
        _, rebuilt = _transform(meta, raw, days)
        expected = {p["day"]: p for p in rebuilt}
        for part in parts:
            day = part["day"]
            if (published.get(day) != part or day not in expected
                    or dict(expected[day], version=part["version"]) != part):
                raise invalid
            part["origin_release_id"] = release
        origins[release] = origin
    return dict(target, origins=origins)


def _quality(candidate, gate):
    try:
        results = gate(deepcopy(candidate)) if gate else []
        if isinstance(results, list) and results:
            checks = [Check.model_validate(r).model_dump(exclude_none=True) for r in results]
            names = [r["name"] for r in candidate["checks"] + checks]
            if len(names) == len(set(names)):
                return checks
    except Exception:
        # The provider may include protected source values in its exception.
        return [dict(name="quality_gate", status="unavailable")]
    return [dict(name="quality_gate", status="unavailable")]


def _publish(conn_id, key, previous, candidate, parts, gate):
    """Serialize only the publication boundary. A stale writer must replan."""
    revision = previous["revision"] if previous else 0
    candidate.update(release_id=uuid4().hex, previous_release_id=previous["release_id"] if previous else None,
                     metric=candidate["definition"]["metric"], grain="day", transformation=_TRANSFORM,
                     gate_required=gate is not None or bool(previous and previous["gate_required"]))
    parts.sort(key=lambda part: part["day"])
    live = gate is not None and candidate["action"] != "rollback"
    stamp = _source_stamp(conn_id) if live else None
    if candidate["gate_required"]:
        candidate["checks"].extend(_quality(candidate, gate))
    scope, product_id = key
    with runner.exclusive(scope, f"product:{product_id}") as locked:
        if not locked:
            raise HTTPException(409, "Another operator is publishing. Refresh and replan.")
        _key(conn_id, scope, product_id)
        _visible(conn_id, candidate)
        with _store() as db:
            latest, attempts = db.execute("""SELECT MAX(published_revision), MAX(attempt)
                FROM product_releases WHERE scope=? AND product=?""", key).fetchone()
            if (latest or 0) != revision:
                raise HTTPException(409, "The product changed. Refresh and replan.")
            # A first gated attempt may have been held, leaving no published
            # revision to carry the requirement forward. Check under the lock.
            if attempts and not candidate["gate_required"]:
                last = db.execute("""SELECT receipt FROM product_releases
                    WHERE scope=? AND product=? AND attempt=?""", (*key, attempts)).fetchone()
                if json.loads(last[0])["gate_required"]:
                    candidate["gate_required"] = True
                    candidate["checks"].append(dict(name="quality_gate", status="unavailable"))
            passed = bool(parts) and all(c["status"] == "pass" for c in candidate["checks"])
            # The source can change while the gate persists its evidence or
            # while another publisher owns the lock. Never promote that pass.
            if passed and live:
                current_stamp = _source_stamp(conn_id)
                if stamp is None or current_stamp != stamp:
                    state = "stale" if stamp and current_stamp else "unavailable"
                    candidate["checks"].append(dict(name="source_file", status=state))
                    passed = False
            receipt = dict(candidate, attempt=(attempts or 0) + 1, checked_at=now_iso_z(),
                           status="published" if passed else "held", revision=revision + int(passed))
            if passed:
                receipt.update(manifest_digest=_digest(parts), published_at=now_iso_z(),
                               through_day=parts[-1]["day"], oldest_capture=min(p["captured_at"] for p in parts))
                db.executemany("""INSERT INTO product_days
                    (scope, product, release_id, day, version, raw_id, captured_at, row_count, revenue)
                    VALUES (?,?,?,?,?,?,?,?,?)""", [
                        (*key, receipt["release_id"], p["day"], p["version"], p["raw_id"],
                         p["captured_at"], p["row_count"], p["revenue"]) for p in parts])
            db.execute("INSERT INTO product_releases VALUES (?,?,?,?,?,?)",
                       (*key, receipt["release_id"], receipt["attempt"],
                        receipt["revision"] if passed else None, json.dumps(receipt)))
            # Losing the reader scope aborts even a held response. A successful
            # release must still be writable after staging all days and its receipt.
            _recheck(conn_id, scope, [Definition.model_validate(candidate["definition"])], write=passed)
    return receipt


def _head(conn_id, key, expected_revision):
    previous = _published(conn_id, key)
    if type(expected_revision) is not int or (previous["revision"] if previous else 0) != expected_revision:
        raise HTTPException(409, "The product changed. Refresh and replan.")
    return previous


def _repair_gaps(previous, days, raw):
    """Report absent dates consistently in the review and held receipt."""
    selected = set(days)
    retained = {p["day"] for p in previous["partitions"]} - selected
    present = {fact[1] for fact in raw["facts"]}
    gaps = {}
    if missing := selected - present:
        gaps["missing_selected_days"] = sorted(missing)
    if missing := retained - present:
        gaps["missing_retained_days"] = sorted(missing)
    return gaps


def preview_repair_gaps(previous, days, capture):
    """Check coverage against the sealed input without reading the live source."""
    bound = _candidate_capture(capture)
    if bound is None:
        raise HTTPException(503, "Capture could not be verified.")
    return _repair_gaps(previous, days, bound[1])


def rebuild(conn_id, scope, product_id, raw_id, *, expected_revision, days=None, gate: Gate | None = None):
    key = _key(conn_id, scope, product_id)
    previous = _head(conn_id, key, expected_revision)
    meta, raw = _load(conn_id, key, raw_id)
    if days is not None:
        if (not isinstance(days, list) or not days or any(not _day(d) for d in days)
                or len(days) != len(set(days))):
            raise HTTPException(422, "Choose distinct calendar days in YYYY-MM-DD form.")
        if not previous or any(previous[k] != meta[k] for k in ("definition", "source_types")):
            raise HTTPException(409, "A matching full release is required before repairing days.")
        days = set(days)
    checks, parts = _transform(meta, raw, days)
    selected = sorted(days if days is not None else {r[1] for r in raw["facts"] if _day(r[1])})
    candidate = dict(meta, action="repair" if days else "rebuild", days=selected, checks=checks)
    if days is not None:
        # Historical approval proves the original value only. A partial repair
        # cannot remove an unselected day or republish it after its rows vanish.
        candidate.update(_repair_gaps(previous, days, raw))
        if missing := candidate.get("missing_retained_days"):
            checks.append(dict(name="missing_retained_day", status="stale", violations=len(missing)))
        parts.extend(p for p in previous["partitions"] if p["day"] not in days)
    return _publish(conn_id, key, previous, candidate, parts, gate)


def rollback(conn_id, scope, product_id, release_id, *, expected_revision, gate: Gate | None = None):
    key = _key(conn_id, scope, product_id)
    previous = _head(conn_id, key, expected_revision)
    target = _published(conn_id, key, release_id)
    if target["release_id"] == previous["release_id"]:
        raise HTTPException(409, "This release is already current.")
    parts = target["partitions"]
    candidate = {k: target[k] for k in (
        "conn_id", "product_id", "owner", "raw_id", "definition", "captured_at",
        "fact_count", "dimension_count", "source_types", "digest")}
    candidate.update(action="rollback", rollback_of=release_id, days=[p["day"] for p in parts],
                     checks=[dict(name="verified_manifest", status="pass", violations=0)])
    try:
        verify_rollback(candidate)
    except HTTPException as exc:
        if exc.status_code == 403:
            raise
        candidate["checks"] = [dict(name="verified_manifest", status="unavailable")]
    return _publish(conn_id, key, previous, candidate, parts, gate)
