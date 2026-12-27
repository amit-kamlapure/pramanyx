"""Change capture for the incremental materialization store.

An ordered log supplies after-images and tombstones. A mutable table supplies
a complete observation instead. In both cases the current values are a derived
index. All applied changes, including removals, stay in the attempt journal.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation, localcontext

SNAPSHOT_LIMIT = 10_000


class Held(Exception):
    """A safe diagnostic to persist and show to the operator."""


def integer(raw):
    if not re.fullmatch(r"-?[0-9]+", str(raw)):
        raise Held("Each key must be a non-null, unmasked integer.")
    return str(int(raw))


def amount(raw, token, measure, ceiling):
    try:
        value = Decimal(str(raw))
    except InvalidOperation:
        raise Held(f"Missing or invalid {measure} at key {token}. Check the source.") from None
    if not value.is_finite() or value.copy_abs() >= Decimal("1e38") or value.as_tuple().exponent < -38:
        raise Held(f"Value outside the supported decimal range at key {token}.")
    if ceiling is not None and value.copy_abs() > ceiling:
        raise Held(f"At key {token}, {measure} exceeds the absolute limit of {ceiling}. "
                   "Review the limit before retrying.")
    return value


def event(token, raw, entity, operation, state, batch):
    action = str(operation).strip().lower()
    if action in ("d", "delete", "true"):
        value = None
    elif action in ("c", "i", "r", "u", "create", "insert", "read", "update", "upsert", "false"):
        value = amount(raw, token, state["measure"], batch.ceiling)
    else:
        raise Held(f"Unknown operation at key {token}. Use an upsert or delete operation.")
    return token, integer(entity), value


def _values(db, owner, identifier, keys=None):
    sql = "SELECT entity, amount FROM incremental_values WHERE owner=? AND id=?"
    params = [owner, identifier]
    if keys:
        sql += " AND entity IN (" + ",".join("?" for _ in keys) + ")"
        params.extend(keys)
    return {key: Decimal(value) for key, value in db.execute(sql, params).fetchall()}


def observation(state, batch, rows):
    # Validate the entire observation before deriving ANY delete by absence.
    if len(rows) > SNAPSHOT_LIMIT or any(int(count) != len(rows) for _, _, count in rows):
        raise Held("Snapshot CDC requires a complete table of at most 10,000 rows. Use a change log for larger tables.")
    observed = {}
    for raw_key, raw_value, _ in rows:
        key = integer(raw_key)
        if key in observed:
            raise Held("The key contains duplicates. Choose a unique integer key.")
        observed[key] = amount(raw_value, key, state["measure"], batch.ceiling)
    return observed


def snapshot(db, owner, state, batch, rows):
    observed = observation(state, batch, rows)
    saved = _values(db, owner, state["id"])
    # Drain removals before adding new keys. Even if a different table arrives
    # every poll, the current-value index stays within the observation limit.
    changes = [(key, key, None) for key in sorted(saved.keys() - observed.keys(), key=int)]
    changes.extend((key, key, observed[key]) for key in sorted(observed, key=int)
                   if saved.get(key) != observed[key])
    # Each page re-observes the source. The checkpoint is the committed map,
    # never a high-water key that would lose a subsequent low-key edit.
    state.update(target=state["processed"] + len(changes), upper=None)
    return changes[:batch.size]


def apply(db, owner, state, events):
    """Called inside the same transaction as the revision fence and receipt."""
    identifier = state["id"]
    keys = list({entity for _, entity, _ in events})
    # A complete native baseline can exceed the driver's parameter limit.
    saved = {}
    for offset in range(0, len(keys), 500):
        saved.update(_values(db, owner, identifier, keys[offset:offset + 500]))
    writes = {}
    output = []
    with localcontext() as ctx:
        ctx.prec = 100
        total = Decimal(state["total"])
        for token, entity, value in events:
            previous = saved.get(entity)
            if previous is not None:
                total -= previous
            if value is None:
                action = "Delete" if previous is not None else "Already absent"
                saved.pop(entity, None)
                if previous is not None:
                    state["deleted"] = state.get("deleted", 0) + 1
                    state["live"] -= 1
            else:
                total += value
                saved[entity] = value
                action = "Insert" if previous is None else "Update"
                if previous is None:
                    state["live"] = state.get("live", 0) + 1
                    state["inserted"] = state.get("inserted", 0) + 1
                else:
                    state["updated_rows"] = state.get("updated_rows", 0) + 1
            writes[entity] = value
            output.append([token, "" if value is None else str(value), str(total), entity, action])
    upserts = [(owner, identifier, key, str(v)) for key, v in writes.items() if v is not None]
    deletes = [(owner, identifier, key) for key, v in writes.items() if v is None]
    if upserts:
        db.executemany("""INSERT INTO incremental_values (owner,id,entity,amount) VALUES (?,?,?,?)
                          ON CONFLICT(owner,id,entity) DO UPDATE SET amount=excluded.amount""", upserts)
    if deletes:
        db.executemany("DELETE FROM incremental_values WHERE owner=? AND id=? AND entity=?", deletes)
    state.update(total=str(total), cursor=output[-1][0], processed=state["processed"] + len(output),
                 batches=state["batches"] + 1)
    return output
