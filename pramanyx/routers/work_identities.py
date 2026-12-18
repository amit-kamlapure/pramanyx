"""Private, explicit approvals for pairs of current investigation scopes.

Reuse the team's encrypted store and owner binding. Records contain mapping metadata
only. A saved name can never select a connection, canvas, schema or reading.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from uuid import uuid4

from pramanyx.agent import group_match
from pramanyx.agent.group_match import Hold, Identity, scope_key
from pramanyx.routers import goal_teams as teams
from pramanyx.secretvault import decrypt_secret, is_encrypted

HELP = (
    "Use “Save shared identity Region for Source A.field and Source B.field”, "
    "“List shared identities for Source A and Source B” or "
    "“Forget shared identity Region for Source A and Source B” in a separate message."
)
STALE = "This mapping is out of date. Review the fields, forget it and explicitly save it again."
_UNAVAILABLE = "No saved identity with that name is available for these two sources."
_CHANGE = "Your saved identities changed. Check the list before trying again."
_PREFIX = re.compile(
    r"^\s*(?:save|forget|list|show) (?:my )?shared (?:business )?identit(?:y|ies)\b",
    re.I,
)
_LABEL = r"([^\W\d][\w -]{0,47}?)"


@dataclass(frozen=True)
class Command:
    action: str
    label: str = ""
    fields: tuple[str, ...] = ()
    revision: str = ""


def command(question, previous, scopes):
    """Only a complete, standalone user instruction can mutate the registry."""
    if not _PREFIX.search(question):
        return None
    if previous or len(scopes) != 2:
        raise Hold(HELP)
    names = [s["name"].strip().casefold() for s in scopes]
    if len(set(names)) != 2:
        raise Hold("Choose two sources with distinct names.")
    source = (
        "(" + "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True)) + ")"
    )
    side = source + r"\.([A-Za-z_][A-Za-z0-9_]*)"
    text = question.strip().removesuffix(".").strip()
    shared = r"(?:my )?shared (?:business )?"
    save = re.fullmatch(
        rf"save {shared}identity {_LABEL} (?:for|as) {side}(?: and |\s*=\s*){side}",
        text,
        re.I,
    )
    if save:
        label, a, x, b, y = save.groups()
        fields = {a.casefold(): x, b.casefold(): y}
        if fields.keys() != set(names):
            raise Hold(HELP)
        ordered = tuple(fields[n] for n in names)
        group_match.eligible(scopes, ordered)
        return Command("save", label.strip(), ordered, _revision(scopes, ordered))
    pair = rf" for {source} and {source}"
    listing = re.fullmatch(rf"(?:list|show) {shared}identities{pair}\??", text, re.I)
    forget = re.fullmatch(rf"forget {shared}identity {_LABEL}{pair}", text, re.I)
    match = listing or forget
    if not match or {n.casefold() for n in match.groups()[-2:]} != set(names):
        raise Hold(HELP)
    if not forget:
        return Command("list")
    label = forget[1].strip()
    # Pin the specific approval even when its fields have gone stale. A
    # concurrent forget and re-save must not revoke a different approval.
    return Command("forget", label, revision=_entry(scopes, label)["approval"])


def _owner(scopes):
    # teams.access binds the verified user, organization, workspace and policy.
    return teams.digest(
        ["private-identities-v1", sorted((scope_key(s), s["owner"]) for s in scopes)]
    )


def _revision(scopes, fields):
    # Scope changes, changed definitions, permissions and newly ambiguous fields
    # require fresh approval. An unrelated measure may change independently.
    sides = []
    for scope, field in zip(scopes, fields, strict=True):
        metrics = [m for m in scope["catalog"] if field in m["match_fields"]]
        origins = {m["match_origins"][field] for m in metrics}
        if len(origins) != 1:
            raise Hold(
                "Each field must identify one readable property. Choose narrower Data Canvases."
            )
        readings = sorted(
            (m["id"], m["revision"], m["match_fields"][field]) for m in metrics
        )
        sides.append(
            (
                scope_key(scope),
                scope["name"],
                scope.get("held"),
                field,
                next(iter(origins)),
                readings,
            )
        )
    return teams.digest(sorted(sides))


def _load(db, owner):
    db.execute("""CREATE TABLE IF NOT EXISTS coworker_identities (
        owner TEXT PRIMARY KEY, version INTEGER NOT NULL, record TEXT NOT NULL)""")
    row = db.execute(
        "SELECT version, record FROM coworker_identities WHERE owner=?", (owner,)
    ).fetchone()
    if row is None:
        return 0, {}
    version, sealed = row
    plain = decrypt_secret(sealed) if is_encrypted(sealed) else None
    data = json.loads(plain) if plain else {}
    if data.get("owner") != owner or data.get("version") != version:
        raise Hold("Could not verify your private identity registry.")
    return version, data["entries"]


def _write(db, owner, version, entries):
    sealed = teams.pack(dict(owner=owner, version=version + 1, entries=entries))
    if version:
        changed = db.execute(
            "UPDATE coworker_identities SET version=?,record=? WHERE owner=? AND version=?",
            (version + 1, sealed, owner, version),
        )
    else:
        changed = db.execute(
            "INSERT INTO coworker_identities(owner,version,record) VALUES(?,1,?) ON CONFLICT(owner) DO NOTHING",
            (owner, sealed),
        )
    if changed.rowcount != 1:
        raise Hold(_CHANGE)


def _current(scopes, entry):
    fields = tuple(entry["fields"][teams.digest(scope_key(s))] for s in scopes)
    if _revision(scopes, fields) != entry["revision"]:
        raise Hold(STALE)
    group_match.eligible(scopes, fields)
    return fields


def _entry(scopes, label):
    with teams.storage() as db:
        _, entries = _load(db, _owner(scopes))
    entry = entries.get(label.casefold())
    if not entry:
        raise Hold(_UNAVAILABLE)
    return entry


def lookup(scopes, label, request):
    """Called again before execution and disclosure. Forgetting invalidates an in-flight use."""
    entry = _entry(scopes, label)
    return Identity(entry["label"], _current(scopes, entry), request, entry["approval"])


def apply(scopes, cmd):
    """Run once after scope revalidation. No question, group value or SQL is persisted."""
    owner = _owner(scopes)
    key = cmd.label.casefold()
    rows = []
    with teams.storage() as db:
        version, entries = _load(db, owner)
        if cmd.action == "forget":
            if key not in entries:
                raise Hold(_UNAVAILABLE)
            if entries[key]["approval"] != cmd.revision:
                raise Hold(_CHANGE)
            del entries[key]
            _write(db, owner, version, entries)
            headline = f"Forgot {cmd.label} for this pair."
            rows = [[cmd.label, "", "Forgotten", s["name"]] for s in scopes]
        elif cmd.action == "save":
            group_match.eligible(scopes, cmd.fields)
            revision = _revision(scopes, cmd.fields)
            if revision != cmd.revision:
                raise Hold(STALE)
            if key in entries:
                if entries[key]["revision"] != revision:
                    raise Hold(
                        "This name already has a different or stale mapping. Forget it first."
                    )
                headline = f"{cmd.label} is already saved privately for this pair."
            else:
                if len(entries) >= 32:
                    raise Hold(
                        "You have 32 identities for this pair. Forget one before saving another."
                    )
                entries[key] = dict(
                    label=cmd.label,
                    fields={
                        teams.digest(scope_key(s)): f
                        for s, f in zip(scopes, cmd.fields, strict=True)
                    },
                    revision=revision,
                    approval=uuid4().hex,
                )
                _write(db, owner, version, entries)
                headline = f"Saved {cmd.label} privately. End a match with “using shared identity {cmd.label}”."
            rows = [
                [cmd.label, f, "Saved", s["name"]]
                for s, f in zip(scopes, cmd.fields, strict=True)
            ]
        else:
            stale = 0
            for _, entry in sorted(entries.items()):
                try:
                    fields = _current(scopes, entry)
                except Hold:
                    stale += 1
                    continue
                rows.extend(
                    [entry["label"], f, "Available", s["name"]]
                    for s, f in zip(scopes, fields, strict=True)
                )
            count = len(entries) - stale
            headline = f"{count} private shared {'identity' if count == 1 else 'identities'} available for this pair."
            if stale:
                headline += f" Withheld {stale} outdated mappings. Forget by name and save again after review."
    return (
        headline,
        rows,
        [],
        ["Personal approvals only. Checked both scopes. No measure values were read."],
    )
